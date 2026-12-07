import importlib.util
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("native_workflow_migration", ROOT / "tools/migrate_native_workflow.py")
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class WorkflowMigrationTests(unittest.TestCase):
    def test_full_workflow_preserves_media_and_output_wiring(self):
        source = json.loads((ROOT / "examples/07_长视频全原生_数字人口播_3步V1.json").read_text(encoding="utf-8"))
        before = json.dumps(source, sort_keys=True)
        migrated = migration.migrate(source, fresh_project=True)
        self.assertEqual(json.dumps(source, sort_keys=True), before)
        nodes = {node["id"]: node for node in migrated["nodes"]}
        old_nodes = {node["id"]: node for node in source["nodes"]}
        for link in migrated["links"]:
            source_node, target = nodes[link[1]], nodes[link[3]]
            self.assertIn(link[0], source_node["outputs"][link[2]]["links"])
            self.assertEqual(target["inputs"][link[4]]["link"], link[0])
        for old in source["links"]:
            new = next(link for link in migrated["links"] if link[0] == old[0])
            self.assertEqual(new[:4], old[:4])
            self.assertEqual(nodes[new[3]]["inputs"][new[4]]["name"],
                             old_nodes[old[3]]["inputs"][old[4]]["name"])
        self.assertFalse(any(node["type"] == "QwenH3PromptLocal" for node in nodes.values()))
        native = next(node for node in nodes.values() if node["type"] == migration.SKILL_ID)
        self.assertEqual(len(native["outputs"]), 8)
        self.assertEqual(native["widgets_values"][12], 888)
        owner = next(node for node in nodes.values() if node["type"] == "TY_H3LVUnified")
        self.assertEqual(owner["widgets_values"][9], "")
        self.assertEqual(owner["widgets_values"][13], migration.MODEL)

    def test_native_video_connects_real_fps_and_preserves_seed(self):
        source = {"nodes": [
            {"id": 1, "type": "GetVideoComponents", "inputs": [], "outputs": [
                {"links": [1]}, {"links": []}, {"links": []}]},
            {"id": 2, "type": "TYQwenSkillPrompt", "inputs": [
                {"name": "reference_videos.reference_video_0", "type": "IMAGE", "link": 1}],
             "widgets_values": ["prompt", "h3-prompt-writing", 10, "auto", 4096,
                                "on", .7, 64, .95, .05, 1.05, 0, 888, False, "auto", ""],
             "outputs": []}], "links": [[1, 1, 0, 2, 0, "IMAGE"]]}
        migrated = migration.migrate(source)
        node = migrated["nodes"][1]
        fps = next(i for i in node["inputs"] if i["name"] == "video_fps_0")
        self.assertEqual(migrated["links"][-1][1:4], [1, 2, 2])
        self.assertEqual(fps["link"], migrated["links"][-1][0])
        old = source["nodes"][1]["widgets_values"]
        self.assertEqual(node["widgets_values"], old[:13] + [True] + old[13:] + [24, 24, 24])


if __name__ == "__main__":
    unittest.main()
