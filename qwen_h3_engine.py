"""Native, queue-owned H3 expansion with one local contract repair."""
from __future__ import annotations

import re
import sys
import time

from . import ai_director
from . import qwen_adapter


REFERENCE_VIDEO_FPS = 24.0
LONG_VIDEO_SYSTEM_PROMPT = """你是 LongVideo 的连续性导演和 H3 提示词格式化器。
当前请求是已确认长篇口播或音乐视频中的一个分段。根据全片设计本段，
保留已批准的主体身份、场景、景别、表演连续性、入段状态、结束状态和衔接。
时间、素材说明和分镜是必须保留的原始资料，不得改写；本模块不提供台词文字。
不要新增人物、地点、服装、道具、台词、对白、字幕、文字叠加、运镜或情节。口播或居中演讲模式中，服装和可见穿戴配饰必须逐帧保持参考图的款式、主色、色相、纹样、材质和层次；禁止换装、改色、重染、渐变色偏或新增、删除配饰。
只返回一份当前分段可直接使用的完整 MiniMax H3 提示词。
自然语言描述全部使用简体中文，品牌名与专有名词可保留原文。
H3 官方字段名、参考标签和时间语法保持原样，按要求排列字段，
不得输出台词、对白或 <d> 标签；不要解释、提问或使用 Markdown、JSON、代码块。
结果将直接写入 H3 节点的 literal prompt。"""

_PERFORMANCE_RULES = {
    "speaking": (
        "数字人口播模式：人物与场景参考共同构成一个连续画面；逐帧保持人物身份、服装和背景稳定。"
        "按已批准的朝向和机位表演，以自然口型、眨眼、呼吸和获批的轻微动作呈现口播；"
        "不自行添加转身、走动、手势、镜头运动、切镜、对白文字或字幕。"
    ),
    "speech_light": (
        "居中演讲模式：人物与场景参考共同构成一个连续画面；保持审核方案指定的中景/中近景、正面朝向和固定机位。"
        "以音频驱动口型，只保留自然呼吸、眨眼、微表情及已批准的轻微动作；不添加走动、转身、手势、镜头运动、切镜或字幕。"
    ),
    "singing": (
        "唱歌/MV模式：依据已批准分段和镜头方案表现演唱；保留音频驱动的演唱节奏，不编造歌词或屏幕文字。"
        "只执行已批准的镜头运动和表演，不把唱歌模式改成固定口播机位，也不额外添加镜头或情节。"
    ),
}


def _long_video_system_prompt(performance_mode):
    return LONG_VIDEO_SYSTEM_PROMPT + "\n\n" + _PERFORMANCE_RULES.get(
        performance_mode, _PERFORMANCE_RULES["singing"])


_BASE_H3_SECTIONS = (
    "integrated_multimodal_description", "overall_soundscape", "non_diegetic_music")
_REF_H3_SECTIONS = (
    "subject_definitions", "summary", "retention_analysis", "detailed_description",
    "overall_soundscape", "non_diegetic_music")
_H3_DIALOGUE_RE = re.compile(r"<d>\[Chinese\](.*?)</d>", re.DOTALL)
_H3_TIME_RE = re.compile(
    r"At\s+(\d{2}:\d{2}\.\d{3})\s*[-\u2013\u2014]\s*"
    r"(\d{2}:\d{2}\.\d{3})")


def _timeline_contract(prompt):
    """Extract only the approved readable timeline from the bridge request."""
    text = str(prompt or "")
    match = re.search(r"(?ms)^\[Shot 1\].*?(?=^(?:Reference material notes:|素材说明：)|\Z)", text)
    return match.group(0).strip() if match else ""


def _h3_expected_dialogue(prompt):
    return _H3_DIALOGUE_RE.findall(_timeline_contract(prompt))


def _h3_expected_times(prompt):
    return _H3_TIME_RE.findall(_timeline_contract(prompt))


