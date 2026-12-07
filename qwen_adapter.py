"""Native ComfyUI text generation for queued LongVideo tasks."""
import copy
import importlib
import json
import logging
import math
from pathlib import PurePosixPath
import time
from contextlib import contextmanager


LOGGER = logging.getLogger(__name__)


NATIVE_CONTRACT = 1
NODE_ID = "TY_H3LVNativeSkillPrompt"
DEFAULT_MODEL = "qwen3.8_27b_w4a8.safetensors"
DEFAULT_SAMPLING = {
    "sampling_mode": "on", "temperature": 0.7, "top_k": 64,
    "top_p": 0.95, "min_p": 0.05, "repetition_penalty": 1.05,
    "presence_penalty": 0.0, "seed": 0,
}
QWEN_CONFIG_DEFAULTS = {
    "backend": "native", "native_contract": NATIVE_CONTRACT,
    "skill": "long_video_director", "duration": 10.0,
    "llm_model": DEFAULT_MODEL, "clip_type": "stable_diffusion", "device": "default",
    "think_mode": False, "seed": 0, "max_tokens": 8192,
    "mtp": "auto", "sampling_mode": DEFAULT_SAMPLING,
}
QWEN_CONFIG_FIELDS = tuple(QWEN_CONFIG_DEFAULTS)
MIGRATION_ERROR = "旧 GGUF 配置不能用于原生推理；请选择原生 safetensors 模型，重新预览并审核。"


def _unload_clip(clip):
    management = importlib.import_module("comfy.model_management")
    management.unload_model_and_clones(clip.patcher, unload_additional_models=False)


@contextmanager
def unload_clip_after_inference(clip, enabled=True):
    if type(enabled) is not bool:
        raise ValueError("unload_after_inference 必须是布尔值。")
    try:
        yield
    except BaseException:
        if enabled and clip is not None:
            try:
                _unload_clip(clip)
            except Exception:
                LOGGER.warning("原生 Qwen 推理后卸载 CLIP 失败。", exc_info=True)
        raise
    else:
        if enabled and clip is not None:
            _unload_clip(clip)


class QwenAdapterUnavailable(RuntimeError):
    """The selected native model or ComfyUI runtime is unavailable."""


class QwenAdapterConfigurationError(ValueError):
    """The selected model or text request is invalid."""


def _folder_paths():
    try:
        return importlib.import_module("folder_paths")
    except ImportError as error:
        raise QwenAdapterUnavailable("ComfyUI 模型目录不可用，请在 ComfyUI 中运行。") from error


def model_options():
    try:
        names = _folder_paths().get_filename_list("text_encoders")
    except QwenAdapterUnavailable:
        names = []
    names = sorted(name for name in names if name.lower().endswith(".safetensors"))
    return tuple(dict.fromkeys([DEFAULT_MODEL, *names]))


def default_model_name():
    # Never substitute a different checkpoint merely because it is installed.
    return DEFAULT_MODEL


