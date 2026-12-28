import { matchesFilter, clock, explanation } from "./scanner.js";
import { rememberSafe } from "./preferences.js";
import { download } from "./files.js";
import { openPreview } from "./preview.js";
const $ = id => document.getElementById(id);
import { fillGallery } from "./gallery.js";
export const resultCards = [...document.querySelectorAll(".stats [data-filter]")];
const percentage = (value) =>
  Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
export function renderResults(results, busy, resultPage, refresh) {
  const gallery = $("gallery").getAttribute("aria-pressed") === "true";
  const cards = [];
  const resultPageSize = gallery ? 24 : 500;
  $("rows").closest("table").classList.toggle("gallery", gallery);
  const rows = results.groups.All;
  const counts = results.groups;
  $("duplicates").textContent = counts.Duplicates.length === 1 ? "1 duplicate" : counts.Duplicates.length + " duplicates";
  $("processed").textContent = rows.length;
  $("nsfw").textContent = counts.NSFW.length;
  $("reviewCount").textContent = counts.Review.length;
  $("normal").textContent = counts.Normal.length;
  $("retry").hidden = busy || !counts.Error.length;
  $("errors").textContent = counts.Error.length;
  $("report").disabled = !rows.length;
  $("htmlReport").disabled = !rows.length || busy;
  $("reuse").textContent = "AI skipped for " + (results.cached + counts.Duplicates.length) +
    " files · " + results.cached + " cached";
  $("copy").disabled =
    busy || (!counts.NSFW.length && !counts.Review.length) || !window.showDirectoryPicker;
  const filter = $("filter").value;
  for (const card of resultCards) {
    card.setAttribute("aria-pressed", String(card.dataset.filter === filter));
  }
  const text = $("search").value.trim().toLowerCase();
  const f = Number($("minF").value), n = Number($("minN").value);
  let visible = text || f || n ? counts[filter].filter(row => matchesFilter(row, text, f, n)) : counts[filter];
  const sort = $("sort").value;
  $("direction").disabled = !sort;
  if (sort) {
    const direction = $("direction").textContent === "Ascending" ? 1 : -1;
    visible = visible.slice().sort((a,b) => a[sort] == null || b[sort] == null
      ? Number(a[sort] == null) - Number(b[sort] == null) : direction*(a[sort]-b[sort]));
  }
  function selection() {
    $("selectionTools").hidden = !results.selected.size;
    $("copySelected").disabled = busy || !window.showDirectoryPicker;
    $("copySelected").textContent = "Copy selected (" + results.selected.size + ")";
  }
  selection();
  const oldestPage = Math.max(
    0,
    Math.ceil(visible.length / resultPageSize) - 1,
  );
  resultPage = Math.min(resultPage, oldestPage);
  const offset = resultPage * resultPageSize;
  const end = sort ? Math.min(visible.length, offset + resultPageSize) : visible.length - offset;
  const start = sort ? offset : Math.max(0, end - resultPageSize);
  $("olderResults").textContent = sort ? "Next" : "Older";
  $("newerResults").textContent = sort ? "Previous" : "Newer";
  $("resultPagination").hidden = oldestPage === 0;
  $("resultRange").textContent = visible.length
    ? `Showing ${start + 1}–${end} of ${visible.length} results`
    : "No matching results";
  $("olderResults").disabled = resultPage === oldestPage;
  $("newerResults").disabled = resultPage === 0;
  const tbody = $("rows");
  tbody.replaceChildren();
  if (!visible.length) {
    const tr = tbody.insertRow();
    const td = tr.insertCell();
    td.colSpan = 5;
    td.className = "empty";
    if (filter === "All") {
      td.textContent = "Results will appear here after scanning.";
    } else if (filter === "Error") {
      td.textContent = "No scanning errors.";
    } else {
      td.textContent = `No ${filter} results.`;
    }
  }
  for (const row of visible.slice(start, end)) {
    const tr = tbody.insertRow();
    const name = tr.insertCell();
    name.textContent = row.relative_path;
    if (row.file) {
      const info = document.createElement("small");
      info.textContent = row.size_bytes.toLocaleString() + " B · " + new Date(row.modified_ms).toLocaleString();
      name.append(info);
      if (gallery && !busy) cards.push([name,row]);
    }
    if (row.duplicate_of) {
      const link = document.createElement("small");
      link.textContent = "Duplicate of " + row.duplicate_of;
      name.append(link);
    }
    name.title = row.error || row.relative_path;
    const result = tr.insertCell();
    result.className = row.classification;
    result.textContent = row.marked_safe ? "Safe · AI " + row.classification : row.classification;
    const detail = document.createElement("small");
    detail.textContent = row.error || explanation(row.reason);
    if (row.detected_seconds != null)
      result.append(document.createElement("br"), clock(row.detected_seconds, true));
    result.append(detail);
    tr.insertCell().textContent = percentage(row.falconsai_nsfw);
    tr.insertCell().textContent = percentage(row.nudenet_score);
    const action = tr.insertCell();
    if (["NSFW", "Review"].includes(row.classification)) {
      if (!row.marked_safe && window.showDirectoryPicker) {
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = results.selected.has(row);
        box.disabled = busy;
        box.setAttribute("aria-label", "Select " + row.relative_path);
        box.onchange = () => {
          if (box.checked) results.selected.add(row);
          else results.selected.delete(row);
          selection();
        };
        name.prepend(box);
      }
      const safe = document.createElement("button");
      safe.disabled = busy;
      safe.textContent = row.marked_safe ? "Undo safe" : "Mark as safe";
      safe.title = "Remember for the same path, size and modification time";
      safe.onclick = () => {
        row.marked_safe = !row.marked_safe;
        rememberSafe(row.safeKey, row.marked_safe);
        results.selected.delete(row);
        const snapshot = rows.slice();
        for (const group of Object.values(counts)) group.length = 0;
        results.cached = 0;
        for (const item of snapshot) results.add(item);
        refresh();
      };
      action.append(safe);
      const preview = document.createElement("button");
      preview.textContent = "Preview";
      preview.className = "secondary";
      preview.onclick = () => openPreview(row);
      action.append(preview);
      const button = document.createElement("button");
      button.textContent = "Download";
      button.className = "secondary";
      button.onclick = () => download(row.file, row.file.name);
      action.append(button);
    } else action.textContent = "—";
  }
  if (gallery) fillGallery(cards);
  return resultPage;
}

export function rowFor(file, path, media, scores, classification, reason) {
  return {
    file,
    relative_path: path,
    media,
    classification,
    reason,
    falconsai_nsfw: scores.falconsai,
    nudenet_score: scores.nudenet,
    nudenet_label: scores.nudenet_label,
    falconsai_center: scores.falconsai_center,
    falconsai_middle: scores.falconsai_middle,
  };
}
