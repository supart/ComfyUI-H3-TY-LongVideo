"""Create a native LongVideo UI workflow copy without modifying the source."""
import argparse
import copy
import json
from pathlib import Path


MODEL = "qwen3.8_27b_w4a8.safetensors"
SKILL_ID = "TY_H3LVNativeSkillPrompt"
OUTPUTS = ("h3_prompt", "selected_skill", "detected_mode", "moss_positive_prompt",
           "moss_negative_prompt", "moss_parameters", "thinking", "system_prompt")
SKILL_WIDGETS = (
    ("prompt", "STRING"), ("skill", "COMBO"), ("duration", "FLOAT"),
    ("mode", "COMBO"), ("max_length", "INT"),
    ("sampling_mode", "COMFY_DYNAMICCOMBO_V3"),
    ("sampling_mode.temperature", "FLOAT"), ("sampling_mode.top_k", "INT"),
    ("sampling_mode.top_p", "FLOAT"), ("sampling_mode.min_p", "FLOAT"),
    ("sampling_mode.repetition_penalty", "FLOAT"),
    ("sampling_mode.presence_penalty", "FLOAT"), ("sampling_mode.seed", "INT"),
    ("unload_after_inference", "BOOLEAN"), ("thinking", "BOOLEAN"), ("mtp", "COMBO"), ("system_prompt", "STRING"),
    ("video_fps_0", "FLOAT"), ("video_fps_1", "FLOAT"), ("video_fps_2", "FLOAT"),
)
UNIFIED_WIDGETS = (
    ("mode", "COMBO"), ("max_seconds", "FLOAT"), ("target_seconds", "FLOAT"),
    ("asr_python", "STRING"), ("asr_model", "STRING"), ("asr_device", "COMBO"),
    ("camera_activity", "COMBO"), ("widest_framing", "COMBO"),
    ("director_mode", "STRING"), ("project_id", "STRING"), ("segment_index", "INT"),
    ("skill", "COMBO"), ("duration", "FLOAT"), ("llm_model", "COMBO"),
    ("clip_type", "COMBO"), ("device", "COMBO"), ("think_mode", "BOOLEAN"),
    ("seed", "INT"), ("max_tokens", "INT"), ("mtp", "COMBO"),
    ("sampling", "COMBO"), ("temperature", "FLOAT"), ("top_k", "INT"),
    ("top_p", "FLOAT"), ("min_p", "FLOAT"),
    ("repetition_penalty", "FLOAT"), ("presence_penalty", "FLOAT"),
)


def widget(name, kind):
    return {"name": name, "type": kind, "link": None, "widget": {"name": name}}


