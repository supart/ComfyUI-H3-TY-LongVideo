import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {test} from "node:test";
import vm from "node:vm";

const reviewSource = await readFile(new URL("../web/director_review.js", import.meta.url), "utf8");
const review = await import(`data:text/javascript,${encodeURIComponent(reviewSource)}`);
const source = (await readFile(new URL("../web/ty-h3lv.js", import.meta.url), "utf8"))
  .replace(/^import .*;$/gm, "")
  .replaceAll("import.meta.url", JSON.stringify("http://local/ty-h3lv.js"));

function harness({decision = true, approvalError = false, runError = false, rules = false, shot = false, clipError = false, graphSnapshot = null} = {}) {
  const created = [], posts = [], confirmations = [], timers = [], clips = [];
  let child;
  const messages = [];
  class Element extends EventTarget {
    currentTime = 0;
    load() {}
    removeAttribute(name) { delete this[name]; }
    children = []; dataset = {}; value = ""; isConnected = true;
    classList = {add() {}, remove() {}, toggle() {}};
    constructor(tag) { super(); this.tagName = tag; created.push(this); }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    setAttribute(name, value) { this[name] = value; }
    querySelector() { return null; }
    remove() { this.isConnected = false; }
    focus() {}
  }
  const id = "c".repeat(32);
  const row = {index: 0, segment_index: 0, start: 0, end: 5, duration: 5,
    start_sample: 0, end_sample: 500, generation_frames: 124, edit_frames: 120,
    text: "原始台词", prompt: "原始简报", refs: []};
  const designed = {...row, intent: "介绍", brief: "克制讲述", entry_state: "自然站姿",
    exit_state: "放松双手", next_transition: "保持姿态", beats: [{
      start_seconds: 0, end_seconds: 5, speech_cue_indices: [0],
      shot_description: "自然讲述", pose: "保持居中", camera: "locked-off",
    }]};
  const plan = {id, created: 0, revision: 1, approved: true, sample_rate: 100,
    planning_method: rules ? "rules" : "qwen", mode: "speaking", run_status: "draft",
    project_kind: shot ? "shot_planner" : "long_video",
    reference_default_count: null, max_seconds: 15, segments: [row]};
  const director = {planning_method: plan.planning_method, constraints: "固定机位",
    qwen_available: true, stale: false, approval: null,
    job: {status: "completed", elapsed_seconds: 83},
    draft: {id: "draft", result: {global_contract: "连续讲述", segments: [designed]},
      input_snapshot: {source: {segments: [{...row, content_duration_seconds: 5}]}}}};
  const owner = {id: "1", comfyClass: shot ? "TY_ShotPlanner" : "TY_H3LVUnified",
    properties: {ty_h3lv_project: id}, widgets: []};
  const approval = {revision: 1, draft_id: "draft", global_contract: "连续讲述",
    segments: [designed]};
  const sandbox = {
    ...review, console, URL, URLSearchParams, Blob, Event, setTimeout, clearTimeout, queueMicrotask,
    setInterval: fn => { timers.push(fn); return timers.length; }, clearInterval() {},
    document: {body: new Element("body"), getElementById: () => null,
      querySelector: () => ({}), createElement: tag => new Element(tag)},
    window: {}, navigator: {}, createTimeline(canvas, state, select, move, commit, detail, actions, cuts) {
      sandbox.timeline = {state, actions, cuts, select, move};
    }, pcmWavePeaks: () => [],
    app: {graph: {_nodes: []}, registerExtension() {}, graphToPrompt: async () => graphSnapshot || ({
      output: {"1": {class_type: shot ? "TY_ShotPlanner" : "TY_H3LVUnified"},
        "2": {class_type: "MiniMaxH3ReferenceToVideo", inputs: {"ref_images.ref_image_0": ["1", 5]}},
        "3": {class_type: "VHS_VideoCombine", inputs: {images: ["2", 0]}}},
      workflow: {nodes: []},
    })},
    testConfirm: async options => {
      confirmations.push(options);
      return typeof decision === "function" ? decision(options) : decision;
    },
    testClipDialog: async (owner, source, options) => { clips.push({owner, source, options}); },
    api: {clientId: "test", apiURL: value => value, addEventListener() {}, removeEventListener() {},
      fetchApi: async (path, options = {}) => {
        const body = options.body ? JSON.parse(options.body) : null;
        let result;
        if (body) {
          posts.push({path, body});
          if (path.endsWith("/clip")) {
            if (clipError) throw new Error("截取失败");
            child = {...structuredClone(plan), id: "d".repeat(32), approved: false,
              duration: 2, revision: 1, clip_origin: {start_seconds: 1, end_seconds: 3}};
            result = child;
          } else if (path.endsWith("/edit")) {
            const running = ["running", "pausing", "stopping", "merging"].includes(plan.run_status);
            plan.revision++;
            plan.approved = running;
            plan.run_status = running ? plan.run_status : "draft";
            if (shot) {
              let start = 0;
              plan.segments = body.segments.map((row, index) => {
                const result = {...row, index, start, end: row.end, duration: row.end-start};
                start = row.end;
                return result;
              });
            }
            result = plan;
          } else if (path.endsWith("/director/approve")) {
            if (approvalError) throw new Error("审批失败");
            plan.revision++;
            plan.director_approval = {id: "approved", draft_id: "draft"};
            plan.approved_director = {global_contract: body.global_contract, segments: body.segments};
            director.approval = plan.director_approval;
            result = plan;
          } else if (path.endsWith("/director/configure")) {
            plan.revision++;
            plan.planning_method = body.planning_method;
            plan.director_constraints = body.constraints;
            plan.full_regeneration_pending = true;
            result = plan;
           } else if (path.endsWith("/approve")) {
             plan.approved = true;
             result = plan;
          } else if (path.endsWith("/run")) {
            if (runError) throw new Error("启动失败");
            result = {started: true};
            plan.run_status = "running";
          } else if (path.endsWith("/regenerate")) {
            if (runError) throw new Error("启动失败");
            result = {started: true};
          } else if (path.endsWith("/retry")) {
            result = plan;
          } else throw new Error(`Unexpected POST ${path}`);
        } else if (path === "/ty-h3lv/projects") result = [{...plan, duration: 5, count: 1}];
        else if (path.endsWith("/director")) result = director;
        else if (path.endsWith("/analysis")) result = {};
        else if (path.endsWith(id)) result = plan;
        else if (child && path.endsWith(child.id)) result = child;
        else throw new Error(`Unexpected GET ${path}`);
        return {ok: true, json: async () => structuredClone(result)};
      }},
  };
  vm.runInNewContext(`${source}
    confirmDialog = options => testConfirm(options);
    messageDialog = async options => testMessage(options);
    toast = () => {};
    globalThis.start = startApprovedSequence;
    globalThis.openReviewTest = openReview;
    globalThis.statusTextTest = statusText;
    globalThis.buildGenerationPayloadTest = buildGenerationPayload;
    globalThis.showFinalOnVideoNodeTest = showFinalOnVideoNode;
    openSourceClipDialog = (...args) => testClipDialog(...args);
  `, sandbox);
  sandbox.testMessage = options => messages.push(options);
  return {sandbox, created, posts, confirmations, timers, clips, owner, plan, director, approval, messages};
}

