// /admin_ui/assets/backups.mjs — Backup and restore: the button bar appears above the list once backups are ticked, and acts on the ticked ones.

export function summary(count, latest) {
  if (!count) return "";
  const which = `${count.toLocaleString("en-US")} backup${count === 1 ? "" : "s"} selected.`;
  if (count === 1) return latest ? `${which} The latest copy can be opened or restored but not deleted.` : `${which} Open, restore or delete it.`;
  return `${which} Open and Restore use one backup at a time; Delete removes the ticked ones${latest ? " except the latest copy, which is always kept" : ""}.`;
}

export function watch(doc = globalThis.document) {
  const bar = doc?.getElementById?.("backupBar");
  if (!bar) return null;
  const boxes = [...doc.querySelectorAll('input[type=checkbox][name=pick]')];
  const open = doc.getElementById("backupOpen"), restore = doc.getElementById("backupRestore"), name = doc.getElementById("backupRestoreName");
  const remove = doc.getElementById("backupDeleteButton"), count = doc.getElementById("backupCount");
  const update = () => {
    const ticked = boxes.filter((box) => box.checked);
    const latest = ticked.some((box) => box.dataset.latest === "yes");
    bar.hidden = ticked.length === 0;
    const one = ticked.length === 1 ? ticked[0].value : "";
    open.setAttribute("aria-disabled", String(!one));
    open.href = one ? `/admin/backups/view?backup=${encodeURIComponent(one)}` : "#";
    name.value = one;
    restore.querySelector("summary").setAttribute("aria-disabled", String(!one));
    if (!one) restore.open = false;
    remove.disabled = !ticked.some((box) => box.dataset.latest !== "yes");
    count.textContent = summary(ticked.length, latest);
    return ticked.length;
  };
  open.addEventListener("click", (event) => { if (open.getAttribute("aria-disabled") === "true") event.preventDefault(); });
  restore.querySelector("summary").addEventListener("click", (event) => { if (!name.value) event.preventDefault(); });
  for (const box of boxes) box.addEventListener("change", update);
  update();
  return update;
}

watch();