def _h3_output_instruction(mode, image_count, video_count, prompt):
    expected = _h3_expected_dialogue(prompt)
    dialogue_rule = (
        "按原顺序逐字复制全部已批准台词标签，每条仅出现一次："
        + " ".join(f"<d>[Chinese]{text}</d>" for text in expected)
        if expected else
        "不要输出台词、对白或 <d> 标签；说明可见口型由参考音频驱动。")
    if mode == "ref2va":
        fields = ", ".join(f"{field}:" for field in _REF_H3_SECTIONS)
        reference_rule = (
            f"严格按此顺序使用六个字段：{fields}。"
            "保持已连接的 <Picture N> 和 <Video N> 标签对应关系。")
    else:
        fields = ", ".join(f"{field}:" for field in _BASE_H3_SECTIONS)
        alignment = {
            "i2va": "开头说明视频首帧与 <Picture 1> 对齐。",
            "fl2va": "开头说明视频首帧与 <Picture 1>、尾帧与 <Picture 2> 分别对齐。",
            "l2va": "开头说明视频尾帧与 <Picture 1> 对齐。",
        }.get(mode, "")
        reference_rule = f"严格按此顺序使用三个字段：{fields}。{alignment}"
    times = _h3_expected_times(prompt)
    time_rule = ("按原顺序保留以下段内表演时间锚点，每个仅出现一次："
                 + ", ".join(f"At {start}–{end}" for start, end in times)) if times else ""
    return (
        "H3 输出约束：只返回简体中文自然语言描述的最终提示词，协议字段与标签不得翻译。"
        f"{reference_rule} 仅使用一个连续 [Shot 1]；时间锚点表示镜头内表演节奏，不是切镜。"
        + time_rule + " " + dialogue_rule + " "
        "说话者编号如 (S1)、姿态、动作、相机和声音行为必须放在 <d> 标签外。"
        "保留确切的目标时长与参考连续性。"
    ).strip()


def _validate_h3_output(value, prompt, mode, image_count, video_count):
    """Return all contract violations so the caller can perform one repair."""
    text = str(value or "").strip()
    issues = []
    if not text:
        return ["输出为空。"]
    if not ai_director.has_chinese_description(_H3_DIALOGUE_RE.sub("", text)):
        issues.append("台词以外的自然语言描述必须使用简体中文。")
    if "```" in text:
        issues.append("不要返回 Markdown 代码块。")
    sections = _REF_H3_SECTIONS if mode == "ref2va" else _BASE_H3_SECTIONS
    positions = [text.find(section + ":") for section in sections]
    if any(position < 0 for position in positions) or positions != sorted(positions):
        issues.append("严格按要求的顺序使用 H3 字段。")
    detailed_start = (text.find("detailed_description:") if mode == "ref2va"
                      else text.find("integrated_multimodal_description:"))
    detailed = text[detailed_start:] if detailed_start >= 0 else text
    if detailed.count("[Shot 1]") != 1:
        issues.append("画面描述必须且只能包含一个 [Shot 1]。")
    if re.search(r"\[Shot\s+(?:[2-9]|[1-9]\d+)\]", detailed, re.IGNORECASE):
        issues.append("本段内不得新增镜头或切镜。")
    expected_dialogue = _h3_expected_dialogue(prompt)
    actual_dialogue = _H3_DIALOGUE_RE.findall(text)
    if actual_dialogue != expected_dialogue:
        issues.append("按原顺序逐字复制已批准中文台词标签，每条仅出现一次。")
    expected_times = _h3_expected_times(prompt)
    actual_times = _H3_TIME_RE.findall(detailed)
    if expected_times and actual_times != expected_times:
        issues.append("按原顺序保留全部已批准的段内时间锚点，每个仅出现一次。")
    if image_count or video_count:
        for index in range(1, image_count + 1):
            if f"<Picture {index}>" not in text:
                issues.append(f"保留已连接的 <Picture {index}> 参考标签。")
        for index in range(1, video_count + 1):
            if f"<Video {index}>" not in text:
                issues.append(f"保留已连接的 <Video {index}> 参考标签。")
    elif re.search(r"<(?:Picture|Video)\s+\d+>", text):
        issues.append("T2VA 输出不得虚构参考标签。")
    return list(dict.fromkeys(issues))


