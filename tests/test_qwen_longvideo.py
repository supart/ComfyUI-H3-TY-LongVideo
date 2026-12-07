"""Native H3 generation preserves contracts and repairs at most once."""
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
package = types.ModuleType("h3lv_native_engine_test")
package.__path__ = [str(ROOT)]
sys.modules.setdefault(package.__name__, package)
engine = importlib.import_module(package.__name__ + ".qwen_h3_engine")

VALID = ("integrated_multimodal_description:\n[Shot 1] 保持已批准的连续姿态。\n"
         "overall_soundscape: 由提供的音频驱动表演。\nnon_diegetic_music: 无")
IMAGE_VALID = VALID.replace("保持已批准", "首帧与 <Picture 1> 对齐，保持已批准")


class QwenLongVideoTests(unittest.TestCase):
    def run_engine(self, responses, **kwargs):
        model = engine.QwenH3Engine({}, clip=object())
        with patch.object(engine.qwen_adapter, "native_generate", side_effect=[(r, "思考") for r in responses]) as generate:
            result = model.generate("已批准的连续姿态", duration=10, **kwargs)
        return result, model, generate

    def test_valid_result_is_single_native_call(self):
        result, model, generate = self.run_engine([VALID])
        self.assertEqual(result, VALID)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(model.last_metadata["backend"], "native")
        self.assertFalse(model.last_metadata["repaired"])

    def test_invalid_result_repaired_once_with_original_and_error(self):
        result, model, generate = self.run_engine(["invalid", VALID])
        self.assertEqual(result, VALID)
        self.assertTrue(model.last_metadata["repaired"])
        repair_prompt = generate.call_args_list[1].args[1]
        self.assertIn("已批准的连续姿态", repair_prompt)
        self.assertIn("invalid", repair_prompt)
        self.assertIn("简体中文", repair_prompt)

    def test_second_invalid_result_blocks_h3(self):
        with self.assertRaisesRegex(RuntimeError, "校验失败"):
            self.run_engine(["bad", "still bad"])

    def test_valid_external_draft_does_not_generate_again(self):
        result, _model, generate = self.run_engine([], draft=VALID, mode="t2va")
        self.assertEqual(result, VALID)
        generate.assert_not_called()

    def test_bad_external_draft_is_repaired_once(self):
        result, _model, generate = self.run_engine([VALID], draft="bad", mode="t2va")
        self.assertEqual(result, VALID)
        self.assertEqual(generate.call_count, 1)

    def test_repair_with_no_camera_movement_passes_speaking_audit(self):
        fixed = VALID.replace("保持已批准的连续姿态", "镜头固定，无推镜、拉镜、变焦或平移")
        result, model, generate = self.run_engine(
            [fixed], draft="English draft requiring repair", mode="t2va", performance_mode="speaking")
        self.assertEqual(result, fixed)
        self.assertTrue(model.last_metadata["repaired"])
        self.assertEqual(generate.call_count, 1)

    def test_one_image_uses_short_route_then_preserves_reference_tensor(self):
        image = types.SimpleNamespace(shape=(1, 8, 8, 3))
        result, _model, generate = self.run_engine(["i2va", IMAGE_VALID], images=[image])
        self.assertEqual(result, IMAGE_VALID)
        route = generate.call_args_list[0].args[2]
        self.assertEqual(route["max_tokens"], 64)
        self.assertFalse(route["think_mode"])
        self.assertEqual(route["sampling_mode"]["sampling_mode"], "off")
        self.assertIs(generate.call_args_list[1].kwargs["images"]["image0"], image)

    def test_positive_motion_is_repaired_before_h3(self):
        waving = VALID.replace("保持已批准的连续姿态", "挥手")
        result, _model, generate = self.run_engine([waving, VALID], performance_mode="speaking")
        self.assertEqual(result, VALID)
        self.assertIn("未批准动作", generate.call_args_list[1].args[1])

    def test_approved_motion_is_allowed(self):
        waving = VALID.replace("保持已批准的连续姿态", "挥手")
        _result, _model, generate = self.run_engine([waving], performance_mode="speaking", approved_motion="挥手")
        self.assertEqual(generate.call_count, 1)

    def test_interruption_propagates_before_generation(self):
        with patch.object(engine, "_check_interrupted", side_effect=InterruptedError("stop")):
            with self.assertRaises(InterruptedError):
                self.run_engine([])

    def test_timeline_and_no_dialogue_validators_remain(self):
        prompt = "[Shot 1] 连续镜头\nAt 00:00.000–00:01.000\n素材说明：参考图"
        self.assertIn("时间锚点", "".join(engine._validate_h3_output(VALID, prompt, "t2va", 0, 0)))
        dialogue = VALID + "\n<d>[Chinese]未经批准的对白</d>"
        self.assertTrue(engine._validate_h3_output(dialogue, "request", "t2va", 0, 0))
        self.assertNotIn("素材说明", engine._timeline_contract(prompt))

    def test_speaking_and_singing_have_separate_performance_rules(self):
        speaking = engine._long_video_system_prompt("speaking")
        speech_light = engine._long_video_system_prompt("speech_light")
        singing = engine._long_video_system_prompt("singing")
        self.assertIn("数字人口播模式", speaking)
        self.assertIn("固定机位", speech_light)
        self.assertIn("唱歌/MV模式", singing)
        self.assertNotIn("固定机位", singing)
        self.assertIn("获批的轻微动作", speaking)
        self.assertIn("只执行已批准的镜头运动", singing)

    def test_video_is_native_tensor_not_contact_sheet(self):
        video = types.SimpleNamespace(shape=(240, 8, 8, 3))
        valid = ("subject_definitions: <Video 1> 为源视频。\nsummary: 连续表演。\n"
                 "retention_analysis: 保留动作。\ndetailed_description: [Shot 1] 保持原有主体。\n"
                 "overall_soundscape: 参考音频。\nnon_diegetic_music: 无")
        _result, _model, generate = self.run_engine([valid], videos=[video])
        self.assertIs(generate.call_args.kwargs["videos"]["video0"], video)
        self.assertIn("10.000 秒", generate.call_args.args[1])
        self.assertNotIn("拼图", generate.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
