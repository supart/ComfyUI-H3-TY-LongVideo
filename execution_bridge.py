"""Apply approved text contracts to a copy of a selected video execution graph."""
import copy
import json
import re

from . import qwen_adapter


H3_REFERENCE = re.compile(r"^ref_images\.ref_image_(\d+)$")
H3_VIDEO_REFERENCE = re.compile(r"^ref_videos\.ref_video_(\d+)$")
QWEN_REFERENCE = re.compile(r"^reference_images\.reference_image_(\d+)$")
QWEN_VIDEO_REFERENCE = re.compile(r"^reference_videos\.reference_video_(\d+)$")
QWEN_CONFIG_FIELDS = qwen_adapter.QWEN_CONFIG_FIELDS

DIGITAL_APPEARANCE_LOCK = (
    "数字人口播连续性锁定（最高优先级）：在口播或居中演讲模式中，图1表演主体的角色设定必须逐帧保持一致。"
    "服装与图1可见穿戴配饰必须保持原样，包括服装款式、主色、色相、纹样、材质、层次、领口袖口、发型和肤色；"
    "禁止换装、改色、重染、渐变色偏、补造参考图不可见的服装，禁止新增、删除或替换任何可见配饰。"
)

_POSITIVE_MOTION_PATTERNS = (
    ("挥手", re.compile(r"挥手|招手|\bwave(?:s|d|ing)?\b", re.IGNORECASE)),
    ("指向", re.compile(
        r"指向|指着|\bpoints?\b|\bpointing\b|"
        r"\bpointed\s+(?:at|to|toward|towards)\b", re.IGNORECASE)),
    ("拍手", re.compile(r"拍手|鼓掌|\bclap(?:s|ped|ping)?\b", re.IGNORECASE)),
    ("抬手", re.compile(
        r"抬手|举手|\braise(?:s|d|ing)?\s+(?:(?:the|her|his)\s+)?"
        r"(?:(?:right|left)\s+)?hand\b",
        re.IGNORECASE)),
    ("摊手", re.compile(
        r"摊开.*手|\bopen(?:s|ed|ing)? both hands\b", re.IGNORECASE)),
    ("触胸", re.compile(
        r"触胸|按住胸|\btouch(?:es|ed|ing)? (?:the|her|his) chest\b", re.IGNORECASE)),
    ("头肩动作", re.compile(
        r"点头|摇头|耸肩|\bnod(?:s|ded|ding)?\b|"
        r"\bshake(?:s|d|n|ing)? (?:the|her|his) head\b|"
        r"\bshrug(?:s|ged|ging)?\b", re.IGNORECASE)),
    ("身体移动", re.compile(
        r"前倾|后仰|转身|迈步|走向|\blean(?:s|ed|ing)? forward\b|"
        r"\bturn(?:s|ed|ing)? around\b|\bwalk(?:s|ed|ing)?\b|"
        r"\bstep(?:s|ped|ping)?\b", re.IGNORECASE)),
    ("镜头运动", re.compile(
        r"推镜|拉镜|变焦|摇镜|平移|横移|环绕|跟拍|"
        r"\b(?:dolly|zoom|truck|orbit)(?:s|ed|ing)?\b|\bpan(?:s|ned|ning)?\b|"
        r"\barc camera\b|\bcamera (?:moves?|push(?:es)? in|pulls? back)\b",
        re.IGNORECASE)),
    ("新增道具", re.compile(
        r"拿起|手持|麦克风|新增道具|\b(?:pick(?:s|ed|ing)? up|grab(?:s|bed|bing)?|"
        r"hold(?:s|ing) (?:a|the))\s+(?:microphone|tablet|phone|prop)\b|"
        r"\b(?:microphone|new prop) appears?\b", re.IGNORECASE)),
    ("背景变化", re.compile(
        r"背景.*(?:变化|切换|新增|出现)|\bbackground (?:changes?|switches?|transforms?)\b|"
        r"\bnew .* appears? in the background\b", re.IGNORECASE)),
)
_MOTION_NEGATION = re.compile(
    r"禁止|不得|不要|没有|无(?!缝|声)|不(?!断|停|时|但|仅|由自主)|未|"
    r"\b(?:no|not|without)\b",
    re.IGNORECASE,
)


