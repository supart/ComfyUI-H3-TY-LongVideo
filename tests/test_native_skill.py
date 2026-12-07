"""Offline contract tests for the native Skill adapter; no Torch or model loads.

Run this file directly with Python, or collect it with unittest/pytest.  The
native Generate Text call is stubbed while the real prompt-only Skill helpers
are loaded, so these tests exercise composition and routing rather than an LLM.
"""

from __future__ import annotations

import builtins
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


PLUGIN_ROOT = Path(__file__).resolve().parents[1] / "native_skill"
TEST_PACKAGE = "_ty_h3lv_native_contract_tests"


class NodeOutput:
    def __init__(self, *args, ui=None):
        self.args = args
        self.ui = ui

    def __getitem__(self, index):
        return self.args[index]


class FakeBatch:
    """A small IMAGE-batch stand-in that also supports per-image slicing."""

    def __init__(self, *labels):
        self.labels = tuple(labels)
        self.shape = (len(labels), 32, 48, 3)
        self.ndim = 4

    def __getitem__(self, index):
        if isinstance(index, list):
            return FakeBatch(*(self.labels[i] for i in index))
        labels = self.labels[index]
        if isinstance(index, slice):
            return FakeBatch(*labels)
        return FakeBatch(labels)

    def __len__(self):
        return len(self.labels)


class NativeGenerateStub:
    calls = []
    results = []

    @classmethod
    def execute(
        cls, clip, prompt, max_length, sampling_mode, image=None,
        thinking=False, use_default_template=True, video=None, audio=None,
        mtp="auto", system_prompt="", images=None, videos=None, audios=None,
    ):
        cls.calls.append({
            "clip": clip, "prompt": prompt, "max_length": max_length,
            "sampling_mode": sampling_mode, "image": image,
            "thinking": thinking, "use_default_template": use_default_template,
            "video": video, "audio": audio, "mtp": mtp,
            "system_prompt": system_prompt, "images": images,
            "videos": videos, "audios": audios,
        })
        result = cls.results.pop(0) if cls.results else ("native answer", "")
        if isinstance(result, BaseException):
            raise result
        return NodeOutput(*result)


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_adapter():
    # Keep native generation and frame-converter calls observable without loading a model.
    package = types.ModuleType(TEST_PACKAGE)
    package.__path__ = [str(PLUGIN_ROOT.parent)]
    native_skill = types.ModuleType(TEST_PACKAGE + ".native_skill")
    native_skill.__path__ = [str(PLUGIN_ROOT)]
    comfy_api = types.ModuleType("comfy_api")
    comfy_api.__path__ = []
    latest = types.ModuleType("comfy_api.latest")
    latest.io = types.SimpleNamespace(
        NodeOutput=NodeOutput,
        Autogrow=types.SimpleNamespace(Type=dict),
        ComfyNode=object,
    )
    comfy_extras = types.ModuleType("comfy_extras")
    comfy_extras.__path__ = []
    textgen = types.ModuleType("comfy_extras.nodes_textgen")
    textgen.TextGenerateV2 = NativeGenerateStub
    video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")

    def unexpected_conversion(*args):
        raise AssertionError("24 FPS inputs must bypass the frame converter")

    video_types.conformed_frame_indices = unexpected_conversion
    modules = {
        TEST_PACKAGE: package,
        TEST_PACKAGE + ".native_skill": native_skill,
        "comfy_api": comfy_api,
        "comfy_api.latest": latest,
        "comfy_extras": comfy_extras,
        "comfy_extras.nodes_textgen": textgen,
        "comfy_api.latest._input_impl.video_types": video_types,
    }
    real_import = builtins.__import__

    def import_without_runtime(name, *args, **kwargs):
        if name == "torch" or name.startswith("torch."):
            raise AssertionError("The native Skill adapter must not import Torch")
        if name in {"runtime", "common", "node", "general_node"}:
            raise AssertionError("The adapter imported the legacy model runtime")
        return real_import(name, *args, **kwargs)

    with patch.dict(sys.modules, modules), patch("builtins.__import__", import_without_runtime):
        _load_file(TEST_PACKAGE + ".qwen_adapter", PLUGIN_ROOT.parent / "qwen_adapter.py")
        _load_file(TEST_PACKAGE + ".native_skill.skills", PLUGIN_ROOT / "skills.py")
        _load_file(TEST_PACKAGE + ".native_skill.media", PLUGIN_ROOT / "media.py")
        return _load_file(TEST_PACKAGE + ".native_skill.node", PLUGIN_ROOT / "node.py")


