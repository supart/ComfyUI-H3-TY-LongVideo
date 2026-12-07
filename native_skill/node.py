from __future__ import annotations

import re

from comfy_api.latest import io
from comfy_extras.nodes_textgen import TextGenerateV2

from .. import qwen_adapter
from .media import normalize_video_frames
from .skills import (
    DEFAULT_SKILL_ID,
    MOSS_SKILL_ID,
    SKILL_REGISTRY,
    SKILL_NAMES,
    detect_h3_mode,
    mode_router_prompt,
    parse_mode_selection,
    parse_moss_prompt,
    parse_skill_selection,
    router_prompt,
    skill_content_hash,
    system_prompt as skill_system_prompt,
)


LOCAL_CONTRACT = """This is a local ComfyUI prompt generation node. Return the content requested by the
user and the selected Skill. Skill text supplies instructions, not executable tools: do not claim to have
opened websites, created files, or generated media. Connected video inputs contain visual frames only;
do not claim to hear their audio. Distinguish visible source facts from creative changes requested by the user."""


def _ordered_inputs(values):
    def index(item):
        match = re.search(r"(\d+)$", item[0])
        return int(match.group(1)) if match else 0

    return {key: value for key, value in sorted((values or {}).items(), key=index) if value is not None}


def _route(clip, messages):
    out = TextGenerateV2.execute(
        clip=clip,
        prompt="User request:\n" + messages[1]["content"],
        max_length=64,
        sampling_mode={"sampling_mode": "off"},
        thinking=False,
        use_default_template=True,
        mtp="auto",
        system_prompt=messages[0]["content"],
    )
    return out.args[0]