test("paired review approves the cuts without starting any generation or director task", async () => {
  const h = harness({rules: true, shot: true, graphSnapshot: {workflow: {}, output: {
    "1": {class_type: "TY_DualVideoSegmenter"}, "9": {class_type: "TY_ShotPlanner"},
    "2": {class_type: "VHS_VideoCombine", inputs: {images: ["1", 0]}},
    "3": {class_type: "VHS_VideoCombine", inputs: {images: ["1", 1], filename_prefix: ["1", 8]}},
  }}});
  h.owner.comfyClass = "TY_DualVideoSegmenter";
  h.plan.project_kind = "paired_video_segmenter";
  h.plan.approved = false;
  await h.sandbox.openReviewTest(h.owner);
  assert.equal(typeof h.sandbox.timeline.cuts.split, "function");
  for (const label of ["保存并开始批量", "截取视频", "仅重新合成", "当前段完成后暂停", "■ 停止后续生成", "复制成片目录"]) {
    assert.ok(h.created.some(el => el.textContent === label && !el.hidden), label);
  }
  await h.created.find(el => el.textContent === "保存并确认").onclick();
  assert.deepEqual(h.posts.map(p => p.path.split("/").at(-1)), ["approve"]);
  assert.deepEqual(h.messages, []);
  assert.equal(h.timers.length, 1);
  await h.created.find(el => el.textContent === "保存并开始批量").onclick();
  assert.deepEqual(h.posts.map(p => p.path.split("/").at(-1)), ["approve", "run"]);
  assert.equal(h.posts[1].body.loader_id, "1");
  assert.equal(h.posts[1].body.video_id, "3");
  assert.ok(h.posts[1].body.replace_snapshot);
  assert.equal(h.created.find(el => el.className?.includes("ty-h3lv-shade")).isConnected, false);
});