def migrate(workflow, *, model=MODEL, fresh_project=False):
    result = copy.deepcopy(workflow)
    if not isinstance(result.get("nodes"), list) or not isinstance(result.get("links"), list):
        raise ValueError("需要 ComfyUI UI 工作流 JSON（nodes 和 links），不能使用 API prompt。")
    original = {n["id"]: copy.deepcopy(n) for n in result["nodes"]}
    node_id = max((int(n["id"]) for n in result["nodes"]), default=0)
    link_id = max((int(l[0]) for l in result["links"]), default=0)
    added = []

    def connect(source, output, target, input_name, kind):
        nonlocal link_id
        target_slot = next(i for i, inp in enumerate(target["inputs"]) if inp["name"] == input_name)
        link_id += 1
        result["links"].append([link_id, source["id"], output, target["id"], target_slot, kind])
        target["inputs"][target_slot]["link"] = link_id
        source["outputs"][output].setdefault("links", [])
        source["outputs"][output]["links"] = (source["outputs"][output]["links"] or []) + [link_id]

    for node in result["nodes"]:
        old = original[node["id"]]
        values = old.get("widgets_values", [])
        if old["type"] in ("QwenH3PromptLocal", "TYQwenSkillPrompt"):
            legacy = old["type"] == "QwenH3PromptLocal"
            if legacy:
                if len(values) < 10:
                    raise ValueError(f"节点 {node['id']} 的 GGUF 参数布局不完整。")
                new_values = [values[0], values[1], values[2], "auto", values[9],
                              "on", 0.7, 64, 0.95, 0.05, 1.05, 0.0,
                              values[7], bool(values[5]), "auto", "", 24, 24, 24]
            else:
                if len(values) != 16:
                    raise ValueError(f"节点 {node['id']} 的原生参数布局不受支持，请先导出普通 UI 工作流。")
                new_values = values + [24, 24, 24]
            new_values.insert(13, True)
            media = [copy.deepcopy(i) for i in old.get("inputs", [])
                     if i["name"].startswith(("reference_images.", "reference_videos."))]
            node.update(type=SKILL_ID, widgets_values=new_values,
                        inputs=[{"name": "clip", "type": "CLIP", "link": None},
                                *[widget(*w) for w in SKILL_WIDGETS], *media])
            node["outputs"] = [copy.deepcopy(old.get("outputs", [])[i])
                               if i < len(old.get("outputs", [])) else
                               {"name": name, "type": "STRING", "links": []}
                               for i, name in enumerate(OUTPUTS)]
            node["properties"] = {"Node name for S&R": SKILL_ID, "ty_native_version": 1}
            if legacy:
                node_id += 1
                loader = {"id": node_id, "type": "CLIPLoader", "pos": [node["pos"][0]-380, node["pos"][1]],
                          "size": [340, 110], "flags": {}, "order": 0, "mode": 0, "inputs": [],
                          "outputs": [{"name": "CLIP", "type": "CLIP", "links": []}],
                          "properties": {"Node name for S&R": "CLIPLoader"},
                          "widgets_values": [model, "stable_diffusion", "default"],
                          "title": "Qwen3.8-27B W4A8 · 原生模型加载"}
                added.append(loader)
                connect(loader, 0, node, "clip", "CLIP")
        elif old["type"] == "TY_H3LVUnified":
            if old.get("properties", {}).get("ty_native_version") == 1:
                continue
            if len(values) < 11:
                raise ValueError(f"节点 {node['id']} 的参数布局不完整。")
            padded = values + [None] * max(0, 22-len(values))
            base = values[:11]
            if fresh_project:
                base[9:11] = ["", 0]
                node.setdefault("properties", {}).pop("ty_h3lv_project", None)
            node["widgets_values"] = base + ["long_video_director", padded[12] or 10, model,
                "stable_diffusion", "default", bool(padded[15]), padded[17] or 0,
                padded[18] or "fixed", padded[19] or 8192, "auto", "on", 0.7, 64, 0.95, 0.05, 1.05, 0.0]
            sockets = [copy.deepcopy(i) for i in old.get("inputs", []) if not i.get("widget")]
            node["inputs"] = sockets + [widget(*w) for w in UNIFIED_WIDGETS]
            node.setdefault("properties", {})["ty_native_version"] = 1
    result["nodes"].extend(added)
    by_id = {n["id"]: n for n in result["nodes"]}
    for link in result["links"]:
        if link[0] > max((l[0] for l in workflow["links"]), default=0):
            continue
        old_target = original.get(link[3])
        target = by_id.get(link[3])
        if old_target and target:
            name = old_target["inputs"][link[4]]["name"]
            slots = [i for i, inp in enumerate(target.get("inputs", [])) if inp["name"] == name]
            if not slots:
                raise ValueError(f"节点 {link[3]} 的旧输入 {name} 有连线，需人工转换，未写出文件。")
            link[4] = slots[0]
            target["inputs"][slots[0]]["link"] = link[0]
    for node in result["nodes"]:
        if node["type"] != SKILL_ID:
            continue
        for index in range(3):
            video = next((i for i in node["inputs"] if i["name"] == f"reference_videos.reference_video_{index}"), None)
            edge = next((l for l in result["links"] if video and l[0] == video.get("link")), None)
            source = by_id.get(edge[1]) if edge else None
            fps_input = next(i for i in node["inputs"] if i["name"] == f"video_fps_{index}")
            if source and source["type"] == "GetVideoComponents" and edge[2] == 0 and fps_input["link"] is None:
                connect(source, 2, node, f"video_fps_{index}", "FLOAT")
    result.update(last_node_id=node_id, last_link_id=link_id)
    result.setdefault("extra", {})["ty_native_migration"] = {"version": 1, "model": model}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--fresh-project", action="store_true")
    args = parser.parse_args()
    if args.source.resolve() == args.destination.resolve() or args.destination.exists():
        parser.error("目标必须是不存在的新文件，原工作流不会被覆盖。")
    migrated = migrate(json.loads(args.source.read_text(encoding="utf-8-sig")),
                       model=args.model, fresh_project=args.fresh_project)
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(migrated, ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.destination)


if __name__ == "__main__":
    main()
