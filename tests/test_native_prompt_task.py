"""Task output/FPS contracts without GPU imports."""
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch, MagicMock

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "h3lv_native_prompt_test"


class NodeOutput:
    def __init__(self, *args, ui=None):
        self.args = args
        self.ui = ui


class NativePromptTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package = types.ModuleType(PACKAGE)
        package.__path__ = [str(ROOT)]
        skill = types.ModuleType(PACKAGE + ".native_skill")
        skill.__path__ = [str(ROOT / "native_skill")]
        media = types.ModuleType(PACKAGE + ".native_skill.media")
        media.normalize_video_frames = lambda frames, fps: (frames, fps)
        latest = types.ModuleType("comfy_api.latest")
        latest.io = types.SimpleNamespace(ComfyNode=object, NodeOutput=NodeOutput)
        with patch.dict(sys.modules, {PACKAGE: package, PACKAGE+".native_skill": skill,
                                      PACKAGE+".native_skill.media": media,
                                      "comfy_api.latest": latest}):
            cls.module = importlib.import_module(PACKAGE + ".native_prompt_task")

    def setUp(self):
        self.clip = types.SimpleNamespace(patcher=object())
        self.unload_calls = []
        self.comfy = types.ModuleType("comfy")
        self.comfy.__path__ = []
        self.management = types.SimpleNamespace(unload_model_and_clones=lambda *args, **kwargs:
                                                self.unload_calls.append((args, kwargs)))

    def execute(self, *args, **kwargs):
        with patch.dict(sys.modules, {"comfy": self.comfy,
                                      "comfy.model_management": self.management}):
            return self.module.NativePromptTask.execute(*args, **kwargs)

    def test_task_preserves_sparse_video_fps_and_numeric_image_order(self):
        fake = MagicMock()
        fake.generate.return_value = "validated text"
        fake.last_metadata = {"backend": "native"}
        with patch.object(self.module, "QwenH3Engine", return_value=fake) as factory:
            result = self.execute(
                self.clip, "brief", 10, "{}", reference_images={"reference_image_2": "b", "reference_image_0": "a"},
                reference_videos={"reference_video_2": "video"}, video_fps_0=25, video_fps_2=60,
                draft="draft", h3_mode="ref2va", performance_mode="speaking", approved_motion="抬手")
        factory.assert_called_once_with({}, clip=self.clip)
        self.assertEqual(fake.generate.call_args.kwargs["videos"], [("video", 60)])
        self.assertEqual(fake.generate.call_args.kwargs["images"], ["a", "b"])
        self.assertEqual(fake.generate.call_args.kwargs["draft"], "draft")
        self.assertEqual(result.args, ("validated text",))
        self.assertEqual(result.ui["text"], ["validated text"])
        self.assertEqual(len(self.unload_calls), 1)
        self.assertFalse(self.unload_calls[0][1]["unload_additional_models"])

    def test_contract_error_propagates_without_output(self):
        fake = MagicMock()
        fake.generate.side_effect = RuntimeError("contract failed")
        with patch.object(self.module, "QwenH3Engine", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "contract failed"):
                self.execute(self.clip, "brief", 10, "{}")
        self.assertEqual(len(self.unload_calls), 1)

    def test_explicit_off_skips_unloading(self):
        fake = MagicMock()
        fake.generate.return_value = "validated text"
        fake.last_metadata = {}
        with patch.object(self.module, "QwenH3Engine", return_value=fake):
            self.execute(self.clip, "brief", 10, "{}", unload_after_inference=False)
        self.assertEqual(self.unload_calls, [])

    def test_source_fingerprint_changes_when_contract_changes(self):
        with patch.object(Path, "read_bytes", return_value=b"old"):
            before = self.module.NativePromptTask.fingerprint_inputs()
        with patch.object(Path, "read_bytes", return_value=b"new"):
            after = self.module.NativePromptTask.fingerprint_inputs()
        self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()