test("shot cuts retain draft settings, use bounds for audio and hide internal prompt controls", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.duration = 5;
  await h.sandbox.openReviewTest(h.owner);
  const {state, cuts} = h.sandbox.timeline;
  state().rows[0].note.value = "未保存备注";
  state().rows[0].refs.push("new-ref.png");
  cuts.split(2);
  assert.equal(state().rows.length, 2);
  assert.equal(state().rows[1].note.value, "未保存备注");
  assert.equal(state().rows[1].refs[0], "new-ref.png");
  assert.match(state().rows[1].vocals.src, /index=0&start=2\.000000&end=5\.000000/);
  assert.equal(h.created.some(item => item.textContent === "编辑本段镜头简报（提示词）"), false);
  state().rows[1].refs.push("other.png");
  await cuts.remove(0);
  assert.equal(state().rows.length, 1);
  assert.equal(state().rows[0].refs.length, 1);
  assert.match(h.messages.at(-1).message, /左段参考图/);
  const save = h.created.find(item => item.textContent === "保存并确认");
  await save.onclick();
  assert.equal(h.posts[0].body.segments.length, 1);
  assert.equal(h.posts[0].body.segments[0].material_note, "未保存备注");
  assert.equal(h.posts.some(item => /\/run$/.test(item.path)), false);
  const ordinary = harness({rules: true});
  await ordinary.sandbox.openReviewTest(ordinary.owner);
  assert.equal(ordinary.sandbox.timeline.cuts, undefined);
});

test("shot cut limits reject endpoints, duplicate cuts and merges longer than fifteen seconds", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.duration = 18;
  h.plan.segments = [6, 12, 18].map((end, index) => ({...h.plan.segments[0], index,
    start: index*6, end, duration: 6, start_sample: index*600, end_sample: end*100}));
  await h.sandbox.openReviewTest(h.owner);
  const {state, cuts, actions} = h.sandbox.timeline;
  assert.throws(() => cuts.split(0), /内部/);
  assert.throws(() => cuts.split(6), /重复/);
  await cuts.remove(0);
  assert.equal(state().rows.length, 2);
  assert.equal(Number(state().rows[0].end.value), 12);
  await assert.rejects(cuts.remove(0), /15 秒/);
  assert.equal(state().rows.length, 2);
  state().plan.run_status = "running";
  assert.equal(cuts.disabled(), true);
  state().plan.run_status = "draft";
  assert.equal(cuts.disabled(), false);
  assert.equal(actions, null);
});

test("every new shot batch replaces the frozen graph to resolve the latest external fixed_prompt", async () => {
  const h = harness({rules: true, shot: true});
  await h.sandbox.openReviewTest(h.owner);
  assert.equal(h.created.find(item => item.textContent === "Qwen 全片分镜设计").hidden, true);
  assert.equal(await h.sandbox.start(h.owner, h.plan), true);
  assert.equal(h.posts.at(-1).body.replace_snapshot, true);
});

