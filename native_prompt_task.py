"""Queued LongVideo expansion and pre-generation contract validation."""
import hashlib
import json
from pathlib import Path

from comfy_api.latest import io

from . import qwen_adapter
from .native_skill.media import normalize_video_frames
from .qwen_h3_engine import QwenH3Engine, _autogrow_values


class NativePromptTask(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TY_H3LVPromptTask",
            display_name="TY H3 长视频 · 原生扩写与校验",
            category="TY/H3 长视频",
            inputs=[
                io.Clip.Input("clip"),
                io.String.Input("prompt", multiline=True),
                io.Float.Input("duration", default=10.0, min=1, max=60),
                io.String.Input("config_json", multiline=True),
                io.String.Input("performance_mode", default="singing"),
                io.String.Input("approved_motion", default="", multiline=True),
                io.Autogrow.Input("reference_images", optional=True,
                    template=io.Autogrow.TemplateNames(io.Image.Input("image"),
                        names=[f"reference_image_{i}" for i in range(9)], min=0)),
                io.Autogrow.Input("reference_videos", optional=True,
                    template=io.Autogrow.TemplateNames(io.Image.Input("video"),
                        names=[f"reference_video_{i}" for i in range(3)], min=0)),
                *[io.Float.Input(f"video_fps_{i}", default=24.0, min=0.001,
                    optional=True) for i in range(3)],
                io.String.Input("draft", optional=True, force_input=True),
                io.String.Input("h3_mode", default="", optional=True),
                io.Boolean.Input("unload_after_inference", default=True),
                io.String.Input("regeneration_nonce", default="", optional=True),
            ],
            outputs=[io.String.Output(display_name="h3_prompt")],
        )

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        digest = hashlib.sha256()
        for name in ("qwen_h3_engine.py", "native_prompt_task.py", "execution_bridge.py"):
            digest.update(Path(__file__).with_name(name).read_bytes())
        return digest.hexdigest()

    @classmethod
    def execute(cls, clip, prompt, duration, config_json, performance_mode="singing",
                approved_motion="", reference_images=None, reference_videos=None,
                video_fps_0=24.0, video_fps_1=24.0, video_fps_2=24.0,
                draft=None, h3_mode="", unload_after_inference=True,
                regeneration_nonce=""):
        config = json.loads(config_json)
        rates = (video_fps_0, video_fps_1, video_fps_2)
        videos = []
        for key, frames in sorted((reference_videos or {}).items(),
                                  key=lambda item: int(item[0].rsplit("_", 1)[-1])):
            if frames is not None:
                slot = int(key.rsplit("_", 1)[-1])
                videos.append(normalize_video_frames(frames, rates[slot]))
        engine = QwenH3Engine(config, clip=clip)
        with qwen_adapter.unload_clip_after_inference(clip, unload_after_inference):
            result = engine.generate(
                prompt, images=_autogrow_values(reference_images), videos=videos,
                duration=duration, draft=draft, mode=h3_mode or None,
                performance_mode=performance_mode, approved_motion=approved_motion)
        return io.NodeOutput(result, ui={"text": [result],
                                       "qwen_metadata": [engine.last_metadata]})
