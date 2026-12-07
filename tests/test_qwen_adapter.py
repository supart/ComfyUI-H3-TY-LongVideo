"""Native inference boundary tests, without model loading or GPU execution."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("h3lv_qwen_adapter_test", ROOT / "qwen_adapter.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class NativeAdapterTests(unittest.TestCase):
    def test_import_does_not_load_models_or_runtime(self):
        result = subprocess.run([sys.executable, "-S", "-c",
            "import runpy,sys; runpy.run_path(sys.argv[1]); "
            "assert not any(n in sys.modules for n in ('nodes','torch','comfy','folder_paths'))",
            str(ROOT / "qwen_adapter.py")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_defaults_file_matches_native_configuration(self):
        saved = json.loads((ROOT / "defaults/director_config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["native_qwen"], adapter.QWEN_CONFIG_DEFAULTS)

    def test_legacy_configuration_is_rejected_without_mutation(self):
        for old in ({"llm_model": "old.gguf", "vision_model": "mmproj.gguf"},
                    {"backend": "llama.cpp"}, {"vision_model": "mmproj.gguf"}):
            before = copy.deepcopy(old)
            with self.assertRaisesRegex(ValueError, "重新预览并审核"):
                adapter.normalize_qwen_config(old)
            self.assertEqual(old, before)

    def test_native_paths_and_registered_model_are_validated(self):
        for name in ("../escape.safetensors", "C:/outside.safetensors", "/absolute.safetensors"):
            with self.assertRaises(ValueError):
                adapter.normalize_qwen_config({"llm_model": name})
        paths = types.SimpleNamespace(
            get_filename_list=lambda category: ["nested/model.safetensors", "old.gguf"],
            get_full_path_or_raise=lambda category, name: "/models/" + name)
        with patch.dict(sys.modules, {"folder_paths": paths}):
            config = adapter.validate_shared_model_config({"llm_model": "nested/model.safetensors"})
            self.assertEqual(config["llm_model"], "nested/model.safetensors")
            self.assertNotIn("old.gguf", adapter.model_options())
            with self.assertRaisesRegex(adapter.QwenAdapterUnavailable, "缺少原生模型"):
                adapter.default_model_config()

    def test_routing_budget_and_seed_use_native_values(self):
        config = adapter.normalize_qwen_config({
            "max_tokens": 16, "seed": 31, "sampling_mode": {"sampling_mode": "off", "seed": 7}})
        self.assertEqual(config["max_tokens"], 16)
        self.assertEqual(config["sampling_mode"]["seed"], 31)
        self.assertEqual(config["sampling_mode"]["sampling_mode"], "off")
        self.assertEqual(adapter.QWEN_CONFIG_DEFAULTS["sampling_mode"]["seed"], 0)

    def test_native_generate_passes_media_and_sampling_without_server(self):
        calls = []
        generator = types.SimpleNamespace(execute=lambda **kwargs:
            (calls.append(kwargs) or types.SimpleNamespace(args=(" answer ", "thought"))))
        clip, image, video = object(), object(), object()
        with patch.dict(sys.modules, {"comfy_extras.nodes_textgen": types.SimpleNamespace(TextGenerateV2=generator)}):
            result = adapter.native_generate(clip, "request", {"seed": 99},
                system_prompt="system", images={"image1": image}, videos={"video1": video})
        self.assertEqual(result, ("answer", "thought"))
        self.assertIs(calls[0]["clip"], clip)
        self.assertIs(calls[0]["videos"]["video1"], video)
        self.assertEqual(calls[0]["sampling_mode"]["seed"], 99)
        self.assertEqual(calls[0]["system_prompt"], "system")

    def test_empty_generation_fails(self):
        generator = types.SimpleNamespace(execute=lambda **kwargs: types.SimpleNamespace(args=("", "thinking")))
        with patch.dict(sys.modules, {"comfy_extras.nodes_textgen": types.SimpleNamespace(TextGenerateV2=generator)}):
            with self.assertRaisesRegex(RuntimeError, "最终文本"):
                adapter.native_generate(object(), "request", {})

    def test_director_repair_preserves_complete_chat_and_local_schema_contract(self):
        messages = [{"role": "system", "content": "导演约束"},
                    {"role": "user", "content": "原始分镜"},
                    {"role": "assistant", "content": '{"field":""}'},
                    {"role": "user", "content": "只修复缺失字段"}]
        original = copy.deepcopy(messages)
        client = adapter.QwenAdapter.create({}, clip=object())
        with patch.object(adapter, "native_generate", return_value=('{"field":"中文"}', "")) as generate:
            result = client.complete(messages, 512, response_schema={"type": "object"})
        prompt = generate.call_args.args[1]
        for turn in messages:
            self.assertIn(f"<|im_start|>{turn['role']}\n{turn['content']}", prompt)
        self.assertTrue(prompt.startswith("<|im_start|>system\n"))
        self.assertTrue(prompt.endswith("<|im_start|>assistant\n<think>\n\n</think>\n\n"))
        self.assertIn("JSON Schema", prompt)
        self.assertEqual(messages, original)
        self.assertEqual(result, '{"field":"中文"}')
        self.assertEqual(client.last_metadata["constraint_mode"], "prompt_and_local_validation")
        self.assertNotIn("usage", client.last_metadata)


if __name__ == "__main__":
    unittest.main()