test("generation payload prefers the TY filename-prefix output on a multi-VHS branch", async () => {
  const graphSnapshot = {output: {
    "1": {class_type: "TY_ShotPlanner", inputs: {}},
    "2": {class_type: "MiniMaxH3ReferenceToVideo", inputs: {"ref_images.ref_image_0": ["1", 5]}},
    "3": {class_type: "VHS_VideoCombine", inputs: {images: ["2", 0], filename_prefix: ["1", 4]}},
    "4": {class_type: "VSRDecode", inputs: {images: ["2", 0]}},
    "5": {class_type: "VHS_VideoCombine", inputs: {images: ["4", 0], filename_prefix: "selflift"}},
    "10": {class_type: "TY_H3LVUnified", inputs: {}},
    "11": {class_type: "MiniMaxH3ReferenceToVideo", inputs: {"ref_images.ref_image_0": ["10", 5]}},
    "12": {class_type: "VHS_VideoCombine", inputs: {images: ["11", 0]}},
  }, workflow: {nodes: []}};
  const h = harness({shot: true, graphSnapshot});
  const payload = await h.sandbox.buildGenerationPayloadTest(h.owner, h.plan);
  assert.equal(payload.loader_id, "1");
  assert.equal(payload.video_id, "3");
});

test("generation payload rejects missing or ambiguous VHS outputs on the selected branch", async () => {
  const base = {
    "1": {class_type: "TY_ShotPlanner", inputs: {}},
    "2": {class_type: "MiniMaxH3ReferenceToVideo", inputs: {"ref_images.ref_image_0": ["1", 5]}},
    "3": {class_type: "VHS_VideoCombine", inputs: {images: ["2", 0]}},
  };
  const legacy = harness({shot: true, graphSnapshot: {output: base, workflow: {nodes: []}}});
  assert.equal((await legacy.sandbox.buildGenerationPayloadTest(legacy.owner, legacy.plan)).video_id, "3");
  const missing = harness({shot: true, graphSnapshot: {output: {"1": base["1"]}, workflow: {nodes: []}}});
  await assert.rejects(missing.sandbox.buildGenerationPayloadTest(missing.owner, missing.plan), /没有连接到 VHS/);
  const ambiguous = harness({shot: true, graphSnapshot: {output: {
    ...base,
    "3": {class_type: "VHS_VideoCombine", inputs: {images: ["2", 0], filename_prefix: ["1", 4]}},
    "4": {class_type: "VHS_VideoCombine", inputs: {images: ["2", 0], filename_prefix: ["1", 4]}},
  }, workflow: {nodes: []}}});
  await assert.rejects(ambiguous.sandbox.buildGenerationPayloadTest(ambiguous.owner, ambiguous.plan), /连接到多个 VHS/);
});

test("final preview updates only the VHS node connected to the matching TY project", () => {
  const h = harness({shot: true});
  const updates = [];
  const firstVideo = {id: 3, comfyClass: "VHS_VideoCombine",
    inputs: [{name: "images", link: 2}, {name: "filename_prefix", link: 5}],
    updateParameters: preview => updates.push(["3", preview.filename])};
  const postProcess = {id: 13, comfyClass: "VSRDecode"};
  const enhancedVideo = {id: 14, comfyClass: "VHS_VideoCombine",
    inputs: [{name: "images", link: 4}, {name: "filename_prefix", link: null}],
    updateParameters: preview => updates.push(["14", preview.filename])};
  const otherVideo = {id: 12, comfyClass: "VHS_VideoCombine", inputs: [],
    updateParameters: preview => updates.push(["12", preview.filename])};
  h.owner.properties.ty_h3lv_project = h.plan.id;
  const firstH3 = {id: 2, comfyClass: "MiniMaxH3ReferenceToVideo"};
  const otherOwner = {id: 10, comfyClass: "TY_H3LVUnified", properties: {ty_h3lv_project: "other"}};
  const otherH3 = {id: 11, comfyClass: "MiniMaxH3ReferenceToVideo"};
  h.sandbox.app.graph._nodes = [h.owner, firstH3, firstVideo, postProcess, enhancedVideo,
    otherOwner, otherH3, otherVideo];
  h.sandbox.app.graph.links = {
    "1": {origin_id: 1, target_id: 2}, "2": {origin_id: 2, target_id: 3},
    "3": {origin_id: 2, target_id: 13}, "4": {origin_id: 13, target_id: 14},
    "5": {origin_id: 1, origin_slot: 4, target_id: 3, target_slot: 1},
    "6": {origin_id: 10, target_id: 11}, "7": {origin_id: 11, target_id: 12},
  };
  assert.equal(h.sandbox.showFinalOnVideoNodeTest({filename: "final.mp4"}, h.plan.id), true);
  assert.deepEqual(updates, [["3", "final.mp4"]]);
});

