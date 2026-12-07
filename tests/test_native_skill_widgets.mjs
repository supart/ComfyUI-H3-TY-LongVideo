import assert from "node:assert/strict";
import {restoreNativeSkillWidgets as restore} from "../web/native_skill_widgets.js";

const make = (names, values) => ({inputs: names.map(name => ({widget: {name}})), widgets_values: values});
const old = ["thinking", "mtp", "system_prompt", "video_fps_0"];
const current = ["unload_after_inference", ...old];
for (const thinking of [false, true]) {
  const values = [thinking, "tree2s1", "keep", 30];
  assert.deepEqual(restore(make(old, values)).widgets_values, [true, ...values]);
  const valid = make(current, [false, ...values]);
  assert.equal(restore(valid), valid);
}
assert.deepEqual(restore(make(current, [true, "auto", "auto", "", 24])).widgets_values,
                 [true, false, "auto", "", 24]);
