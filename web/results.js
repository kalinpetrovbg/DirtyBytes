import { clock, explanation } from "./scanner.js";
import { download } from "./files.js";
import { openPreview } from "./preview.js";
const $ = id => document.getElementById(id);
const resultPageSize = 500;
export const resultCards = [...document.querySelectorAll(".stats [data-filter]")];
const percentage = (value) =>
  Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
export function renderResults(results, busy, resultPage) {
  const rows = results.groups.All;
  const counts = results.groups;
  $("duplicates").textContent = counts.Duplicates.length === 1 ? "1 duplicate" : counts.Duplicates.length + " duplicates";
  $("processed").textContent = rows.length;
  $("nsfw").textContent = counts.NSFW.length;
  $("reviewCount").textContent = counts.Review.length;
  $("normal").textContent = counts.Normal.length;
  $("errors").textContent = counts.Error.length;
  $("report").disabled = !rows.length;
  $("copy").disabled =
    busy || (!counts.NSFW.length && !counts.Review.length) || !window.showDirectoryPicker;
  const filter = $("filter").value;
  for (const card of resultCards) {
    card.setAttribute("aria-pressed", String(card.dataset.filter === filter));
  }
  const visible = results.groups[filter];
  const oldestPage = Math.max(
    0,
    Math.ceil(visible.length / resultPageSize) - 1,
  );
  resultPage = Math.min(resultPage, oldestPage);
  const end = visible.length - resultPage * resultPageSize;
  const start = Math.max(0, end - resultPageSize);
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
    if (row.duplicate_of) {
      const link = document.createElement("small");
      link.textContent = "Duplicate of " + row.duplicate_of;
      name.append(link);
    }
    name.title = row.error || row.relative_path;
    const result = tr.insertCell();
    result.className = row.classification;
    result.textContent = row.classification;
    const detail = document.createElement("small");
    detail.textContent = row.error || explanation(row.reason);
    if (row.detected_seconds != null)
      result.append(document.createElement("br"), clock(row.detected_seconds, true));
    result.append(detail);
    tr.insertCell().textContent = percentage(row.falconsai_nsfw);
    tr.insertCell().textContent = percentage(row.nudenet_score);
    const action = tr.insertCell();
    if (["NSFW", "Review"].includes(row.classification)) {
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