test("final preview retains legacy single-VHS workflows without a linked filename prefix", () => {
  const h = harness({shot: true});
  const updates = [];
  const video = {id: 3, comfyClass: "VHS_VideoCombine",
    inputs: [{name: "filename_prefix", link: null}],
    updateParameters: preview => updates.push(preview.filename)};
  h.sandbox.app.graph._nodes = [h.owner, {id: 2, comfyClass: "MiniMaxH3ReferenceToVideo"}, video];
  h.sandbox.app.graph.links = {
    "1": {origin_id: 1, target_id: 2}, "2": {origin_id: 2, target_id: 3},
  };
  assert.equal(h.sandbox.showFinalOnVideoNodeTest({filename: "legacy.mp4"}, h.plan.id), true);
  assert.deepEqual(updates, ["legacy.mp4"]);
});

test("review opens shared clip dialog without saving until confirmation", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.duration = 5;
  await h.sandbox.openReviewTest(h.owner);
  assert.equal(h.sandbox.timeline.actions, null);
  assert.equal(typeof h.sandbox.timeline.cuts.split, "function");
  const button = h.created.find(item => item.textContent === "截取视频");
  await button.onclick();
  assert.equal(h.clips.length, 1);
  assert.equal(h.clips[0].options.project.id, h.plan.id);
  assert.equal(h.posts.length, 0);
  assert.equal(h.owner.properties.ty_h3lv_project, h.plan.id);
  const ordinary = harness({rules: true});
  await ordinary.sandbox.openReviewTest(ordinary.owner);
  assert.equal(ordinary.created.some(item => item.textContent === "截取视频"), false);
});

test("internal clip saves draft cuts then selects only the new clip project", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.duration = 5;
  await h.sandbox.openReviewTest(h.owner);
  h.sandbox.timeline.cuts.split(2);
  await h.created.find(item => item.textContent === "截取视频").onclick();
  assert.equal(h.posts.length, 0);
  await h.clips[0].options.onConfirm({start: 1, end: 3}, () => true);
  assert.deepEqual(h.posts.map(item => item.path.split("/").at(-1)), ["edit", "approve", "clip"]);
  assert.equal(h.posts.at(-1).body.revision, h.plan.revision);
  assert.equal(h.posts.at(-1).body.start_seconds, 1);
  assert.equal(h.posts.at(-1).body.end_seconds, 3);
  assert.equal(h.owner.properties.ty_h3lv_project, "d".repeat(32));
  assert.equal(h.sandbox.timeline.state().plan.id, "d".repeat(32));
  assert.equal(h.sandbox.timeline.state().plan.approved, false);
  assert.equal(h.posts.some(item => /\/(run|regenerate)$/.test(item.path)), false);
});

test("internal clip failure or a closed dialog never changes the selected project", async () => {
  const h = harness({rules: true, shot: true, clipError: true});
  await h.sandbox.openReviewTest(h.owner);
  await h.created.find(item => item.textContent === "截取视频").onclick();
  const confirm = h.clips[0].options.onConfirm;
  await confirm({start: 1, end: 3}, () => false);
  assert.equal(h.posts.length, 0);
  await assert.rejects(confirm({start: 1, end: 3}, () => true), /截取失败/);
  assert.equal(h.owner.properties.ty_h3lv_project, h.plan.id);
  assert.equal(h.sandbox.timeline.state().plan.id, h.plan.id);
  h.created.find(item => item.id === "ty-h3lv-panel").remove();
  await confirm({start: 1, end: 3}, () => true);
  assert.equal(h.posts.length, 1);
});