class TYH3LVNativeSkillPrompt(TextGenerateV2):
    @classmethod
    def define_schema(cls):
        native = super().define_schema()
        generation_inputs = [i for i in native.inputs if i.id in {"max_length", "sampling_mode", "thinking", "mtp"}]
        next(i for i in generation_inputs if i.id == "max_length").default = 4096
        return io.Schema(
            node_id="TY_H3LVNativeSkillPrompt",
            display_name="TY H3 Native Skill Prompt",
            category="TY/H3 LongVideo",
            description="Generate Text's native inference with local Skills and a custom system prompt. "
                        "A selected Skill runs one generation; auto Skill or ambiguous auto image mode adds a short text routing pass.",
            search_aliases=["H3", "Skill", "Qwen", "system prompt"],
            inputs=[
                io.Clip.Input("clip"),
                io.String.Input("prompt", multiline=True, dynamic_prompts=True, default="描述视频内容"),
                io.Combo.Input("skill", options=["none", "auto", *SKILL_NAMES], default=DEFAULT_SKILL_ID),
                io.Float.Input("duration", default=10.0, min=1.0, max=60.0, step=0.1,
                               tooltip="Target generated video duration; this does not change the source video's FPS."),
                io.Combo.Input("mode", options=["auto", "t2va", "i2va", "l2va", "fl2va", "ref2va"], default="auto",
                               tooltip="Auto uses connected media. One or two images require a short intent-routing pass; choosing a mode skips it."),
                io.Autogrow.Input("reference_images", optional=True,
                    template=io.Autogrow.TemplateNames(io.Image.Input("reference_image"),
                        names=[f"reference_image_{i}" for i in range(9)], min=0)),
                io.Autogrow.Input("reference_videos", optional=True,
                    template=io.Autogrow.TemplateNames(io.Image.Input("reference_video",
                        tooltip="Ordered IMAGE batch. Connect its source FPS to the matching Video FPS input. Visual input only; no audio."),
                        names=[f"reference_video_{i}" for i in range(3)], min=0)),
                *generation_inputs,
                io.String.Input("system_prompt", optional=True, multiline=True, default="",
                                tooltip="Additional instructions combined with the selected Skill as a real system message. Select none to use only your instructions."),
                io.Boolean.Input("unload_after_inference", default=True,
                                 tooltip="After this prompt task finishes, unload only the connected Qwen CLIP; does not unload the H3 video model."),
                *[io.Float.Input(f"video_fps_{i}", optional=True, default=24.0, min=0.01, max=1000.0, step=0.01,
                                 display_name=f"Video {i + 1} FPS",
                                 tooltip=f"Source FPS for reference_video_{i}; connect Get Video Components' fps output.")
                  for i in range(3)],
            ],
            outputs=[io.String.Output(display_name=name) for name in (
                "h3_prompt", "selected_skill", "detected_mode", "moss_positive_prompt",
                "moss_negative_prompt", "moss_parameters", "thinking", "system_prompt",
            )],
        )

    @classmethod
    def fingerprint_inputs(cls, skill=DEFAULT_SKILL_ID, **kwargs):
        return skill_content_hash(skill or "auto")

    @classmethod
    def execute(cls, clip, prompt, max_length, sampling_mode, skill=DEFAULT_SKILL_ID, duration=10.0,
                mode="auto", thinking=False, mtp="auto", system_prompt="",
                reference_images: io.Autogrow.Type = None, reference_videos: io.Autogrow.Type = None,
                video_fps_0=24.0, video_fps_1=24.0, video_fps_2=24.0,
                unload_after_inference=True):
        with qwen_adapter.unload_clip_after_inference(clip, unload_after_inference):
            images = _ordered_inputs(reference_images)
            source_videos = _ordered_inputs(reference_videos)
            video_fps = dict(zip((f"reference_video_{i}" for i in range(3)), (video_fps_0, video_fps_1, video_fps_2)))
            videos = {key: normalize_video_frames(frames, video_fps.get(key, 24.0)) for key, frames in source_videos.items()}
            image_count = sum(batch.shape[0] for batch in images.values())
            video_count = len(videos)
            routing_request = prompt
            if system_prompt.strip():
                routing_request += "\n\nAdditional system instructions:\n" + system_prompt.strip()
            if mode == "auto":
                mode = "ref2va" if image_count > 9 else detect_h3_mode(image_count, min(video_count, 3))
                if mode is None and skill in {"none", MOSS_SKILL_ID}:
                    mode = "ref2va"
                if mode is None:
                    mode = parse_mode_selection(_route(clip, mode_router_prompt(routing_request, image_count)), image_count)

            assets = f"{image_count} pictures, {video_count} videos"
            selected = (
                parse_skill_selection(_route(clip, router_prompt(routing_request, mode, assets)))
                if SKILL_REGISTRY else "none"
            ) if skill == "auto" else skill
            parts = []
            if selected != "none":
                parts.append(skill_system_prompt(selected, mode, duration))
            if system_prompt.strip():
                parts.append(system_prompt.strip())
            parts.append(LOCAL_CONTRACT)
            compiled_system = "\n\n".join(parts)
            media_notes = []
            if image_count:
                media_notes.append(f"The {image_count} connected pictures are Picture 1 through Picture {image_count}, in input order.")
            for i, (key, video) in enumerate(source_videos.items(), 1):
                fps = float(video_fps.get(key, 24.0))
                media_notes.append(f"Video {i}: {video.shape[0]} source frames at {fps:g} FPS ({video.shape[0] / fps:.3f} seconds), "
                                   "normalized to 24 FPS for native visual understanding; visual content only.")
            prepared_prompt = "User request:\n" + prompt
            prepared_prompt += f"\n\nInput mode: {mode.upper()}. Target duration when writing a video prompt: {duration:.2f} seconds."
            if media_notes:
                prepared_prompt += "\nConnected media:\n" + "\n".join(media_notes)

            out = TextGenerateV2.execute(
                clip=clip, prompt=prepared_prompt, max_length=max_length, sampling_mode=sampling_mode,
                thinking=thinking, use_default_template=True, mtp=mtp, system_prompt=compiled_system,
                images=images, videos=videos,
            )
            text, reasoning = out.args[:2]
            if not text.strip():
                raise ValueError("No final prompt was generated. Turn thinking off or increase max_length; see the model's token budget.")
            moss = parse_moss_prompt(text) if selected == MOSS_SKILL_ID else ("", "", "")
            return io.NodeOutput(text, selected, mode, *moss, reasoning, compiled_system, ui={"text": [text]})