def _model_filename(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise QwenAdapterConfigurationError("llm_model 必须是明确的模型文件名。")
    name = value.replace("\\", "/")
    path = PurePosixPath(name)
    if name.lower().endswith(".gguf"):
        raise QwenAdapterConfigurationError(MIGRATION_ERROR)
    if (path.is_absolute() or ":" in name or ".." in path.parts
            or path.suffix.lower() != ".safetensors"):
        raise QwenAdapterConfigurationError("llm_model 必须是 text_encoders 中的 safetensors 相对路径。")
    return name


def normalize_qwen_config(config, *, defaults=None):
    if not isinstance(config, dict):
        raise QwenAdapterConfigurationError("Qwen 配置必须是对象。")
    if config.get("backend", "native") != "native":
        raise QwenAdapterConfigurationError(MIGRATION_ERROR)
    if not config.get("llm_model") and any(key in config for key in (
            "vision_model", "reasoning_effort", "context_size")):
        raise QwenAdapterConfigurationError(MIGRATION_ERROR)
    values = copy.deepcopy(QWEN_CONFIG_DEFAULTS)
    if defaults is not None:
        values.update({key: copy.deepcopy(defaults[key]) for key in QWEN_CONFIG_FIELDS if key in defaults})
    values.update({key: copy.deepcopy(config[key]) for key in QWEN_CONFIG_FIELDS if key in config})
    if values["native_contract"] != NATIVE_CONTRACT:
        raise QwenAdapterConfigurationError("原生推理契约已变化，请重新预览并审核。")
    if values["skill"] not in {"", "long_video_director"}:
        raise QwenAdapterConfigurationError("LongVideo 内部使用 long_video_director。")
    values["skill"] = "long_video_director"
    duration = values["duration"]
    if type(duration) not in (int, float) or not 1 <= duration <= 60:
        raise QwenAdapterConfigurationError("duration 必须在 1 到 60 秒之间。")
    values["duration"] = float(duration)
    values["llm_model"] = _model_filename(values["llm_model"])
    if values["clip_type"] != "stable_diffusion":
        raise QwenAdapterConfigurationError("原生 Qwen CLIPLoader 类型必须为 stable_diffusion。")
    if values["device"] not in {"default", "cpu"}:
        raise QwenAdapterConfigurationError("device 必须为 default 或 cpu。")
    if type(values["think_mode"]) is not bool:
        raise QwenAdapterConfigurationError("think_mode 必须是布尔值。")
    if type(values["seed"]) is not int or not 0 <= values["seed"] <= 0xFFFFFFFFFFFFFFFF:
        raise QwenAdapterConfigurationError("seed 必须是非负 64 位整数。")
    if type(values["max_tokens"]) is not int or not 1 <= values["max_tokens"] <= 32768:
        raise QwenAdapterConfigurationError("max_tokens 必须在 1 到 32768 之间。")
    if values["mtp"] not in {"auto", "off", "2", "3", "4", "5", "tree2s1", "tree2s2", "tree3s1", "tree4s1m8"}:
        raise QwenAdapterConfigurationError("mtp 不受支持。")
    selected = values["sampling_mode"]
    if not isinstance(selected, dict) or selected.get("sampling_mode") not in {"on", "off"}:
        raise QwenAdapterConfigurationError("sampling_mode 必须是原生采样配置对象。")
    sampling = {**DEFAULT_SAMPLING, **selected, "seed": values["seed"]}
    for key in ("temperature", "top_p", "min_p", "repetition_penalty", "presence_penalty"):
        if type(sampling[key]) not in (int, float) or not math.isfinite(sampling[key]):
            raise QwenAdapterConfigurationError(f"{key} 必须为有限数值。")
    if type(sampling["top_k"]) is not int or sampling["top_k"] < 0:
        raise QwenAdapterConfigurationError("top_k 必须是非负整数。")
    values["sampling_mode"] = {key: sampling[key] for key in DEFAULT_SAMPLING}
    return values


def validate_shared_model_config(config):
    normalized = normalize_qwen_config(config)
    paths = _folder_paths()
    name = normalized["llm_model"]
    if name not in paths.get_filename_list("text_encoders"):
        raise QwenAdapterUnavailable(f"缺少原生模型 text_encoders/{name}。")
    try:
        paths.get_full_path_or_raise("text_encoders", name)
    except FileNotFoundError as error:
        raise QwenAdapterUnavailable(f"缺少原生模型 text_encoders/{name}。") from error
    return normalized


def default_model_config():
    return validate_shared_model_config(QWEN_CONFIG_DEFAULTS)


def native_generate(clip, prompt, config, *, system_prompt="", images=None, videos=None):
    """Execute inside a ComfyUI queue node; the host owns loading and memory."""
    if clip is None:
        raise QwenAdapterConfigurationError("原生推理需要 CLIPLoader 提供 CLIP。")
    config = normalize_qwen_config(config)
    from comfy_extras.nodes_textgen import TextGenerateV2
    output = TextGenerateV2.execute(
        clip=clip, prompt=prompt, system_prompt=system_prompt,
        max_length=config["max_tokens"], sampling_mode=config["sampling_mode"],
        thinking=config["think_mode"], mtp=config["mtp"], use_default_template=True,
        images=images, videos=videos,
    )
    text, thinking = output.args
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("原生 Qwen 未返回最终文本；请关闭思考或增加输出预算。")
    return text.strip(), thinking


class QwenAdapter:
    def __init__(self, config, *, clip):
        if clip is None:
            raise QwenAdapterConfigurationError("导演原生推理需要连接 CLIPLoader。")
        self.config = normalize_qwen_config(config)
        self.clip = clip
        self.last_metadata = {}
        self.on_phase = None

    @classmethod
    def create(cls, config, *, clip):
        return cls(config, clip=clip)

    def complete(self, messages, max_tokens, enable_thinking=False, response_schema=None):
        if (not isinstance(messages, list) or not messages or any(
                not isinstance(message, dict)
                or message.get("role") not in {"system", "user", "assistant"}
                or not isinstance(message.get("content"), str) for message in messages)):
            raise QwenAdapterConfigurationError("导演 messages 必须是完整的文本对话。")
        if response_schema is not None and not isinstance(response_schema, dict):
            raise QwenAdapterConfigurationError("response_schema 必须是对象。")
        turns = copy.deepcopy(messages)
        if response_schema is not None:
            instruction = ("仅输出符合以下 JSON Schema 的 JSON 对象，不加 Markdown 或说明。"
                           "宿主会严格校验字段、中文描述和固定时间线：\n"
                           + json.dumps(response_schema, ensure_ascii=False))
            if turns[0]["role"] == "system":
                turns[0]["content"] += "\n\n" + instruction
            else:
                turns.insert(0, {"role": "system", "content": instruction})
        # Native Qwen accepts a complete ChatML prompt; retain every repair turn.
        prompt = "".join(f"<|im_start|>{turn['role']}\n{turn['content']}<|im_end|>\n" for turn in turns)
        prompt += "<|im_start|>assistant\n" + ("<think>\n" if enable_thinking else "<think>\n\n</think>\n\n")
        config = {**self.config, "max_tokens": max_tokens, "think_mode": enable_thinking}
        self.last_metadata = {"backend": "native", "constraint_mode": "prompt_and_local_validation"}
        started = time.monotonic()
        if self.on_phase:
            self.on_phase("generating")
        try:
            text, thinking = native_generate(self.clip, prompt, config)
            self.last_metadata["thinking"] = thinking
            return text
        finally:
            self.last_metadata["inference_seconds"] = time.monotonic() - started
