# Native Skill adapter

`TY_H3LVNativeSkillPrompt` uses ComfyUI's `TextGenerateV2` and connected CLIP. The package includes the adapter and loader, not Skill text.

To install an optional Skill, copy its folder to `ComfyUI/user/default/TYH3LongVideo/skills/<skill-id>/`. It must contain `SKILL.md`; referenced text files should stay inside that folder. Restart ComfyUI after adding or changing Skills so the node refreshes its choices.

The node fingerprints Skill and reference files so content edits invalidate ComfyUI's execution cache. When the Skill registry is empty, `auto` skips the selection pass and runs without a Skill.

The original eight string outputs remain in the same order. The final prompt is also returned as `ui.text`. The video FPS inputs default to 24; connect each source FPS to its corresponding input. Non-24-FPS inputs are conformed to 24 FPS for native video understanding; audio is not processed.
