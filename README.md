# ComfyUI-H3-TY-LongVideo

ComfyUI custom nodes and workflows for TY Shot Planner, native Qwen prompt planning, and long-video production with MiniMax H3.

## Install

1. Stop ComfyUI and extract this folder to `ComfyUI/custom_nodes/ComfyUI-H3-TY-LongVideo`.
2. In that directory, use the Python executable that starts ComfyUI:

   ```powershell
   & '<ComfyUI Python path>' -m pip install -r requirements.txt
   ```

3. Start ComfyUI again and refresh the browser. H3, SelfLift, other workflow nodes, and model weights are provided by their respective projects and are not included here.

See [installation and migration](docs/安装与迁移.md) for setup and rollback details. Optional Skill installation is documented in [安装技能](docs/安装技能.md); the separate archive contains that guide and an inclusion audit, not Skill text.

## Current example workflows

- [01 · Video analysis](examples/01_视频内容分析_轻量无Skill%20V1.json)
- [02 · Text to H3 prompt](examples/02_文字转H3提示词%20V1.json)
- [03 · Single-image H3 prompt](examples/03_单图生成H3提示词V1.json)
- [04 · Character and scene references](examples/04_角色与场景双图提示词V1.json)
- [05 · Video reverse prompting](examples/05_视频反推H3提示词V1.json)
- [06 · Motion Context continuation](examples/06_TY_人物置换_原版MotionContext续接V3.json)
- [07 · Native long-video production](examples/07_长视频全原生_数字人口播_3步V1.json)
- [08 · Video viewpoint conversion](examples/08_TY_视频转角度%20V1.json)

Workflows retain their node connections and settings. Select models and local media on the target machine before running them.

## Optional Skills

The plugin package contains the Skill loader, but no Skill text. To install a Skill, copy its folder—containing `SKILL.md` and any referenced files—to:

```text
ComfyUI/user/default/TYH3LongVideo/skills/<skill-id>/
```

Restart ComfyUI after adding or changing a Skill. The node discovers installed Skills at startup. The separate Skill-documentation ZIP contains install instructions and an inclusion audit, not Skill text; verify each Skill's terms separately before installing or redistributing it.

## Data and models

Generated projects and videos are stored under `ComfyUI/output/TYH3LongVideo`. User rules and optional Skills live under `ComfyUI/user/default/TYH3LongVideo`. This package does not include models, runtime binaries, local runtime settings, input media, or generated output.

## Development checks

From the ComfyUI root, run the Python regressions with the same Python used to start ComfyUI:

```powershell
& '<ComfyUI Python path>' -B -m unittest discover -s custom_nodes\ComfyUI-H3-TY-LongVideo\tests -p "test_*.py"
```

From this plugin directory, regenerate local source, install, and Skill-documentation candidates with:

```powershell
python -B tools\package_release.py
```

The packaging script does not publish or push anything.

## License

This repository does not declare a project-wide license. Confirm the rights and terms for upstream-derived code before reusing or redistributing the full plugin. See [third-party notices](THIRD_PARTY_NOTICES.md) for files with separate terms.