test("internal clip is disabled while the project is generating", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.run_status = "running";
  await h.sandbox.openReviewTest(h.owner);
  const button = h.created.find(item => item.textContent === "截取视频");
  assert.equal(button.disabled, true);
  assert.equal(button.dataset.tyH3lvDisabled, "true");
  await button.onclick();
  assert.equal(h.clips.length, 0);
  assert.equal(h.posts.length, 0);
});

test("shot planner hides director controls and exposes combined save/start action", async () => {
  const h = harness({rules: true, shot: true});
  await h.sandbox.openReviewTest(h.owner);
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  const director = h.created.find(item => item.className === "ty-h3lv-director");
  assert.equal(run.textContent, "保存并开始批量");
  assert.equal(director.hidden, true);
});

test("all segment cards are expanded by default", async () => {
  const h = harness({rules: true, shot: true});
  h.plan.duration = 15;
  h.plan.segments = [5, 10, 15].map((end, index) => ({...h.plan.segments[0], index,
    start: index * 5, end, duration: 5, start_sample: index * 500, end_sample: end * 100}));
  await h.sandbox.openReviewTest(h.owner);
  const cards = h.created.filter(item => item.tagName === "details");
  assert.equal(cards.length, 3);
  assert.ok(cards.every(card => card.open === true));
});

test("fresh unapproved draft enables combined approval/start and submits current edited cards", async () => {
  const h = harness();
  await h.sandbox.openReviewTest(h.owner);
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  assert.equal(run.disabled, false);
  assert.equal(run.textContent, "▶ 批量生成");
  assert.match(h.sandbox.statusTextTest(h.plan, h.director), /分镜草稿已就绪/);
  assert.equal(h.created.filter(item => item.textContent === "确认分镜方案（第二次确认）").length, 0);
  const brief = h.created.find(item => item.tagName === "textarea" && item.value === "克制讲述");
  brief.value = "审核后的小幅手势";
  brief.oninput();
  assert.equal(run.disabled, false, "director edits can be explicitly approved from the top action");
  let prevented = false, stopped = false;
  await run.onclick({preventDefault: () => {prevented = true}, stopPropagation: () => {stopped = true}});
  assert.equal(prevented, true);
  assert.equal(stopped, true);
  assert.equal(h.posts.length, 2);
  assert.match(h.posts[0].path, /director\/approve$/);
  assert.equal(h.posts[0].body.segments[0].brief, "审核后的小幅手势");
  assert.match(h.posts[1].path, /\/run$/);
  assert.equal(h.posts[1].body.revision, 2);
  assert.equal(h.posts[1].body.director_approval_id, "approved");
  assert.equal(h.confirmations.length, 1);
  assert.equal(h.created.find(item => item.className?.includes("ty-h3lv-shade"))?.isConnected, false,
    "successful batch submission closes the review window");
});

test("cancelled batch submission keeps the review window open", async () => {
  const h = harness({decision: false});
  await h.sandbox.openReviewTest(h.owner);
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  await run.onclick();
  assert.equal(h.posts.length, 0);
  assert.equal(h.created.find(item => item.className?.includes("ty-h3lv-shade"))?.isConnected, true);
});

test("save and confirm persists edited director cards before generation", async () => {
  const h = harness();
  await h.sandbox.openReviewTest(h.owner);
  const brief = h.created.find(item => item.tagName === "textarea" && item.value === "克制讲述");
  brief.value = "保存后的镜头简报";
  brief.oninput();
  const save = h.created.find(item => item.textContent === "保存并确认");
  await save.onclick();
  assert.deepEqual(h.posts.map(item => item.path), [
    `/ty-h3lv/project/${h.plan.id}/approve`,
    `/ty-h3lv/project/${h.plan.id}/director/approve`,
  ]);
  assert.equal(h.posts[1].body.segments[0].brief, "保存后的镜头简报");
  assert.equal(h.created.find(item => item.className?.includes("ty-h3lv-shade"))?.isConnected, true,
    "saving does not close the review window");
});

