"""Graph contracts for native, queue-owned LongVideo expansion."""
import copy
import asyncio
import importlib
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
package = types.ModuleType("h3lv_native_bridge_test")
package.__path__ = [str(ROOT)]
sys.modules.setdefault(package.__name__, package)
bridge = importlib.import_module(package.__name__ + ".execution_bridge")
review = importlib.import_module(package.__name__ + ".director_review")
controller = importlib.import_module(package.__name__ + ".controller")


def snapshot(external=True, unload_after_inference=True):
    config = bridge.qwen_adapter.normalize_qwen_config({})
    config["unload_after_inference"] = unload_after_inference
    value = {"loader_id": "1", "video_id": "40", "qwen_config": config, "prompt": {
        "1": {"class_type": "TY_H3LVUnified", "inputs": {}},
        "10": {"class_type": "LoadImage", "inputs": {"image": "person.png"}},
        "11": {"class_type": "LoadImage", "inputs": {"image": "scene.png"}},
        "30": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": {
            "prompt": "old", "ref_images.ref_image_0": ["10", 0],
            "ref_images.ref_image_1": ["11", 0], "length": ["1", 3]}},
        "40": {"class_type": "VHS_VideoCombine", "inputs": {"images": ["30", 0]}},
    }}
    if external:
        value["prompt"].update({
            "19": {"class_type": "CLIPLoader", "inputs": {"clip_name": config["llm_model"], "type": "stable_diffusion", "device": "default"}},
            "20": {"class_type": "TY_H3LVNativeSkillPrompt", "inputs": {
                "clip": ["19", 0], "prompt": ["1", 2], "duration": 10,
                "skill": "h3-prompt-writing", "thinking": False, "max_length": 4096,
                "unload_after_inference": unload_after_inference,
                "reference_images.reference_image_0": ["10", 0]}},
            "21": {"class_type": "ShowText", "inputs": {"text": ["20", 0]}},
        })
        value["prompt"]["30"]["inputs"]["prompt"] = ["21", 0]
    return value


def plan():
    return {"mode": "singing", "sample_rate": 100, "fps": 24,
            "segments": [{"index": 0, "start_sample": 0, "end_sample": 1000,
                          "generation_frames": 264, "prompt": "已审请求", "prompt_kind": "brief"}]}