def _autogrow_values(inputs):
    if not inputs:
        return []

    def index(item):
        value = item[0]
        digits = ""
        for character in reversed(str(value)):
            if not character.isdigit():
                break
            digits = character + digits
        return int(digits or 0)

    return [value for _, value in sorted(inputs.items(), key=index) if value is not None]


def _validate_reference_images(images):
    if len(images) > 9:
        raise ValueError(f"At most 9 reference images are supported; got {len(images)}.")
    for index, image in enumerate(images, 1):
        count = int(image.shape[0])
        if count != 1:
            raise ValueError(
                f"Reference image {index} must contain exactly one image; got a batch of {count}."
            )


def _detect_mode(image_count, video_count):
    if not 0 <= image_count <= 9:
        raise ValueError("Reference image count must be between 0 and 9.")
    if not 0 <= video_count <= 3:
        raise ValueError("Reference video count must be between 0 and 3.")
    if video_count or image_count > 2:
        return "ref2va"
    if image_count == 0:
        return "t2va"
    return None


def _mode_router_messages(prompt, image_count):
    if image_count == 1:
        choices = "i2va, l2va, ref2va"
        rules = (
            "仅在 Picture 1 明确为开场首帧时选择 i2va，明确为结束尾帧时选择 l2va。"
            "普通人物、场景、风格或构图参考选择 ref2va。"
        )
    elif image_count == 2:
        choices = "fl2va, ref2va"
        rules = (
            "Choose fl2va only when Picture 1 is clearly the opening frame and Picture 2 "
            "is clearly the ending frame, or the request explicitly asks to transition between them. "
            "Otherwise choose ref2va."
        )
    else:
        raise ValueError("Automatic image mode routing requires one or two images.")
    return [
        {
            "role": "system",
            "content": (
                "判断当前长视频分段的 MiniMax H3 图像输入模式。"
                f"仅返回一个小写标识：{choices}。不要解释。{rules}"
            ),
        },
        {"role": "user", "content": prompt},
    ]


def _parse_mode_selection(text, image_count):
    allowed = {
        1: ("i2va", "l2va", "ref2va"),
        2: ("fl2va", "ref2va"),
    }.get(image_count)
    if not allowed:
        raise ValueError("Automatic image mode routing requires one or two images.")
    normalized = str(text or "").strip().lower()
    if normalized in allowed:
        return normalized
    matches = [mode for mode in allowed
               if re.search(rf"\b{re.escape(mode)}\b", normalized)]
    return matches[0] if len(matches) == 1 else "ref2va"


def _picture_role(mode, picture_index):
    if mode == "i2va":
        return "目标视频的首帧"
    if mode == "l2va":
        return "目标视频的尾帧"
    if mode == "fl2va":
        return ("目标视频的首帧" if picture_index == 1 else "目标视频的尾帧")
    return (
        "按顺序提供的视觉参考；保留主体身份、构图、服装、场景和光照，"
        "除非已批准分镜明确要求变化"
    )


def _check_interrupted():
    management = sys.modules.get("comfy.model_management")
    check = getattr(management, "throw_exception_if_processing_interrupted", None)
    if callable(check):
        check()


