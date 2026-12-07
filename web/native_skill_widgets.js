// ComfyUI restores widget values by position. The required unload toggle was
// inserted before the optional thinking toggle in older saved workflows.
export function restoreNativeSkillWidgets(info) {
  const values = info.widgets_values;
  if (!Array.isArray(values)) return info;
  const names = (info.inputs || []).filter(i => i.widget).map(i => i.widget.name);
  const thinking = names.indexOf("thinking");
  if (thinking < 0 || names[thinking + 1] !== "mtp" || values.length !== names.length) return info;
  const next = values.slice();
  if (!names.includes("unload_after_inference") && typeof values[thinking] === "boolean") {
    next.splice(thinking, 0, true);
  } else if (names[thinking - 1] === "unload_after_inference" && typeof values[thinking] === "string") {
    // A previously re-saved node may already contain an MTP string in this slot.
    // No original boolean survives here; use the node's default instead.
    next[thinking] = false;
  } else return info;
  return {...info, widgets_values: next};
}