test("save and confirm persists edits while video generation is running", async () => {
  const h = harness();
  h.plan.run_status = "running";
  await h.sandbox.openReviewTest(h.owner);
  const timeline = h.created.find(item => item.tagName === "textarea" &&
    item.value?.includes("[Shot 1]"));
  timeline.value = timeline.value.split("\n").filter(line => !line.startsWith("台词：")).join("\n");
  timeline.oninput();
  const save = h.created.find(item => item.textContent === "保存并确认");
  await save.onclick();
  assert.deepEqual(h.posts.map(item => item.path), [
    `/ty-h3lv/project/${h.plan.id}/approve`,
    `/ty-h3lv/project/${h.plan.id}/director/approve`,
  ]);
  assert.equal(h.posts[1].body.segments[0].timeline.includes("台词："), false);
  assert.equal(h.plan.run_status, "running");
});

test("fresh unapproved draft auto-approves before one-segment generation", async () => {
  const h = harness();
  await h.sandbox.openReviewTest(h.owner);
  const single = h.created.find(item => item.className?.includes("segment-run"));
  await single.onclick();
  assert.equal(h.posts.length, 2);
  assert.match(h.posts[0].path, /director\/approve$/);
  assert.match(h.posts[1].path, /\/regenerate$/);
  assert.equal(h.posts[1].body.index, 0);
  assert.equal(h.posts[1].body.revision, 2);
  assert.equal(h.posts[1].body.director_approval_id, "approved");
  assert.equal(h.confirmations.length, 1);
  assert.match(h.confirmations[0].title, /仅生成第 1 段/);
});

test("already-approved generation skips duplicate approval but still confirms once", async () => {
  const h = harness();
  h.director.approval = {id: "approved", draft_id: "draft"};
  h.plan.director_approval = h.director.approval;
  assert.equal(await h.sandbox.start(h.owner, h.plan), true);
  assert.equal(h.posts.length, 1);
  assert.match(h.posts[0].path, /\/run$/);
  assert.equal(h.posts[0].body.director_approval_id, "approved");
  assert.equal(h.confirmations.length, 1);
});

test("idle legacy replacements force a fresh batch without reopening missing Qwen draft", async () => {
  const h = harness();
  h.plan.segments[0].job = {status: "completed", video: "old.mp4"};
  h.plan.segments[0].needs_regeneration = true;
  h.plan.segments[0].regeneration_nonce = "new-round";
  h.director.draft = null;
  h.director.approval = null;
  h.director.job = null;
  assert.equal(await h.sandbox.start(h.owner, h.plan), true);
  assert.deepEqual(h.posts.map(item => item.path), [`/ty-h3lv/project/${h.plan.id}/run`]);
  assert.equal(h.posts[0].body.force_regeneration, true);
  assert.equal(h.confirmations.length, 1);
  assert.match(h.confirmations[0].title, /新一轮重生成/);
});

test("batch generation auto-saves an edited segment prompt before rerun", async () => {
  const h = harness();
  await h.sandbox.openReviewTest(h.owner);
  const prompt = h.created.find(item => item.tagName === "textarea" && item.value === "原始简报");
  prompt.value = "手动修改后的镜头简报";
  prompt.oninput();
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  await run.onclick();
  assert.deepEqual(h.posts.map(item => item.path), [
    `/ty-h3lv/project/${h.plan.id}/edit`,
    `/ty-h3lv/project/${h.plan.id}/approve`,
    `/ty-h3lv/project/${h.plan.id}/director/approve`,
    `/ty-h3lv/project/${h.plan.id}/run`,
  ]);
  assert.equal(h.posts[0].body.segments[0].prompt, "手动修改后的镜头简报");
  assert.equal(h.posts[3].body.revision, 3);
});