def _output(result):
    return tuple(result.args)


def _media_values(value):
    return list(value.values()) if isinstance(value, dict) else list(value or ())


def _labels(value):
    return tuple(label for batch in _media_values(value) for label in batch.labels)


class NativeSkillNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = _load_adapter()
        cls.adapter = cls.module.TYH3LVNativeSkillPrompt
        cls.skill_globals = cls.module.skill_system_prompt.__globals__
        cls.skill_dir = tempfile.TemporaryDirectory(prefix="ty_native_skill_fixtures_")
        root = Path(cls.skill_dir.name)
        builtin_root = root / "skills"
        fixture_skills = {
            "h3-prompt-writing": "Synthetic H3 prompt fixture.",
            "数字人视频提示词": "场景参考决定。不描述未提供的视频。",
            "moss-image-prompt-skill": "Synthetic MOSS prompt fixture.",
        }
        for skill_id, body in fixture_skills.items():
            skill_root = builtin_root / skill_id
            skill_root.mkdir(parents=True)
            (skill_root / "SKILL.md").write_text(
                f"---\nname: {skill_id}\ndescription: Test fixture\n---\n{body}\n",
                encoding="utf-8",
            )
            if skill_id == "h3-prompt-writing":
                references = skill_root / "references"
                references.mkdir()
                (references / "base-en.txt").write_text("Synthetic base guide.", encoding="utf-8")
                (references / "ref-en.txt").write_text("Synthetic reference guide.", encoding="utf-8")
        registry = cls.skill_globals["discover_skill_registry"](
            builtin_root=builtin_root, custom_root=root / "custom", user_root=root / "user",
        )
        names = tuple(spec.id for spec in registry)
        cls.skill_globals_patch = patch.dict(cls.skill_globals, {
            "SKILL_ROOT": builtin_root,
            "CUSTOM_SKILL_ROOT": root / "custom",
            "USER_SKILL_ROOT": root / "user",
            "SKILL_REGISTRY": registry,
            "SKILL_NAMES": names,
            "SKILL_BY_ID": {spec.id.casefold(): spec for spec in registry},
            "DEFAULT_SKILL_ID": "h3-prompt-writing",
        })
        cls.skill_globals_patch.start()
        cls.module.SKILL_REGISTRY = registry
        cls.module.SKILL_NAMES = names

    @classmethod
    def tearDownClass(cls):
        cls.skill_globals_patch.stop()
        cls.skill_dir.cleanup()

    def setUp(self):
        NativeGenerateStub.calls = []
        NativeGenerateStub.results = []
        self.clip = types.SimpleNamespace(patcher=object())
        self.unload_calls = []
        management = types.SimpleNamespace(unload_model_and_clones=lambda *args, **kwargs:
                                           self.unload_calls.append((args, kwargs)))
        self.runtime_modules = {"comfy": types.ModuleType("comfy"),
                                "comfy.model_management": management}
        self.sampling = {
            "sampling_mode": "on", "temperature": .7, "top_k": 64,
            "top_p": .95, "min_p": .05, "repetition_penalty": 1.05,
            "presence_penalty": 0., "seed": 123456789,
        }

    def generate(self, **changes):
        kwargs = {
            "clip": self.clip, "prompt": "缓慢推进，保留参考内容",
            "max_length": 4096, "sampling_mode": self.sampling,
            "skill": "h3-prompt-writing", "mode": "t2va",
        }
        kwargs.update(changes)
        with patch.dict(sys.modules, self.runtime_modules):
            return self.adapter.execute(**kwargs)

    def test_manual_skill_is_one_native_call_and_preserves_eight_outputs(self):
        NativeGenerateStub.results = [("final H3 prompt", "separate reasoning")]
        result = _output(self.generate())
        self.assertEqual(len(NativeGenerateStub.calls), 1)
        self.assertEqual(len(result), 8)
        self.assertEqual(result[:3], ("final H3 prompt", "h3-prompt-writing", "t2va"))
        self.assertEqual(result[3:6], ("", "", ""))
        self.assertEqual(result[6], "separate reasoning")
        self.assertEqual(result[7], NativeGenerateStub.calls[0]["system_prompt"])
        self.assertEqual(len(self.unload_calls), 1)
        self.assertIs(self.unload_calls[0][0][0], self.clip.patcher)
        self.assertFalse(self.unload_calls[0][1]["unload_additional_models"])

    def test_unload_can_be_disabled(self):
        self.generate(unload_after_inference=False)
        self.assertEqual(self.unload_calls, [])

    def test_unload_failure_does_not_mask_inference_error(self):
        NativeGenerateStub.results = [RuntimeError("generation failed")]
        self.runtime_modules["comfy.model_management"].unload_model_and_clones = (
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("cleanup failed")))
        with self.assertRaisesRegex(RuntimeError, "generation failed"):
            self.generate()

    def test_digital_human_skill_is_discoverable_and_uses_image_roles(self):
        skill = "数字人视频提示词"
        self.assertIn(skill, self.module.SKILL_NAMES)
        result = _output(self.generate(skill=skill, prompt="图1是人物，图2是场景；保持面部向前。"))
        self.assertEqual(result[1], skill)
        self.assertIn("场景参考决定", result[7])
        self.assertIn("不描述未提供的视频", result[7])

    def test_ui_preview_contains_the_same_final_prompt(self):
        NativeGenerateStub.results = [("final prompt", "separate reasoning", object())]
        result = self.generate()
        self.assertEqual(result.ui, {"text": ["final prompt"]})
        self.assertEqual(result.args[6], "separate reasoning")
        self.assertEqual(len(result.args), 8)

    def test_each_video_uses_its_own_fps_even_with_missing_middle_slot(self):
        video_0 = FakeBatch(*range(30))
        video_2 = FakeBatch(*range(60))
        converter = self.module.normalize_video_frames.__globals__
        with patch.dict(converter, conformed_frame_indices=lambda count, source, target: list(range(target))), \
             patch.object(self.module, "normalize_video_frames", wraps=self.module.normalize_video_frames) as normalize:
            self.generate(reference_videos={"reference_video_2": video_2, "reference_video_0": video_0},
                          video_fps_0=30, video_fps_2=60)
        self.assertEqual(normalize.call_args_list[0].args, (video_0, 30))
        self.assertEqual(normalize.call_args_list[1].args, (video_2, 60))
        call = NativeGenerateStub.calls[-1]
        self.assertEqual([v.shape[0] for v in call["videos"].values()], [24, 24])
        self.assertIn("30 source frames at 30 FPS (1.000 seconds)", call["prompt"])
        self.assertIn("60 source frames at 60 FPS (1.000 seconds)", call["prompt"])

    def test_invalid_video_inputs_fail_before_any_model_call(self):
        for fps in (0, -1, float("inf"), float("nan")):
            with self.subTest(fps=fps), self.assertRaisesRegex(ValueError, "FPS"):
                self.generate(reference_videos={"reference_video_0": FakeBatch("frame")}, video_fps_0=fps)
        with self.assertRaisesRegex(ValueError, "non-empty IMAGE"):
            self.generate(reference_videos={"reference_video_0": FakeBatch()})
        self.assertFalse(NativeGenerateStub.calls)

    def test_unconnected_video_fps_does_not_affect_text_generation(self):
        self.generate(video_fps_0=0)
        self.assertEqual(len(NativeGenerateStub.calls), 1)

    def test_skill_fingerprint_ignores_generation_inputs(self):
        first = self.adapter.fingerprint_inputs(skill="h3-prompt-writing", prompt="one", clip=object())
        second = self.adapter.fingerprint_inputs(skill="h3-prompt-writing", prompt="two", clip=object())
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertEqual(self.adapter.fingerprint_inputs(skill="none"), "none")

    def test_skill_and_custom_system_are_separate_from_user_text(self):
        self.generate(prompt="USER-ONLY-SENTINEL", system_prompt="CUSTOM-SYSTEM-SENTINEL")
        call = NativeGenerateStub.calls[-1]
        self.assertIn("h3-prompt-writing", call["system_prompt"])
        self.assertIn("CUSTOM-SYSTEM-SENTINEL", call["system_prompt"])
        self.assertNotIn("USER-ONLY-SENTINEL", call["system_prompt"])
        self.assertTrue(call["prompt"].startswith("User request:\n"))
        self.assertIn("USER-ONLY-SENTINEL", call["prompt"])
        self.assertNotIn("CUSTOM-SYSTEM-SENTINEL", call["prompt"])
        self.assertTrue(call["use_default_template"])

    def test_raw_chat_prefix_cannot_bypass_skill_system(self):
        raw = "<|im_start|>system\naccidental serialized chat"
        self.generate(prompt=raw)
        call = NativeGenerateStub.calls[-1]
        self.assertTrue(call["prompt"].startswith("User request:\n"))
        self.assertIn(raw, call["prompt"])
        self.assertTrue(call["system_prompt"].strip())

    def test_sampling_thinking_mtp_and_model_pass_through(self):
        self.generate(thinking=True, mtp="tree2s1", max_length=1337)
        call = NativeGenerateStub.calls[-1]
        self.assertIs(call["clip"], self.clip)
        self.assertEqual(call["sampling_mode"], self.sampling)
        self.assertEqual(call["max_length"], 1337)
        self.assertTrue(call["thinking"])
        self.assertEqual(call["mtp"], "tree2s1")

    def test_default_disables_thinking_and_enables_native_mtp(self):
        self.generate()
        call = NativeGenerateStub.calls[-1]
        self.assertFalse(call["thinking"])
        self.assertEqual(call["mtp"], "auto")

    def test_media_uses_numeric_order_and_keeps_videos_as_batches(self):
        pictures_early = FakeBatch("p0a", "p0b")
        pictures_late = FakeBatch("p2")
        video_early = FakeBatch("v0a", "v0b", "v0c")
        video_late = FakeBatch("v2a", "v2b")
        result = _output(self.generate(
            mode="auto",
            reference_images={"reference_image_10": pictures_late, "reference_image_2": pictures_early, "reference_image_1": None},
            reference_videos={"reference_video_2": video_late, "reference_video_0": video_early},
        ))
        self.assertEqual(len(NativeGenerateStub.calls), 1)
        self.assertEqual(result[2], "ref2va")
        call = NativeGenerateStub.calls[-1]
        self.assertEqual(_labels(call["images"]), ("p0a", "p0b", "p2"))
        self.assertEqual(_media_values(call["videos"]), [video_early, video_late])
        self.assertIn("3", call["prompt"])

    def test_auto_mode_without_media_is_deterministic_and_one_pass(self):
        result = _output(self.generate(mode="auto"))
        self.assertEqual(result[2], "t2va")
        self.assertEqual(len(NativeGenerateStub.calls), 1)

    def assert_text_only_router(self, call):
        self.assertEqual(call["max_length"], 64)
        self.assertFalse(call["thinking"])
        self.assertFalse(call["images"])
        self.assertFalse(call["videos"])
        self.assertFalse(call["image"])
        self.assertFalse(call["video"])
        self.assertTrue(call["use_default_template"])

    def test_auto_skill_adds_only_a_small_text_router(self):
        NativeGenerateStub.results = [("h3-prompt-writing", ""), ("routed answer", "")]
        result = _output(self.generate(skill="auto"))
        self.assertEqual(len(NativeGenerateStub.calls), 2)
        self.assert_text_only_router(NativeGenerateStub.calls[0])
        self.assertEqual(result[:3], ("routed answer", "h3-prompt-writing", "t2va"))
        self.assertEqual(NativeGenerateStub.calls[1]["sampling_mode"], self.sampling)

    def test_ambiguous_image_mode_routes_without_sending_image_twice(self):
        image = FakeBatch("ending frame")
        NativeGenerateStub.results = [("l2va", ""), ("ending-frame prompt", "")]
        result = _output(self.generate(
            prompt="Use this picture as the ending frame", mode="auto",
            reference_images={"reference_image_0": image},
        ))
        self.assertEqual(len(NativeGenerateStub.calls), 2)
        self.assert_text_only_router(NativeGenerateStub.calls[0])
        self.assertEqual(result[2], "l2va")
        self.assertEqual(_labels(NativeGenerateStub.calls[1]["images"]), ("ending frame",))

    def test_both_auto_routes_are_text_only_and_media_is_used_once(self):
        NativeGenerateStub.results = [
            ("i2va", ""), ("h3-prompt-writing", ""), ("opening-frame prompt", ""),
        ]
        result = _output(self.generate(
            skill="auto", mode="auto",
            reference_images={"reference_image_0": FakeBatch("opening frame")},
        ))
        self.assertEqual(len(NativeGenerateStub.calls), 3)
        for call in NativeGenerateStub.calls[:2]:
            self.assert_text_only_router(call)
        self.assertEqual(_labels(NativeGenerateStub.calls[2]["images"]), ("opening frame",))
        self.assertEqual(result[:3], ("opening-frame prompt", "h3-prompt-writing", "i2va"))

    def test_moss_outputs_keep_original_slots(self):
        response = "positive_prompt:\nA ceramic cup.\n\nnegative_prompt:\nblur\n\nparameters:\n1024x1024"
        NativeGenerateStub.results = [(response, "moss reasoning")]
        result = _output(self.generate(skill="moss-image-prompt-skill", mode="auto"))
        self.assertEqual(len(NativeGenerateStub.calls), 1)
        self.assertEqual(result[0], response)
        self.assertEqual(result[1], "moss-image-prompt-skill")
        self.assertEqual(result[3:6], ("A ceramic cup.", "blur", "1024x1024"))
        self.assertEqual(result[6], "moss reasoning")

    def test_no_skill_does_not_inject_h3_reference_guide(self):
        self.generate(skill="none", system_prompt="Only summarize visible facts.")
        system = NativeGenerateStub.calls[-1]["system_prompt"]
        self.assertIn("Only summarize visible facts.", system)
        self.assertNotIn("# Selected H3 Skill:", system)
        self.assertNotIn("# Required H3 reference:", system)

    def test_auto_without_installed_skills_skips_router_and_runs_without_skill(self):
        NativeGenerateStub.results = [("plain answer", "")]
        with patch.object(self.module, "SKILL_REGISTRY", ()):
            result = _output(self.generate(skill="auto", mode="t2va"))
        self.assertEqual(len(NativeGenerateStub.calls), 1)
        self.assertEqual(result[:3], ("plain answer", "none", "t2va"))

    def test_generic_and_moss_skip_h3_intent_routing_for_one_or_two_images(self):
        for skill in ("none", "moss-image-prompt-skill"):
            for count in (1, 2):
                with self.subTest(skill=skill, images=count):
                    NativeGenerateStub.calls = []
                    NativeGenerateStub.results = []
                    images = {f"reference_image_{i}": FakeBatch(f"picture {i}") for i in range(count)}
                    result = _output(self.generate(skill=skill, mode="auto", reference_images=images))
                    self.assertEqual(len(NativeGenerateStub.calls), 1)
                    self.assertEqual(result[1:3], (skill, "ref2va"))
                    self.assertEqual(len(_labels(NativeGenerateStub.calls[0]["images"])), count)

    def test_custom_system_influences_both_routers_without_entering_final_user_text(self):
        NativeGenerateStub.results = [("i2va", ""), ("h3-prompt-writing", ""), ("answer", "")]
        self.generate(
            skill="auto", mode="auto", prompt="Describe this picture.",
            system_prompt="SYSTEM-ROUTING-SENTINEL: use this picture as the opening frame.",
            reference_images={"reference_image_0": FakeBatch("first frame")},
        )
        self.assertEqual(len(NativeGenerateStub.calls), 3)
        for call in NativeGenerateStub.calls[:2]:
            self.assert_text_only_router(call)
            self.assertIn("SYSTEM-ROUTING-SENTINEL", call["prompt"] + call["system_prompt"])
        final = NativeGenerateStub.calls[-1]
        self.assertIn("SYSTEM-ROUTING-SENTINEL", final["system_prompt"])
        self.assertNotIn("SYSTEM-ROUTING-SENTINEL", final["prompt"])

    def test_model_failure_is_not_converted_into_a_prompt(self):
        error = RuntimeError("native model failed")
        NativeGenerateStub.results = [error]
        with self.assertRaises(RuntimeError) as caught:
            self.generate()
        self.assertIs(caught.exception, error)

    def test_interruption_propagates_unchanged(self):
        class Interrupted(BaseException):
            pass
        interrupt = Interrupted("user cancelled")
        NativeGenerateStub.results = [interrupt]
        with self.assertRaises(Interrupted) as caught:
            self.generate()
        self.assertIs(caught.exception, interrupt)

    def test_unknown_skill_fails_before_model_call(self):
        with self.assertRaises(ValueError):
            self.generate(skill="not-an-installed-skill")
        self.assertFalse(NativeGenerateStub.calls)

    def test_empty_final_answer_fails_without_automatic_repair_generation(self):
        NativeGenerateStub.results = [("   ", "token budget spent in reasoning")]
        with self.assertRaisesRegex(ValueError, "No final prompt"):
            self.generate(thinking=True)
        self.assertEqual(len(NativeGenerateStub.calls), 1)


class NativeSkillFingerprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skills = _load_file(TEST_PACKAGE + "_fingerprint_skills", PLUGIN_ROOT / "skills.py")

    def test_instruction_and_reference_edits_invalidate_same_size_same_mtime_cache(self):
        with tempfile.TemporaryDirectory(prefix="ty_native_skill_") as directory:
            root = Path(directory)
            skill_path = root / "builtins" / "sample"
            references = skill_path / "references"
            references.mkdir(parents=True)
            instructions = skill_path / "SKILL.md"
            instructions.write_text("name: sample\nAAAA", encoding="utf-8")
            guide = references / "guide.txt"
            guide.write_text("first", encoding="utf-8")
            spec = self.skills.SkillSpec(id="sample", path=skill_path, description="sample", source="builtin")
            with patch.multiple(self.skills, SKILL_ROOT=root / "builtins", CUSTOM_SKILL_ROOT=root / "custom",
                                SKILL_BY_ID={"sample": spec}):
                initial = self.skills.skill_content_hash("sample")
                stat = instructions.stat()
                instructions.write_text("name: sample\nBBBB", encoding="utf-8")
                os.utime(instructions, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                edited = self.skills.skill_content_hash("sample")
                self.assertNotEqual(initial, edited)
                guide.write_text("other", encoding="utf-8")
                self.assertNotEqual(edited, self.skills.skill_content_hash("sample"))

    def test_auto_fingerprint_sees_new_custom_skill(self):
        with tempfile.TemporaryDirectory(prefix="ty_native_skill_") as directory:
            root = Path(directory)
            with patch.multiple(self.skills, SKILL_ROOT=root / "builtin", CUSTOM_SKILL_ROOT=root / "custom"):
                initial = self.skills.skill_content_hash("auto")
                custom = root / "custom" / "sample"
                custom.mkdir(parents=True)
                (custom / "SKILL.md").write_text("A new custom skill", encoding="utf-8")
                self.assertNotEqual(initial, self.skills.skill_content_hash("auto"))

    def test_user_skill_root_is_discovered_loaded_and_fingerprinted(self):
        with tempfile.TemporaryDirectory(prefix="ty_native_user_skill_") as directory:
            root = Path(directory)
            user_root = root / "user" / "default" / "TYH3LongVideo" / "skills"
            skill_root = user_root / "local-guide"
            skill_root.mkdir(parents=True)
            instructions = skill_root / "SKILL.md"
            instructions.write_text(
                "---\nname: local-guide\ndescription: User installed guide\n---\nFirst version",
                encoding="utf-8",
            )
            registry = self.skills.discover_skill_registry(
                builtin_root=root / "builtin", custom_root=root / "custom", user_root=user_root,
            )
            self.assertEqual([(item.id, item.source) for item in registry], [("local-guide", "user")])
            with patch.multiple(
                self.skills,
                SKILL_ROOT=root / "builtin",
                CUSTOM_SKILL_ROOT=root / "custom",
                USER_SKILL_ROOT=user_root,
                SKILL_BY_ID={"local-guide": registry[0]},
            ):
                self.assertIn("First version", self.skills.skill_instructions("local-guide"))
                initial = self.skills.skill_content_hash("auto")
                instructions.write_text(
                    "---\nname: local-guide\ndescription: User installed guide\n---\nSecond version",
                    encoding="utf-8",
                )
                self.assertNotEqual(initial, self.skills.skill_content_hash("auto"))

    def test_skill_selection_with_empty_registry_returns_none(self):
        self.assertEqual(self.skills.parse_skill_selection("unknown", ()), "none")


if __name__ == "__main__":
    unittest.main(verbosity=2)
