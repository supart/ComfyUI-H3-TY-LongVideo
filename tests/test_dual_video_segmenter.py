import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from test_plugin import controller, core, nodes


class PairedVideoTest(unittest.TestCase):
    def test_approved_pair_uses_global_frames_and_only_pads_the_tail(self):
        from comfy_execution.graph import ExecutionBlocker
        ffmpeg = controller.media_tool("ffmpeg")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def make_video(name, fps, frames, audio=False):
                args = [ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                        f"testsrc2=size=64x64:rate={fps}"]
                if audio:
                    args += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
                controller.command(args + ["-frames:v", str(frames), "-shortest", "-c:v", "libx264",
                                           "-pix_fmt", "yuv420p", str(root/name)])
            make_video("a.mp4", 24, 96, True)
            make_video("b.mp4", 30, 120)
            make_video("short.mp4", 24, 94)
            make_video("one-short.mp4", 24, 95)
            node = nodes.DualVideoSegmenter()
            def run(target, project, index=0, source="a.mp4"):
                return node.process(source, target, "speaking", 10, 8, .004096, project, index)
            folders = types.SimpleNamespace(get_input_directory=lambda: str(root))
            with patch.dict(sys.modules, {"folder_paths": folders}), \
                    patch.object(nodes, "data_root", return_value=root/"projects"), \
                    patch.object(nodes, "rules_path", return_value=root/"rules"), \
                    patch.object(nodes, "run_asr", return_value=[]):
                with self.assertRaisesRegex(ValueError, "超过一帧"):
                    run("short.mp4", "@analyze")
                with self.assertRaisesRegex(ValueError, "没有音轨"):
                    run("a.mp4", "@analyze", source="b.mp4")
                for target in ("b.mp4", "one-short.mp4"):
                    result = run(target, "@analyze")
                    self.assertTrue(all(isinstance(x, ExecutionBlocker) for x in result["result"]))
                    pid = result["ui"]["ty_h3lv_project"][0]
                    plan = core.read_plan(root/"projects", pid)
                    with self.assertRaisesRegex(ValueError, "确认"):
                        run(target, pid)
                    ends = [37, 95, 96]
                    core.edit_plan(plan, [{"end": f/24} for f in ends])
                    plan["approved"] = True
                    core.write_plan(root/"projects", plan)
                    refs = []
                    for video in ("a.mp4", target):
                        raw = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(root/video),
                            "-vf", "fps=24:round=near", "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
                        refs.append(np.frombuffer(raw, np.uint8).reshape(-1,64,64,3))
                    for index, (start, end) in enumerate(zip([0, *ends], ends)):
                        a, b, count, total, shot, audio, vocals, prompt, prefix = run(target, pid, index)
                        self.assertIs(shot["frames"], a)
                        self.assertIs(shot["audio"], audio)
                        self.assertEqual((shot["width"], shot["height"], shot["gen_length"]), (64, 64, total))
                        self.assertEqual((shot["start"], shot["end"], shot["length"]), (start, end, end-start))
                        self.assertEqual(shot["prompt"], prompt)
                        self.assertTrue(prefix.endswith(f"/takes/seg_{index:04d}"))
                        for track in (audio, vocals):
                            self.assertEqual(track["waveform"].shape[-1], nodes.math_ceil_samples(total, track["sample_rate"]))
                        self.assertEqual(count, 3)
                        self.assertEqual(total, plan["segments"][index]["generation_frames"])
                        for batch, ref in zip((a, b), refs):
                            self.assertEqual(tuple(batch.shape), (total,64,64,3))
                            expected = np.minimum(np.arange(start, start+total), min(end, len(ref))-1)
                            np.testing.assert_array_equal((batch.numpy()*255).round(), ref[expected])
                    with self.assertRaisesRegex(ValueError, "超出范围"):
                        run(target, pid, 3)
                    with self.assertRaisesRegex(ValueError, "不一致"):
                        run("short.mp4", pid)
                    from h3lv_test.clip_project import create_clip_project
                    child = create_clip_project(root/"projects", pid, {
                        "revision": plan["revision"], "start_seconds": 2, "end_seconds": 4})
                    self.assertFalse(child["approved"])
                    self.assertEqual(child["project_kind"], "paired_video_segmenter")
                    self.assertEqual(child["target_video_input"], target)
                    for key in ("source_video", "target_video"):
                        path = root/"projects"/child["id"]/child[key]
                        self.assertEqual(int(controller.probe_video(path)["nb_read_frames"]), 48)