class ExecutionBridgeTests(unittest.TestCase):
    def apply(self, value, project=None):
        project = project or plan()
        graph = copy.deepcopy(value["prompt"])
        with patch.object(review, "effective_segment_brief", return_value="已批准的连续镜头"):
            metadata = bridge.apply_execution_contract(None, value, graph, project, project["segments"][0])
        return graph, metadata

    def test_direct_path_builds_native_queue_graph_without_running_model(self):
        value = snapshot(False)
        with patch.object(bridge.qwen_adapter, "native_generate", side_effect=AssertionError("inference before queue")):
            graph, meta = self.apply(value)
        target = graph["30"]["inputs"]["prompt"][0]
        self.assertEqual(graph[target]["class_type"], "TY_H3LVPromptTask")
        clip = graph[graph[target]["inputs"]["clip"][0]]
        self.assertEqual(clip["class_type"], "CLIPLoader")
        self.assertEqual(clip["inputs"]["clip_name"], value["qwen_config"]["llm_model"])
        self.assertEqual(meta["prompt_output_id"], target)
        self.assertEqual(meta["expander"], "native_qwen")

    def test_external_native_skill_keeps_user_skill_and_draft_for_pre_h3_validation(self):
        graph, meta = self.apply(snapshot())
        inputs = graph[meta["prompt_output_id"]]["inputs"]
        self.assertEqual(inputs["draft"], ["21", 0])
        self.assertEqual(inputs["h3_mode"], ["20", 2])
        self.assertEqual(inputs["clip"], ["19", 0])
        self.assertEqual(graph["20"]["inputs"]["skill"], "h3-prompt-writing")
        self.assertEqual(graph["20"]["inputs"]["max_length"], 4096)
        self.assertEqual(graph["20"]["inputs"]["prompt"], "已批准的连续镜头")

        self.assertTrue(inputs["unload_after_inference"])
        self.assertTrue(json.loads(inputs["config_json"])["unload_after_inference"])

    def test_external_unload_choice_reaches_hidden_expansion(self):
        graph, meta = self.apply(snapshot(unload_after_inference=False))
        inputs = graph[meta["prompt_output_id"]]["inputs"]
        self.assertFalse(inputs["unload_after_inference"])
        self.assertFalse(json.loads(inputs["config_json"])["unload_after_inference"])
        self.assertNotIn("unload_after_inference", review.DIRECTOR_QWEN_FIELDS)

    def test_direct_unload_choice_reaches_hidden_expansion(self):
        graph, meta = self.apply(snapshot(external=False, unload_after_inference=False))
        inputs = graph[meta["prompt_output_id"]]["inputs"]
        self.assertFalse(inputs["unload_after_inference"])
        self.assertFalse(json.loads(inputs["config_json"])["unload_after_inference"])

    def test_unified_node_unload_choice_is_read_from_workflow_input(self):
        prompt = {"1": {"class_type": "TY_H3LVUnified", "inputs": {
            "llm_model": "qwen3.8_27b_w4a8.safetensors",
            "unload_after_inference": False}}}
        config = bridge.qwen_config_from_prompt(prompt, "1")
        self.assertFalse(config["unload_after_inference"])
        prompt["1"]["inputs"].pop("unload_after_inference")
        self.assertTrue(bridge.qwen_config_from_prompt(prompt, "1")["unload_after_inference"])

    def test_old_gguf_canvas_fails_with_migration_message(self):
        value = snapshot()
        value["prompt"]["20"]["class_type"] = "QwenH3PromptLocal"
        with self.assertRaisesRegex(ValueError, "迁移"):
            self.apply(value)

    def test_legacy_config_cannot_silently_switch_model(self):
        value = snapshot(False)
        value["qwen_config"] = {"llm_model": "old.gguf"}
        with self.assertRaisesRegex(ValueError, "GGUF"):
            self.apply(value)

    def test_final_text_bypasses_expansion_exactly(self):
        project = plan()
        project["segments"][0].update(prompt_kind="final", prompt="人工最终文本\n[Shot 1]")
        value = snapshot()
        value["prompt"]["20"]["class_type"] = "QwenH3PromptLocal"
        graph, meta = self.apply(value, project)
        self.assertEqual(graph["30"]["inputs"]["prompt"], "人工最终文本\n[Shot 1]")
        self.assertNotIn("20", graph)
        self.assertEqual(meta["prompt_kind"], "final")

    def test_duration_uses_generation_frames_not_audio_content(self):
        graph, meta = self.apply(snapshot(False))
        self.assertEqual(graph[meta["prompt_output_id"]]["inputs"]["duration"], 11)
        self.assertEqual(meta["content_duration_seconds"], 10)

    def test_six_reference_slots_and_preview_survive(self):
        value = snapshot(False)
        value["prompt"]["30"]["inputs"].update({f"ref_images.ref_image_{i}": ["1", 5+i] for i in range(6)})
        value["prompt"]["50"] = {"class_type": "PreviewImage", "inputs": {"images": ["1", 5]}}
        graph, meta = self.apply(value)
        self.assertEqual(meta["reference_count"], 6)
        for i in range(6):
            self.assertEqual(graph[meta["prompt_output_id"]]["inputs"][f"reference_images.reference_image_{i}"], ["1", 5+i])
        self.assertIn("50", graph)
        self.assertIn("50", bridge.execution_output_ids(value, graph))

    def test_nonconsecutive_reference_slots_keep_numeric_order(self):
        value = snapshot(False)
        h3 = value["prompt"]["30"]["inputs"]
        del h3["ref_images.ref_image_0"]
        h3["ref_images.ref_image_5"] = ["10", 0]
        graph, meta = self.apply(value)
        task = graph[meta["prompt_output_id"]]["inputs"]
        self.assertEqual(task["reference_images.reference_image_0"], ["11", 0])
        self.assertEqual(task["reference_images.reference_image_1"], ["10", 0])

    def test_real_video_fps_is_bound_to_components(self):
        value = snapshot(False)
        value["prompt"]["8"] = {"class_type": "GetVideoComponents", "inputs": {}}
        value["prompt"]["30"]["inputs"]["ref_videos.ref_video_0"] = ["8", 0]
        graph, meta = self.apply(value)
        task = graph[meta["prompt_output_id"]]["inputs"]
        self.assertEqual(task["reference_videos.reference_video_0"], ["8", 0])
        self.assertEqual(task["video_fps_0"], ["8", 2])

    def test_vhs_uses_loaded_fps_not_source_fps(self):
        value = snapshot(False)
        value["prompt"]["8"] = {"class_type": "VHS_LoadVideo", "inputs": {}}
        value["prompt"]["30"]["inputs"]["ref_videos.ref_video_0"] = ["8", 0]
        graph, meta = self.apply(value)
        fps_id = graph[meta["prompt_output_id"]]["inputs"]["video_fps_0"][0]
        self.assertEqual(graph[fps_id]["class_type"], "VHS_VideoInfoLoaded")
        self.assertEqual(graph[fps_id]["inputs"]["video_info"], ["8", 3])

    def test_approved_motion_and_regeneration_nonce_reach_task(self):
        project = plan()
        project["mode"] = "speaking"
        project["segments"][0]["regeneration_nonce"] = "take-2"
        project["approved_director"] = {"segments": [{"beats": [{"motion": "minimal_gesture", "pose": "轻轻抬手"}]}]}
        graph, meta = self.apply(snapshot(False), project)
        task = graph[meta["prompt_output_id"]]["inputs"]
        self.assertEqual(task["regeneration_nonce"], "take-2")
        self.assertIn("轻轻抬手", task["approved_motion"])
        self.assertIn("最高优先级", task["prompt"])

    def test_multiple_h3_is_rejected(self):
        value = snapshot(False)
        value["prompt"]["31"] = copy.deepcopy(value["prompt"]["30"])
        with self.assertRaisesRegex(ValueError, "只有一个"):
            self.apply(value)

    def test_changed_director_config_requires_reapproval(self):
        project = plan()
        project.update(planning_method="qwen", director_qwen_config=bridge.qwen_adapter.normalize_qwen_config({"seed": 123}))
        with self.assertRaisesRegex(ValueError, "重新"):
            self.apply(snapshot(False), project)

    def test_rules_orphan_qwen_stays_inert(self):
        value = snapshot(False)
        value.pop("qwen_config")
        value["prompt"]["20"] = {"class_type": "QwenH3PromptLocal", "inputs": {}}
        graph, meta = self.apply(value)
        self.assertEqual(meta, {})
        self.assertEqual(graph, value["prompt"])

    def test_motion_audit_respects_negation_and_approved_actions(self):
        self.assertEqual(bridge.audit_expanded_prompt("The cat has pointed ears; no hand gestures.", "speaking"), [])
        self.assertEqual(bridge.audit_expanded_prompt("轻轻抬手。镜头变焦。", "speaking", "轻轻抬手"), ["镜头运动"])
        self.assertEqual(bridge.audit_expanded_prompt("挥手", "singing"), [])

    def test_motion_audit_accepts_explicit_chinese_and_english_prohibitions(self):
        for text in (
            "镜头保持固定，无推镜、拉镜、变焦或平移。",
            "摄像机保持绝对静止，没有任何推拉、变焦或摇移。",
            "禁止推镜，拉镜和变焦。",
            "不进行变焦。", "背景不发生变化。", "没有新增道具。",
            "Throughout the entire sequence, the camera remains perfectly static with no panning, zooming, or movement.",
        ):
            with self.subTest(text=text):
                self.assertEqual(bridge.audit_expanded_prompt(text, "speaking"), [])

    def test_motion_audit_does_not_let_other_clauses_hide_camera_movement(self):
        for text in (
            "不变焦，但缓慢平移。", "人物保持姿态，镜头缓慢平移。",
            "无对白，镜头平移。", "No zooming. The camera pans left.",
            "No gestures, the camera pans left.", "No zooming, but panning left.",
            "The camera only zooms slowly.", "The camera pans; no gestures.",
            "The camera is panning left.",
        ):
            with self.subTest(text=text):
                self.assertEqual(bridge.audit_expanded_prompt(text, "speaking"), ["镜头运动"])

    def test_motion_audit_does_not_confuse_adverbs_with_negation(self):
        for text, finding in (
            ("镜头不断缓慢变焦", "镜头运动"), ("镜头不停地变焦", "镜头运动"),
            ("镜头不但平移还变焦", "镜头运动"), ("镜头无缝平移", "镜头运动"),
            ("人物不时点头", "头肩动作"), ("她无声地抬手", "抬手"),
        ):
            with self.subTest(text=text):
                self.assertEqual(bridge.audit_expanded_prompt(text, "speaking"), [finding])

    def test_history_uses_explicit_binding(self):
        history = {"outputs": {"other": {"text": ["wrong"]}, "task": {"text": ["right"]}}}
        self.assertEqual(bridge.bound_prompt_from_history(history, "task"), "right")
        self.assertEqual(bridge.bound_prompt_from_history(history, None), "")

    def test_native_failure_and_cancellation_do_not_unload_other_queue_models(self):
        for error in (ValueError("validation failed"), asyncio.CancelledError()):
            with self.subTest(error=type(error).__name__):
                value = snapshot(False)
                with patch.dict(sys.modules, {"execution": types.ModuleType("execution"),
                                              "folder_paths": types.ModuleType("folder_paths")}), \
                     patch.object(controller, "project_path", return_value=Path("unused")), \
                     patch.object(Path, "read_text", return_value=json.dumps(value)), \
                     patch.object(Path, "write_text"), \
                     patch.object(controller, "normalize_output_contract", return_value=value), \
                     patch.object(controller, "normalize_legacy_workflow_nodes", return_value=(value["prompt"], [])), \
                     patch.object(controller, "ensure_video_workflow_metadata"), \
                     patch.object(controller, "read_plan", side_effect=[error, {}, {}]), \
                     patch.object(controller, "write_plan"), \
                     patch.object(controller, "release_comfy_resources") as cleanup:
                    if isinstance(error, asyncio.CancelledError):
                        with self.assertRaises(asyncio.CancelledError):
                            asyncio.run(controller.execute_project("unused", "p", object()))
                    else:
                        asyncio.run(controller.execute_project("unused", "p", object()))
                    cleanup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
