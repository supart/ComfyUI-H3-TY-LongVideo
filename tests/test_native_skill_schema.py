"""CPU-only native API checks. Set TY_H3LV_COMFYUI_ROOT to an installed ComfyUI."""

import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


class NativeSkillSchemaTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TY_H3LV_COMFYUI_ROOT"), "Set TY_H3LV_COMFYUI_ROOT for real native API checks")
    def test_real_schema_exports_and_temporal_resampling(self):
        package_root = Path(__file__).resolve().parents[1] / "native_skill"
        code = textwrap.dedent("""
            import importlib.util
            import math
            import os
            import sys
            import types

            sys.path.insert(0, os.environ["TY_H3LV_COMFYUI_ROOT"])
            from comfy.cli_args import args
            args.cpu = True
            import torch
            from comfy_api.internal import _ComfyNodeInternal, first_real_override
            from comfy_api.latest import io
            from comfy_extras.nodes_textgen import TextGenerateV2
            from unittest.mock import patch

            root = sys.argv[1]
            plugin = os.path.dirname(root)
            parent_name = "_native_skill_parent"
            parent = types.ModuleType(parent_name)
            parent.__path__ = [plugin]
            sys.modules[parent_name] = parent
            spec = importlib.util.spec_from_file_location(parent_name + ".native_skill", root + "/__init__.py",
                                                         submodule_search_locations=[root])
            package = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = package
            spec.loader.exec_module(package)
            node = package.TYH3LVNativeSkillPrompt
            assert issubclass(node, _ComfyNodeInternal)
            schema = node.GET_SCHEMA()
            assert schema.node_id == "TY_H3LVNativeSkillPrompt"
            unload = next(item for item in schema.inputs if item.id == "unload_after_inference")
            assert unload.default is True
            info = node.GET_NODE_INFO_V1()
            assert len(info["output"]) == 8
            assert tuple(info["output_name"]) == (
                "h3_prompt", "selected_skill", "detected_mode", "moss_positive_prompt",
                "moss_negative_prompt", "moss_parameters", "thinking", "system_prompt")
            for index in range(3):
                fps = info["input"]["optional"][f"video_fps_{index}"]
                assert fps[0] == "FLOAT" and fps[1]["default"] == 24.0
            assert first_real_override(node, "fingerprint_inputs") is not None
            assert len(node.fingerprint_inputs(skill="auto")) == 64
            assert node.fingerprint_inputs(skill="none") == "none"
            assert [item.id for item in schema.inputs][-3:] == ["video_fps_0", "video_fps_1", "video_fps_2"]
            management = types.SimpleNamespace(unload_model_and_clones=lambda *args, **kwargs: None)
            with patch.object(TextGenerateV2, "execute", return_value=io.NodeOutput("visible text", "reasoning")):
                with patch.dict(sys.modules, {"comfy.model_management": management}):
                    result = node.execute(clip=types.SimpleNamespace(patcher=object()), prompt="Describe", max_length=64,
                                          sampling_mode={"sampling_mode": "off"}, skill="none", mode="t2va")
            assert result.args[0] == "visible text" and result.args[6] == "reasoning"
            assert len(result.args) == 8 and result.ui == {"text": ["visible text"]}

            for count, fps in ((24, 24), (120, 30), (60, 60), (25, 25), (2, 2), (300, 29.97), (1, 60)):
                frames = torch.arange(count, dtype=torch.float32).reshape(-1, 1, 1, 1).expand(-1, 2, 2, 3)
                output = package.normalize_video_frames(frames, fps)
                assert output.shape[0] == max(1, math.floor(count * 24 / fps + .5)), (count, fps, output.shape)
                assert output.dtype == frames.dtype and output.device == frames.device
                if fps == 24:
                    assert output is frames
                labels = output[:, 0, 0, 0].tolist()
                assert labels == sorted(labels) and labels[0] == 0
                assert abs(len(labels) / 24 - count / fps) <= 1 / 24
            for fps in (0, -1, float("inf"), float("nan")):
                try:
                    package.normalize_video_frames(torch.zeros((1, 2, 2, 3)), fps)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Invalid FPS accepted")
            try:
                package.normalize_video_frames(torch.zeros((0, 2, 2, 3)), 24)
            except ValueError:
                pass
            else:
                raise AssertionError("Empty frame batch accepted")
            assert not torch.cuda.is_initialized(), "CPU schema check initialized CUDA"
            assert not any("llama_cpp" in name for name in sys.modules)
            print("NATIVE_SKILL_SCHEMA_AND_FPS_OK")
        """)
        result = subprocess.run([sys.executable, "-B", "-c", code, str(package_root)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("NATIVE_SKILL_SCHEMA_AND_FPS_OK", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