def _native_request(prompt, duration, images, videos, mode):
    parts = [
        "LongVideo 单段请求：\n" + prompt,
        f"实际生成时长：{duration:.2f} 秒。保持已批准的全片连续性。",
        _h3_output_instruction(mode, len(images), len(videos), prompt),
    ]
    assets = []
    for index, _image in enumerate(images, 1):
        role = _picture_role(mode, index)
        parts.append(f"<Picture {index}>：{role}。")
        assets.append(f"Picture {index}={role}")
    for index, frames in enumerate(videos, 1):
        duration_seconds = int(frames.shape[0]) / REFERENCE_VIDEO_FPS
        parts.append(f"<Video {index}>：按 24 FPS 规范化的原生视频，时长 {duration_seconds:.3f} 秒。")
        assets.append(f"Video {index}={duration_seconds:.3f}s")
    return "\n\n".join(parts), assets


class QwenH3Engine:
    """Run inside a ComfyUI node; model ownership remains with its CLIP input."""

    def __init__(self, config, *, clip):
        self.config = qwen_adapter.normalize_qwen_config(config)
        self.clip = clip
        self.last_metadata = {}

    def generate(self, prompt, *, images=None, videos=None, duration=None,
                 draft=None, mode=None, performance_mode="singing", approved_motion=""):
        from .execution_bridge import audit_expanded_prompt

        prompt = str(prompt or "").strip()
        if not prompt:
            raise ValueError("H3 提示词不能为空。")
        duration = float(self.config["duration"] if duration is None else duration)
        if not 1 <= duration <= 60:
            raise ValueError("本段实际生成时长必须在 1 到 60 秒之间。")
        images, videos = list(images or []), list(videos or [])
        _validate_reference_images(images)
        started = time.monotonic()
        _check_interrupted()
        mode = mode or _detect_mode(len(images), len(videos))
        if mode is None:
            messages = _mode_router_messages(prompt, len(images))
            route_config = {**self.config, "max_tokens": 64, "think_mode": False,
                            "sampling_mode": {"sampling_mode": "off"}}
            selection, _ = qwen_adapter.native_generate(
                self.clip, messages[1]["content"], route_config,
                system_prompt=messages[0]["content"])
            mode = _parse_mode_selection(selection, len(images))
        if mode not in {"t2va", "i2va", "l2va", "fl2va", "ref2va"}:
            raise ValueError("原生扩写返回了无效的 H3 模式。")
        request, assets = _native_request(prompt, duration, images, videos, mode)
        image_inputs = {f"image{i}": value for i, value in enumerate(images)}
        video_inputs = {f"video{i}": value for i, value in enumerate(videos)}
        thinking = ""
        result = draft
        system_prompt = _long_video_system_prompt(performance_mode)
        if result is None:
            result, thinking = qwen_adapter.native_generate(
                self.clip, request, self.config, system_prompt=system_prompt,
                images=image_inputs, videos=video_inputs)
        _check_interrupted()
        issues = _validate_h3_output(result, prompt, mode, len(images), len(videos))
        motion = audit_expanded_prompt(result, performance_mode, approved_motion)
        if motion:
            issues.append("删除未批准动作或画面变化：" + "、".join(motion))
        repaired = bool(issues)
        if issues:
            repair = (request + "\n\n上次输出（待修复）：\n" + str(result or "")
                      + "\n\n仅返回完整修复后的提示词，保留原请求与时间锚点；"
                      "不要输出台词、对白、<d> 标签、字幕、Markdown 或解释。问题："
                      + "；".join(issues))
            result, thinking = qwen_adapter.native_generate(
                self.clip, repair, self.config, system_prompt=system_prompt,
                images=image_inputs, videos=video_inputs)
            _check_interrupted()
            remaining = _validate_h3_output(result, prompt, mode, len(images), len(videos))
            motion = audit_expanded_prompt(result, performance_mode, approved_motion)
            if motion:
                remaining.append("未批准动作或画面变化：" + "、".join(motion))
            if remaining:
                raise RuntimeError("原生 Qwen H3 输出校验失败：" + "；".join(remaining))
        self.last_metadata = {
            "backend": "native", "mode": mode, "skill": "long_video_director",
            "duration": duration, "assets": assets, "repaired": repaired,
            "thinking": thinking, "elapsed_seconds": time.monotonic() - started,
        }
        return result.strip()
