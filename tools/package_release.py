"""Build local source, install, and Skill-documentation ZIP candidates."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "ComfyUI-H3-TY-LongVideo"
SKILL_DOCS = "TYH3LongVideo-Skill-Install-Guide"
SKILL_IDS_TO_AUTO = ("h3-prompt-writing", "数字人视频提示词")
ROOT_TEXT_FILES = (
    "README.md", "THIRD_PARTY_NOTICES.md", "CHANGELOG.md",
    "requirements.txt", "ref2va_performance_rule.txt", "验证摘要.md",
)
NATIVE_SKILL_FILES = (
    "__init__.py", "media.py", "node.py", "skills.py", "README.md", "LICENSE",
)


def _files(include_tests: bool, include_tools: bool) -> list[Path]:
    files = [ROOT / name for name in ROOT_TEXT_FILES]
    files.extend(sorted(ROOT.glob("*.py")))
    for dirname, suffixes in (
        ("defaults", None), ("docs", {".md"}), ("examples", {".json"}),
        ("web", {".js", ".css"}),
    ):
        directory = ROOT / dirname
        files.extend(
            path for path in sorted(directory.rglob("*"))
            if path.is_file() and (suffixes is None or path.suffix.lower() in suffixes)
        )
    files.extend(ROOT / "native_skill" / name for name in NATIVE_SKILL_FILES)
    files.append(ROOT / "third_party" / "llama.cpp-LICENSE")
    if include_tools:
        names = ["migrate_native_workflow.py", "migrate_ty_namespace.py", "package_release.py"]
        files.extend(ROOT / "tools" / name for name in names)
    else:
        files.append(ROOT / "tools" / "migrate_native_workflow.py")
    if include_tests:
        files.extend(
            path for path in sorted((ROOT / "tests").iterdir())
            if path.is_file() and path.name.startswith("test_") and path.suffix in {".py", ".mjs"}
        )

    result: list[Path] = []
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(f"Required release file is missing: {path.relative_to(ROOT)}")
        if path.resolve().is_relative_to(ROOT.resolve()):
            result.append(path)
        else:
            raise ValueError(f"Release file escapes plugin root: {path}")
    return sorted(set(result), key=lambda path: path.relative_to(ROOT).as_posix().casefold())


def _portable_workflow(path: Path, content: bytes) -> bytes:
    if path.suffix.lower() != ".json" or path.parent.name != "examples":
        return content
    text = content.decode("utf-8-sig")
    workflow = json.loads(text)
    for node in workflow.get("nodes", []):
        if node.get("type") == "TY_H3LVNativeSkillPrompt":
            values = node.get("widgets_values")
            if isinstance(values, list) and len(values) > 1 and values[1] not in {"none", "auto"}:
                values[1] = "auto"
    for skill_id in SKILL_IDS_TO_AUTO:
        text = json.dumps(workflow, ensure_ascii=False, indent=2).replace(skill_id, "auto")
        workflow = json.loads(text)
    return (json.dumps(workflow, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _write_zip(destination: Path, files: list[Path], prefix: str, portable_workflows: bool) -> list[str]:
    manifest: list[str] = []
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            relative = path.relative_to(ROOT).as_posix()
            payload = path.read_bytes()
            if portable_workflows:
                payload = _portable_workflow(path, payload)
            arcname = f"{prefix}/{relative}"
            info = zipfile.ZipInfo(arcname, date_time=(2026, 12, 7, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            manifest.append(f"{hashlib.sha256(payload).hexdigest()}  {len(payload):>10}  {arcname}")
    return manifest


def _skill_doc_zip(destination: Path) -> list[str]:
    entries = {
        f"{SKILL_DOCS}/README.md": (
            "# TY H3 LongVideo Skill 安装说明包\n\n"
            "本 ZIP 只包含安装说明与未收录清单；不含任何 Skill 正文、SKILL.md、引用资料或脚本。\n"
        ).encode("utf-8"),
        f"{SKILL_DOCS}/安装技能.md": (ROOT / "docs" / "安装技能.md").read_bytes(),
        f"{SKILL_DOCS}/技能未收录清单.md": (ROOT / "docs" / "技能未收录清单.md").read_bytes(),
    }
    manifest = []
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for arcname, payload in entries.items():
            info = zipfile.ZipInfo(arcname, date_time=(2026, 12, 7, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
            manifest.append(f"{hashlib.sha256(payload).hexdigest()}  {len(payload):>10}  {arcname}")
    return manifest


def _check_zip(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as archive:
        broken = archive.testzip()
        if broken:
            raise ValueError(f"Corrupt ZIP entry in {path.name}: {broken}")
        names = archive.namelist()
        if any(PurePosixPath(name).name.casefold() == "skill.md" for name in names):
            raise ValueError(f"Skill body found in release archive: {path.name}")
        workflows = [name for name in names if name.endswith(".json") and "/examples/" in name]
        if workflows:
            if len(workflows) != 8:
                raise ValueError(f"Expected 8 packaged workflows, found {len(workflows)} in {path.name}")
            for name in workflows:
                workflow = json.loads(archive.read(name).decode("utf-8"))
                for node in workflow.get("nodes", []):
                    if node.get("type") == "TY_H3LVNativeSkillPrompt":
                        values = node.get("widgets_values")
                        if isinstance(values, list) and len(values) > 1 and values[1] not in {"none", "auto"}:
                            raise ValueError(f"Non-portable Skill choice in {name}: {values[1]}")
    return names


def build(output: Path | None = None) -> Path:
    day = date.today().strftime("%Y%m%d")
    output = (output or ROOT / "release-candidate").resolve()
    output.mkdir(parents=True, exist_ok=True)
    source_zip = output / f"{PACKAGE}-source-{day}.zip"
    install_zip = output / f"{PACKAGE}-install-{day}.zip"
    skill_zip = output / f"{SKILL_DOCS}-{day}.zip"

    source_manifest = _write_zip(source_zip, _files(True, True), PACKAGE, True)
    install_manifest = _write_zip(install_zip, _files(False, False), PACKAGE, True)
    skill_manifest = _skill_doc_zip(skill_zip)
    for path in (source_zip, install_zip, skill_zip):
        _check_zip(path)

    for name, rows in (
        (f"MANIFEST-source-{day}.txt", source_manifest),
        (f"MANIFEST-install-{day}.txt", install_manifest),
        (f"MANIFEST-skill-guide-{day}.txt", skill_manifest),
    ):
        (output / name).write_text("\n".join(rows) + "\n", encoding="utf-8")

    hashes = []
    for path in (source_zip, install_zip, skill_zip):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        hashes.append(f"{digest}  {path.name}")
    (output / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="utf-8")
    (output / "验证记录.md").write_text(
        f"# 本地候选包校验 · {day[:4]}-{day[4:6]}-{day[6:]}\n\n"
        "- 三个 ZIP 均已生成并通过 CRC 完整性检查。\n"
        "- 源码包与安装包各含 8 份可解析的当前示例工作流副本；固定 Skill ID 已改为 `auto`，工作区原件未变。\n"
        "- 所有 ZIP 均未包含 `SKILL.md`。技能 ZIP 只含安装指南和未收录清单。\n"
        "- 各文件清单见 `MANIFEST-*.txt`；归档 SHA-256 见 `SHA256SUMS.txt`。\n"
        "- 工作树及已解压源码包的回归结果与实机验收边界见插件根目录 `验证摘要.md`。\n"
        "- 该检查不代表 ComfyUI 加载、模型推理或 GPU 出片已实机验收。\n",
        encoding="utf-8",
    )
    return output


if __name__ == "__main__":
    result = build()
    print(result)