test("cancel does not approve, retry or start", async () => {
  const h = harness({decision: false});
  h.plan.segments[0].job = {status: "failed", error: "stopped"};
  assert.equal(await h.sandbox.start(h.owner, h.plan, {approval: h.approval}), false);
  assert.equal(h.posts.length, 0);
});

test("approval failure never starts; start failure retains approved state", async () => {
  for (const kind of ["approvalError", "runError"]) {
    const h = harness({[kind]: true});
    await assert.rejects(h.sandbox.start(h.owner, h.plan, {approval: h.approval}), /失败/);
    assert.equal(h.posts.length, kind === "approvalError" ? 1 : 2);
    assert.equal(Boolean(h.plan.director_approval), kind === "runError");
  }
});

test("double click while confirmation is pending submits exactly once", async () => {
  let resolve, opened;
  const ready = new Promise(done => { opened = done; });
  const h = harness({decision: () => { opened(); return new Promise(done => { resolve = done; }); }});
  const first = h.sandbox.start(h.owner, h.plan, {approval: h.approval});
  await ready;
  await h.sandbox.start(h.owner, h.plan, {approval: h.approval});
  assert.equal(h.posts.length, 0);
  resolve(true);
  await first;
  assert.equal(h.posts.length, 2);
  assert.equal(h.confirmations.length, 1);
});

test("edits during confirmation prevent all mutations", async () => {
  const h = harness();
  await assert.rejects(h.sandbox.start(h.owner, h.plan, {
    approval: h.approval, isCurrent: () => false,
  }), /编辑已变化/);
  assert.equal(h.posts.length, 0);
});

test("stale and pending director work remain blocked, but settings save on batch start", async () => {
  const h = harness();
  await h.sandbox.openReviewTest(h.owner);
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  h.director.stale = true;
  await h.timers[0]();
  assert.equal(run.disabled, true);
  assert.match(run.title, /过期/);
  h.director.stale = false;
  h.director.job.status = "running";
  await h.timers[0]();
  assert.equal(run.disabled, true);
  assert.match(run.title, /等待分镜/);
  h.director.job.status = "completed";
  await h.timers[0]();
  const constraints = h.created.find(item => item.tagName === "textarea" && item.value === "固定机位");
  constraints.value = "新要求";
  constraints.oninput();
  assert.equal(run.disabled, false);
  assert.match(run.title, /自动保存规划设置/);
  assert.equal(h.posts.length, 0);
});

test("planning settings auto-save and force full rerun", async () => {
  const h = harness({rules: true});
  await h.sandbox.openReviewTest(h.owner);
  const constraints = h.created.find(item => item.tagName === "textarea" && item.value === "固定机位");
  constraints.value = "新全片约束";
  constraints.oninput();
  const run = h.created.find(item => item.className?.includes("ty-h3lv-button run"));
  await run.onclick();
  assert.deepEqual(h.posts.map(item => item.path), [
    `/ty-h3lv/project/${h.plan.id}/approve`,
    `/ty-h3lv/project/${h.plan.id}/director/configure`,
    `/ty-h3lv/project/${h.plan.id}/run`,
  ]);
  assert.match(h.confirmations[0].message, /全部 1 段/);
  assert.match(h.confirmations[0].message, /新的随机种子/);
  assert.doesNotMatch(h.confirmations[0].message, /已完成片段不会自动重跑/);
});

test("rules mode starts without director approval; failed segment retains explicit retry", async () => {
  const h = harness({rules: true});
  h.plan.segments[0].job = {status: "failed", error: "stopped"};
  await h.sandbox.start(h.owner, h.plan);
  assert.equal(h.posts.length, 2);
  assert.match(h.posts[0].path, /\/retry$/);
  assert.match(h.posts[1].path, /\/run$/);
  assert.equal(h.posts[1].body.replace_snapshot, true);
  assert.match(h.confirmations[0].confirmText, /重跑第 1 段并继续/);
});