def _audit_findings(prompt_text):
    findings = []
    clauses = re.split(
        r"[\r\n。！？；;!?]+|(?<!\d)\.(?!\d)|"
        r"\b(?:but|yet|however)\b|但是|然而|不过|(?<!不)但",
        str(prompt_text or ""), flags=re.IGNORECASE)
    for clause in clauses:
        negated_list = False
        for part in re.split(r"[，,]", clause):
            item = re.sub(r"^(?:(?:and|or)\b|和|或|及)\s*", "", part.strip(), flags=re.IGNORECASE)
            # Carry a prohibition across bare list items, not a new subject or sentence.
            inherited_negation = negated_list and any(
                pattern.match(item) for _, pattern in _POSITIVE_MOTION_PATTERNS)
            negated_list = inherited_negation or bool(_MOTION_NEGATION.search(part))
            for label, pattern in _POSITIVE_MOTION_PATTERNS:
                if label not in findings and not inherited_negation and any(
                        not _MOTION_NEGATION.search(part[:match.end()])
                        for match in pattern.finditer(part)):
                    findings.append(label)
    return findings


def audit_expanded_prompt(prompt_text, mode, approved_motion_text=""):
    """Report positive speech gestures added by an external Qwen expansion."""
    if mode not in {"speaking", "speech_light"}:
        return []
    approved = set(_audit_findings(approved_motion_text))
    return [item for item in _audit_findings(prompt_text) if item not in approved]


def _node(prompt, node_id, class_type, label):
    node = prompt.get(str(node_id))
    if not isinstance(node, dict) or node.get("class_type") != class_type:
        raise ValueError(f"请明确绑定当前工作流的 {label} 节点，不能复用失效节点编号。")
    return node


def image_preview_output_ids(prompt, loader_id):
    """Return PreviewImage outputs for TY reference images and Shot Planner guides."""
    loader_id = str(loader_id or "")
    shot_unpack_ids = {
        str(node_id) for node_id, node in prompt.items()
        if isinstance(node, dict) and node.get("class_type") == "BFSShotUnpack"
        and (node.get("inputs") or {}).get("shot") == [loader_id, 11]
    }
    result = []
    for node_id, node in prompt.items():
        if not isinstance(node, dict) or node.get("class_type") != "PreviewImage":
            continue
        link = (node.get("inputs") or {}).get("images")
        if not isinstance(link, (list, tuple)) or len(link) != 2:
            continue
        direct_reference = str(link[0]) == loader_id and link[1] in (5, 6)
        shot_guide = str(link[0]) in shot_unpack_ids and link[1] == 0
        if direct_reference or shot_guide:
            result.append(str(node_id))
    return result


def execution_output_ids(snapshot, prompt):
    video_id = str(snapshot.get("video_id") or "")
    return ([video_id] if video_id else []) + image_preview_output_ids(
        prompt, snapshot.get("loader_id"))


def _prune_unreachable_canvas_nodes(prompt, roots):
    """Drop disconnected legacy canvas branches from a submitted video graph.

    Direct LongVideo Qwen writes a literal prompt into the H3 node. Older
    workflows can still contain QwenH3PromptLocal and formatter preview nodes
    that are no longer connected, but ComfyUI validates every serialized node
    before execution. Keep the selected video, loader and H3 roots plus their
    actual input ancestors; remove only disconnected branches.
    """
    reachable = set()
    pending = [str(item) for item in roots if item is not None and str(item)]
    while pending:
        node_id = pending.pop()
        if node_id in reachable:
            continue
        node = prompt.get(node_id)
        if not isinstance(node, dict):
            continue
        reachable.add(node_id)
        for value in (node.get("inputs") or {}).values():
            source_id, source = _linked_node(prompt, value)
            if source is not None and source_id not in reachable:
                pending.append(source_id)
    for node_id in list(prompt):
        if str(node_id) not in reachable:
            prompt.pop(node_id, None)


def _linked_node(prompt, value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None, None
    node_id = str(value[0])
    node = prompt.get(node_id)
    return node_id, node if isinstance(node, dict) else None


def _find_qwen_ancestor(prompt, node_id, seen=None):
    """Find the Qwen node feeding a formatter without a saved canvas ID."""
    seen = set() if seen is None else seen
    node_id = str(node_id)
    if node_id in seen:
        return None
    seen.add(node_id)
    node = prompt.get(node_id)
    if not isinstance(node, dict):
        return None
    if node.get("class_type") in {"QwenH3PromptLocal", "TY_H3LVNativeSkillPrompt", "TY_H3LVPromptTask"}:
        return node_id
    for value in (node.get("inputs") or {}).values():
        source_id, source = _linked_node(prompt, value)
        if source is None:
            continue
        found = _find_qwen_ancestor(prompt, source_id, seen)
        if found:
            return found
    return None


def _derive_bindings(prompt):
    """Derive execution bindings from the actual H3 prompt chain."""
    h3_candidates = [
        (str(node_id), node) for node_id, node in prompt.items()
        if isinstance(node, dict) and node.get("class_type") == "MiniMaxH3ReferenceToVideo"
    ]
    if len(h3_candidates) != 1:
        raise ValueError("导演测试版要求执行图只有一个 H3 参考生成节点。")
    h3_id, h3 = h3_candidates[0]
    prompt_link = h3.get("inputs", {}).get("prompt")
    prompt_output_id, prompt_output = _linked_node(prompt, prompt_link)
    if prompt_output is None:
        prompt_output_id = None
    qwen_id = _find_qwen_ancestor(prompt, prompt_output_id) if prompt_output_id else None
    return {"qwen_id": qwen_id, "h3_id": h3_id,
            "prompt_output_id": prompt_output_id}


def _try_external_bindings(prompt):
    """Return bindings only when a Qwen node is actually connected to H3.

    Rule-mode projects may still contain an unrelated, legacy Qwen node. That
    node must remain inert; only a Qwen ancestor of the selected H3 prompt is
    treated as the image-aware second pass.
    """
    h3_candidates = [
        (str(node_id), node) for node_id, node in prompt.items()
        if isinstance(node, dict)
        and node.get("class_type") == "MiniMaxH3ReferenceToVideo"
    ]
    if len(h3_candidates) != 1:
        return None
    h3_id, h3 = h3_candidates[0]
    output_id, output = _linked_node(prompt, h3.get("inputs", {}).get("prompt"))
    if output is None:
        return None
    qwen_id = _find_qwen_ancestor(prompt, output_id)
    if not qwen_id:
        return None
    return {"qwen_id": qwen_id, "h3_id": h3_id,
            "prompt_output_id": output_id}


def _copy_reference_links(qwen_inputs, h3_inputs):
    """Mirror the selected H3 image/video references into external Qwen."""
    for key in list(qwen_inputs):
        if QWEN_REFERENCE.fullmatch(str(key)) or QWEN_VIDEO_REFERENCE.fullmatch(str(key)):
            del qwen_inputs[key]
    images = sorted(
        (int(match.group(1)), value)
        for key, value in h3_inputs.items()
        if (match := H3_REFERENCE.fullmatch(str(key)))
    )
    videos = sorted(
        (int(match.group(1)), value)
        for key, value in h3_inputs.items()
        if (match := H3_VIDEO_REFERENCE.fullmatch(str(key)))
    )
    for position, (_slot, link) in enumerate(images):
        if not isinstance(link, (list, tuple)) or len(link) != 2:
            raise ValueError("H3 参考图必须是有效图像连线。")
        qwen_inputs[f"reference_images.reference_image_{position}"] = copy.deepcopy(link)
    for position, (_slot, link) in enumerate(videos):
        if not isinstance(link, (list, tuple)) or len(link) != 2:
            raise ValueError("H3 参考视频必须是有效视频连线。")
        qwen_inputs[f"reference_videos.reference_video_{position}"] = copy.deepcopy(link)
    return len(images), len(videos)


def _dual_image_output_mode(snapshot, prompt, h3_inputs):
    """Validate the fixed image_1-image_6 contract when it is connected."""
    loader_id = str(snapshot.get("loader_id") or "")
    unified_slots = []
    for key, value in h3_inputs.items():
        match = H3_REFERENCE.fullmatch(str(key))
        if not match or not isinstance(value, (list, tuple)) or len(value) != 2:
            continue
        source = prompt.get(str(value[0])) or {}
        if source.get("class_type") == "TY_H3LVUnified":
            unified_slots.append(int(match.group(1)))
    if not unified_slots:
        return False
    if any(slot not in range(6) for slot in unified_slots):
        raise ValueError("TY_H3LVUnified 输出只能连接到 H3 的 ref_image_0 到 ref_image_5。")
    links = {}
    saw_unified = False
    for slot in sorted(set(unified_slots)):
        value = h3_inputs.get(f"ref_images.ref_image_{slot}")
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            continue
        source_id, output_slot = str(value[0]), int(value[1])
        source = prompt.get(source_id) or {}
        if source_id == loader_id or source.get("class_type") == "TY_H3LVUnified":
            saw_unified = True
            if source.get("class_type") != "TY_H3LVUnified" or output_slot != 5 + slot:
                raise ValueError(
                    f"TY_H3LVUnified 输出连线顺序错误：ref_image_{slot} 必须连接 image_{slot + 1}。")
            links[slot] = [source_id, output_slot]
    if not saw_unified:
        return False
    if len(links) != len(set(unified_slots)) or any(link[0] != loader_id for link in links.values()):
        raise ValueError("TY_H3LVUnified 输出必须完整连接到当前顺序生成节点。")
    image_links = {
        int(match.group(1)): value for key, value in h3_inputs.items()
        if (match := H3_REFERENCE.fullmatch(str(key)))
    }
    if any(slot not in links for slot in image_links):
        raise ValueError("TY_H3LVUnified 六图模式不能与其他参考图来源混接。")
    return True


def qwen_config_from_prompt(prompt, loader_id):
    loader = prompt.get(str(loader_id))
    inputs = loader.get("inputs") if isinstance(loader, dict) else None
    if not isinstance(inputs, dict) or not any(key in inputs for key in QWEN_CONFIG_FIELDS):
        return {}
    config = {key: copy.deepcopy(inputs[key]) for key in QWEN_CONFIG_FIELDS if key in inputs}
    normalized = qwen_adapter.normalize_qwen_config(config)
    normalized["unload_after_inference"] = inputs.get("unload_after_inference", True)
    return normalized


def _direct_qwen(snapshot):
    config = snapshot.get("qwen_config")
    if not config:
        return None
    normalized = qwen_adapter.normalize_qwen_config(config)
    normalized["unload_after_inference"] = config.get("unload_after_inference", True)
    return normalized


def _native_canvas_config(prompt, node):
    inputs = node.get("inputs") or {}
    if node["class_type"] == "TY_H3LVPromptTask":
        raw = json.loads(inputs["config_json"])
        config = qwen_adapter.normalize_qwen_config(raw)
        config["unload_after_inference"] = inputs.get(
            "unload_after_inference", raw.get("unload_after_inference", True))
        return config
    clip_id, loader = _linked_node(prompt, inputs.get("clip"))
    seen = set()
    while loader and loader.get("class_type") != "CLIPLoader" and clip_id not in seen:
        seen.add(clip_id)
        clip_id, loader = _linked_node(prompt, (loader.get("inputs") or {}).get("clip"))
    if not loader or loader.get("class_type") != "CLIPLoader":
        raise ValueError("原生 Skill 的 CLIP 输入需要连接可识别的 CLIPLoader。")
    model = loader.get("inputs") or {}
    sampling = inputs.get("sampling_mode", {"sampling_mode": "on"})
    if isinstance(sampling, str):
        sampling = {"sampling_mode": sampling}
    sampling = {**sampling, **{key.split(".", 1)[1]: value for key, value in inputs.items()
                              if key.startswith("sampling_mode.")}}
    config = qwen_adapter.normalize_qwen_config({
        "backend": "native", "llm_model": model.get("clip_name"),
        "clip_type": model.get("type", "stable_diffusion"),
        "device": model.get("device", "default"),
        "think_mode": inputs.get("thinking", False), "mtp": inputs.get("mtp", "auto"),
        "max_tokens": inputs.get("max_length", 4096),
        "sampling_mode": sampling, "seed": sampling.get("seed", 0),
    })
    config["unload_after_inference"] = inputs.get("unload_after_inference", True)
    return config


def bind_execution(snapshot, plan):
    enabled = plan.get("planning_method", "rules") == "qwen"
    has_final = any(row.get("prompt_kind") == "final" for row in plan["segments"])
    direct_config = _direct_qwen(snapshot)
    prompt = snapshot["prompt"]
    derived = (_derive_bindings(prompt) if direct_config or enabled or has_final
               else _try_external_bindings(prompt))
    if derived is None:
        return snapshot
    snapshot.update(derived)
    qwen = prompt.get(str(derived.get("qwen_id") or ""))
    if qwen and qwen.get("class_type") == "QwenH3PromptLocal" and not has_final:
        raise ValueError("旧 QwenH3PromptLocal 使用 GGUF，请先导入原生迁移工作流并重新审核。")
    if enabled:
        selected = str(plan.get("director_qwen_source_id") or "")
        if selected and selected != str(derived.get("qwen_id") or ""):
            raise ValueError("生成工作流与已确认导演方案的 Qwen 来源节点不一致。")
        configured = plan.get("director_base_qwen_config") or plan.get("director_qwen_config")
        if configured:
            approved_config = qwen_adapter.normalize_qwen_config(configured)
            current_config = direct_config or (_native_canvas_config(prompt, qwen) if qwen else None)
            if current_config and any(current_config.get(key) != approved_config.get(key)
                                      for key in QWEN_CONFIG_FIELDS if key != "duration"):
                raise ValueError("原生 Qwen 配置与已审分镜不同，请重新预览并审核分镜。")
        if direct_config is None and qwen is None:
            raise ValueError("当前工作流缺少 LongVideo 原生 Qwen 配置或原生 Skill 节点。")
    h3 = _node(prompt, snapshot.get("h3_id"), "MiniMaxH3ReferenceToVideo", "H3 参考生成")
    _dual_image_output_mode(snapshot, prompt, h3.get("inputs") or {})
    return snapshot


def _new_id(prompt, stem):
    candidate = stem
    suffix = 1
    while candidate in prompt:
        candidate = f"{stem}_{suffix}"
        suffix += 1
    return candidate


def _copy_video_rates(prompt, inputs, previous_inputs=None):
    previous_inputs = previous_inputs or {}
    for key, link in list(inputs.items()):
        match = QWEN_VIDEO_REFERENCE.fullmatch(key)
        if not match:
            continue
        slot = int(match.group(1))
        source_id, source = _linked_node(prompt, link)
        fps = previous_inputs.get(f"video_fps_{slot}", 24.0)
        if source and source.get("class_type") == "GetVideoComponents" and link[1] == 0:
            fps = [source_id, 2]
        elif source and source.get("class_type") in {
                "VHS_LoadVideo", "VHS_LoadVideoPath", "VHS_LoadVideoFFmpeg", "VHS_LoadVideoFFmpegPath"}:
            info_id = _new_id(prompt, f"ty_h3lv_fps_{source_id}")
            prompt[info_id] = {"class_type": "VHS_VideoInfoLoaded",
                               "inputs": {"video_info": [source_id, 3]}}
            fps = [info_id, 0]
        inputs[f"video_fps_{slot}"] = fps


def apply_execution_contract(root, snapshot, prompt, plan, row,
                             allow_legacy_regeneration=False):
    """Build a queue graph only; no model inference or file-based media loading."""
    enabled = plan.get("planning_method", "rules") == "qwen"
    final = row.get("prompt_kind", "brief") == "final"
    direct_config = _direct_qwen(snapshot)
    if (not direct_config and not enabled and not final
            and _try_external_bindings(snapshot.get("prompt", {})) is None):
        return {}
    bind_execution(snapshot, plan)
    h3 = _node(prompt, snapshot["h3_id"], "MiniMaxH3ReferenceToVideo", "H3 参考生成")
    dual_image_mode = _dual_image_output_mode(snapshot, prompt, h3.get("inputs") or {})
    preview_ids = image_preview_output_ids(prompt, snapshot.get("loader_id"))
    roots = (snapshot.get("video_id"), snapshot.get("loader_id"), snapshot.get("h3_id"), *preview_ids)
    if final:
        h3.setdefault("inputs", {})["prompt"] = row["prompt"]
        _prune_unreachable_canvas_nodes(prompt, roots)
        return {"prompt_kind": "final", "final_prompt": row["prompt"]}
    from .director_review import effective_segment_brief
    fps = float(plan.get("fps", 24))
    if fps <= 0:
        raise ValueError("项目 FPS 无效。")
    duration = row["generation_frames"] / fps
    if not 1 <= duration <= 60:
        raise ValueError("本段真实生成时长超出 Qwen 支持范围，未修改帧数。")
    request = effective_segment_brief(
        root, plan, row, allow_legacy_regeneration=allow_legacy_regeneration)
    if plan.get("mode") in {"speaking", "speech_light"}:
        request = DIGITAL_APPEARANCE_LOCK + "\n" + request
    if dual_image_mode:
        request = ("参考图通用绑定（最高优先级）：按 <Picture 1> 到 <Picture 6> 的连接顺序使用实际存在的参考图；"
                   "忽略槽位没有上传内容，不得自行补图、换图或改变参考图顺序。保持主体、场景、服装和配饰连续。\n"
                   + request)
    external_id = str(snapshot.get("qwen_id") or "")
    external = prompt.get(external_id)
    if external and external.get("class_type") == "QwenH3PromptLocal":
        raise ValueError("旧 GGUF 扩写节点尚未迁移，请导入原生工作流。")
    config = _native_canvas_config(prompt, external) if external else direct_config
    if config is None:
        raise ValueError("缺少原生 Qwen 模型配置。")
    task_id = _new_id(prompt, "ty_h3lv_expand")
    inputs = {"prompt": request, "duration": duration,
              "config_json": json.dumps(config, ensure_ascii=False, sort_keys=True),
              "unload_after_inference": config["unload_after_inference"],
              "performance_mode": plan.get("mode", "singing"),
              "regeneration_nonce": row.get("regeneration_nonce", "")}
    approved_segments = plan.get("approved_director", {}).get("segments", [])
    row_index = row.get("index", 0)
    approved = approved_segments[row_index] if row_index < len(approved_segments) else {}
    inputs["approved_motion"] = "\n".join(
        f"{beat.get('shot_description', '')} {beat.get('pose', '')}"
        for beat in approved.get("beats", []) if beat.get("motion") == "minimal_gesture")
    image_count, video_count = _copy_reference_links(inputs, h3.get("inputs") or {})
    if image_count > 6:
        raise ValueError("TY_H3LVUnified 最多传递六张参考图。")
    if external:
        external_inputs = external.setdefault("inputs", {})
        previous = copy.deepcopy(external_inputs)
        external_inputs.update(prompt=request, duration=duration)
        _copy_reference_links(external_inputs, h3.get("inputs") or {})
        _copy_video_rates(prompt, external_inputs, previous)
        inputs["clip"] = copy.deepcopy(external_inputs["clip"])
        if external.get("class_type") == "TY_H3LVNativeSkillPrompt":
            inputs["draft"] = copy.deepcopy(h3["inputs"]["prompt"])
            inputs["h3_mode"] = [external_id, 2]
        _copy_video_rates(prompt, inputs, external_inputs)
    else:
        loader_id = _new_id(prompt, "ty_h3lv_clip")
        prompt[loader_id] = {"class_type": "CLIPLoader", "inputs": {
            "clip_name": config["llm_model"], "type": config["clip_type"],
            "device": config["device"]}}
        inputs["clip"] = [loader_id, 0]
        _copy_video_rates(prompt, inputs)
    prompt[task_id] = {"class_type": "TY_H3LVPromptTask", "inputs": inputs}
    h3.setdefault("inputs", {})["prompt"] = [task_id, 0]
    _prune_unreachable_canvas_nodes(prompt, roots)
    snapshot["prompt_output_id"] = task_id
    return {"prompt_kind": "brief", "expander": "native_qwen", "qwen_id": task_id,
            "prompt_output_id": task_id, "generation_duration_seconds": duration,
            "content_duration_seconds": (row["end_sample"] - row["start_sample"]) / plan["sample_rate"],
            "qwen_config": config, "qwen_input": request, "reference_count": image_count,
            "reference_video_count": video_count,
            "reference_output_mode": "ty_h3lv_unified_dual" if dual_image_mode else "legacy"}


def bound_prompt_from_history(history, node_id):
    if not node_id:
        return ""
    output = history.get("outputs", {}).get(str(node_id), {})
    texts = output.get("text") if isinstance(output, dict) else None
    return "\n".join(str(item) for item in texts).strip() if isinstance(texts, list) else ""
