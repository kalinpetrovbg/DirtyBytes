import { classify, fileType, csv, strongest, intervals, sceneChanged, resultIndex, cacheKey } from "./scanner.js";
const $ = (id) => document.getElementById(id);
let files = [],
  folderName = "",
  results = resultIndex(),
  rows = results.groups.All,
  cancelLoad,
  worker,
  busy = false,
  stopped = false,
  modelReady = false,
  resultPage = 0,
  scoresCache = new WeakMap();
const resultPageSize = 500;
const resultCards = [...document.querySelectorAll(".stats [data-filter]")];
const mode = () => document.querySelector("[name=mode]:checked").value;
function selected() {
  const type = mode();
  return type === "both" ? files : files.filter((file) => fileType(file) === type);
}
const status = (text) => ($("status").textContent = text);
const state = (text) => ($("state").textContent = text);
function showElapsed(milliseconds) {
  const seconds = Math.floor(milliseconds / 1000);
  const parts = [
    Math.floor(seconds / 3600),
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ];
  const time = $("scanTime");
  time.textContent = parts
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
  time.dateTime = `PT${seconds}S`;
}
function updateSelection() {
  $("sampling").hidden = mode() === "images";
  const images = files.filter((f) => fileType(f) === "images").length,
    videos = files.length - images;
  const count = mode() === "both" ? files.length : mode() === "images" ? images : videos;
  $("selection").textContent = folderName
    ? `${folderName} · ${images} images · ${videos} videos · ${count} selected for scanning`
    : "No folder selected";
  $("start").disabled = busy || !count;
}
function pick(name, entries) {
  folderName = name;
  files = entries;
  scoresCache = new WeakMap();
  results = resultIndex();
  rows = results.groups.All;
  resultPage = 0;
  $("progress").value = 0;
  showElapsed(0);
  state("Ready");
  render();
  updateSelection();
  status(
    files.length
      ? "Ready to scan."
      : "No supported media files found in this folder.",
  );
}
async function collectFolder(directory) {
  const entries = [];
  const pending = [{ directory, path: directory.name }];
  while (pending.length) {
    const current = pending.pop();
    for await (const handle of current.directory.values()) {
      const path = `${current.path}/${handle.name}`;
      if (handle.kind === "directory") {
        pending.push({ directory: handle, path });
      } else if (fileType(handle)) {
        entries.push({
          name: handle.name,
          path,
          getFile: () => handle.getFile(),
        });
      }
    }
  }
  return entries.sort((a, b) => a.path.localeCompare(b.path));
}
$("chooseFolder").onclick = async () => {
  if (busy) return;
  if (typeof window.showDirectoryPicker !== "function") {
    $("folder").click();
    return;
  }
  let directory;
  try {
    directory = await window.showDirectoryPicker({
      mode: "read",
      id: "dirtybytes-source",
    });
  } catch (error) {
    status(
      error.name === "AbortError"
        ? "Folder access canceled or blocked by your browser."
        : error.message,
    );
    return;
  }
  setBusy(true);
  $("stop").disabled = true;
  state("Reading folder");
  status(`Finding media in ${directory.name}…`);
  try {
    pick(directory.name, await collectFolder(directory));
  } catch (error) {
    state("Error");
    status(`Could not read the selected folder: ${error.message}`);
  } finally {
    setBusy(false);
  }
};
$("folder").onchange = (e) => {
  if (busy) return;
  const list = [...e.target.files];
  if (list.length) {
    const name = list[0].webkitRelativePath.split("/")[0];
    pick(
      name,
      list.filter(fileType).map((file) => ({
        name: file.name,
        path: file.webkitRelativePath || file.name,
        getFile: () => file,
      })),
    );
  }
  e.target.value = "";
};
if (typeof window.showDirectoryPicker !== "function") {
  $("folderPermission").textContent =
    "Your browser may display an “Upload” permission prompt. DirtyBytes processes the selected files locally.";
  $("folderPermission").hidden = false;
}
for (const input of document.querySelectorAll("[name=mode]"))
  input.onchange = updateSelection;
function setBusy(value) {
  busy = value;
  for (const el of document.querySelectorAll(".config input,.config button,.config select"))
    el.disabled = value;
  $("stop").disabled = !value;
  updateSelection();
  render();
}
function call(type, bitmap, singleThread = false) {
  return new Promise((resolve, reject) => {
    try {
      if (!worker)
        worker = new Worker(new URL("./worker.js", import.meta.url), {
          type: "module",
        });
    } catch (e) {
      reject(e);
      return;
    }
    if (type === "load") {
      cancelLoad = () => {
        worker?.terminate();
        worker = null;
        reject(new DOMException("Stopped", "AbortError"));
      };
    }
    worker.onmessage = ({ data }) => {
      if (data.status) status(data.status);
      else if (data.error) {
        const error = Error(data.error);
        error.retrySingleThread = data.retrySingleThread;
        reject(error);
      } else resolve(data.result);
    };
    worker.onerror = (e) => {
      modelReady = false;
      worker.terminate();
      worker = null;
      const error = Error(e.message || "AI worker failed to start.");
      error.retrySingleThread = true;
      reject(error);
    };
    if (bitmap) worker.postMessage({ type, bitmap }, [bitmap]);
    else worker.postMessage({ type, singleThread });
  });
}
async function prepareModels() {
  let result;
  try {
    result = await call("load");
  } catch (error) {
    worker?.terminate();
    worker = null;
    if (!self.crossOriginIsolated || !error.retrySingleThread) throw error;
    status("Retrying with one CPU thread…");
    try {
      result = await call("load", null, true);
    } catch (fallbackError) {
      worker?.terminate();
      worker = null;
      throw fallbackError;
    }
  }
  const threads = result.threads || 1;
  $("engineInfo").textContent =
    `Local AI · ${threads} CPU ${threads === 1 ? "thread" : "threads"}`;
  modelReady = true;
}
function download(blob, name) {
  const url = URL.createObjectURL(blob),
    a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
const percentage = (value) =>
  Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
function render() {
  const counts = results.groups;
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
    name.title = row.error || row.relative_path;
    const result = tr.insertCell();
    result.className = row.classification;
    result.textContent = row.classification;
    result.title = row.error || row.reason || "";
    tr.insertCell().textContent = percentage(row.falconsai_nsfw);
    tr.insertCell().textContent = percentage(row.nudenet_score);
    const action = tr.insertCell();
    if (["NSFW", "Review"].includes(row.classification)) {
      const button = document.createElement("button");
      button.textContent = "Download";
      button.className = "secondary";
      button.onclick = () => download(row.file, row.file.name);
      action.append(button);
    } else action.textContent = "—";
  }
}
function showResults(filter) {
  $("filter").value = filter;
  resultPage = 0;
  render();
  document.querySelector(".table-scroll").scrollTop = 0;
}
for (const card of resultCards) {
  card.onclick = () => showResults(card.dataset.filter);
}
$("filter").onchange = () => showResults($("filter").value);
$("olderResults").onclick = () => {
  resultPage++;
  render();
  document.querySelector(".table-scroll").scrollTop = 0;
};
$("newerResults").onclick = () => {
  resultPage--;
  render();
  document.querySelector(".table-scroll").scrollTop = 0;
};
$("report").onclick = () =>
  download(
    new Blob([csv(rows)], { type: "text/csv;charset=utf-8" }),
    "dirtybytes-results.csv",
  );
$("stop").onclick = () => {
  stopped = true;
  cancelLoad?.();
  $("stop").disabled = true;
  status("Stopping after the current inference…");
};
function waitVideo(video, event, action) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(
      () => finish(Error("Video decoding timed out.")),
      30000,
    );
    const done = () => finish(),
      fail = () => finish(Error("The browser cannot decode this video."));
    function finish(error) {
      clearTimeout(timeout);
      video.removeEventListener(event, done);
      video.removeEventListener("error", fail);
      error ? reject(error) : resolve();
    }
    video.addEventListener(event, done, { once: true });
    video.addEventListener("error", fail, { once: true });
    try {
      action();
    } catch (e) {
      finish(e);
    }
  });
}
async function scanVideo(file, options) {
  const video = document.createElement("video");
  video.preload = "auto";
  video.muted = true;
  video.playsInline = true;
  const url = URL.createObjectURL(file);
  try {
    await waitVideo(video, "loadeddata", () => {
      video.src = url;
    });
    if (!Number.isFinite(video.duration) || !video.videoWidth)
      throw Error("Video duration or dimensions are unavailable.");
    const last = Math.max(0, video.duration - 0.04);
    let best = null;
    const interval = intervals[options.sampling];
    const step = options.sampling === "quick" ? interval : 0.25;
    const context = new OffscreenCanvas(32, 18).getContext("2d", { willReadFrequently: true });
    let previous;
    for (let time = 0; ; time = Math.min(time + step, last)) {
      if (stopped) return null;
      if (Math.abs(video.currentTime - time) > 0.001)
        await waitVideo(video, "seeked", () => {
          video.currentTime = time;
        });
      if (stopped) return null;
      if (options.sampling !== "quick") {
        context.drawImage(video, 0, 0, 32, 18);
        const pixels = context.getImageData(0, 0, 32, 18).data;
        const changed = sceneChanged(previous, pixels);
        previous = pixels;
        if (!changed && time < last && time % interval !== 0) continue;
      }
      status(
        `${file.name} · ${Math.round(time)}s / ${Math.round(video.duration)}s`,
      );
      const scores = await call("predict", await createImageBitmap(video));
      best = strongest(best, scores, options, time.toFixed(2) + "s");
      if (best.classification === "NSFW" || time >= last) break;
    }
    return stopped ? null : best;
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}
async function scanGif(file, options) {
  if (!globalThis.ImageDecoder || !(await ImageDecoder.isTypeSupported("image/gif")))
    throw Error("GIF frame decoding unavailable. Use the desktop scanner.");
  const decoder = new ImageDecoder({ type: "image/gif", data: file.stream() });
  try {
    await decoder.completed;
    await decoder.tracks.ready;
    const count = decoder.tracks.selectedTrack?.frameCount;
    if (!count) throw Error("No readable GIF frames.");
    let best = null;
    for (let i = 0; i < count; i++) {
      if (stopped) return null;
      const { image } = await decoder.decode({ frameIndex: i });
      try {
        const scores = await call("predict", await createImageBitmap(image));
        best = strongest(best, scores, options, "frame_" + (i + 1));
      } finally {
        image.close();
      }
      if (best.classification === "NSFW") break;
    }
    return stopped ? null : best;
  } finally {
    decoder.close();
  }
}

function rowFor(file, path, media, scores, classification, reason) {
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
$("start").onclick = async () => {
  const options = {
    sampling: $("videoMode").value,
    high: Number($("high").value),
    review: Number($("review").value),
    nude: Number($("nude").value),
  };
  const limit = $("limit").value ? Number($("limit").value) : Infinity;
  if (!(
    options.review > 0 &&
    options.review < options.high &&
    options.high <= 1 &&
    options.nude >= 0.25 &&
    options.nude <= 1 &&
    (limit === Infinity || (Number.isInteger(limit) && limit > 0))
  )) {
    status(
      "Enter valid thresholds (0 < review < high ≤ 1; NudeNet 0.25–1) and a positive file limit.",
    );
    return;
  }
  if (!window.Worker || !window.OffscreenCanvas || !window.createImageBitmap) {
    status(
      "This browser does not support local media inference. Try a current version of Chrome or Edge.",
    );
    return;
  }
  const queue = selected().slice(0, limit);
  if (!queue.length) return;
  results = resultIndex();
  rows = results.groups.All;
  resultPage = 0;
  stopped = false;
  $("progress").max = queue.length;
  $("progress").value = 0;
  const scanStartedAt = performance.now();
  const updateElapsed = () => showElapsed(performance.now() - scanStartedAt);
  updateElapsed();
  const elapsedTimer = setInterval(updateElapsed, 500);
  setBusy(true);
  state("Scanning");
  try {
    if (!modelReady) {
      status("Preparing AI models…");
      try {
        await prepareModels();
      } finally {
        cancelLoad = null;
      }
    }
    let lastRender = 0;
    for (const entry of queue) {
      if (stopped) break;
      const media = fileType(entry);
      status(`Scanning ${entry.path}…`);
      try {
        const file = await entry.getFile();
        const gif = /\.gif$/i.test(file.name);
        const sequence = media === "videos" || gif;
        const key = cacheKey(file, options, sequence);
        const cached = scoresCache.get(entry);
        let result = cached?.key === key ? cached.result : null;
        if (!result) {
          if (media === "videos") result = await scanVideo(file, options);
          else if (gif) result = await scanGif(file, options);
          else result = { scores: await call("predict", await createImageBitmap(file)) };
          if (!result || stopped) break;
          scoresCache.set(entry, { key, result });
        }
        const [classification, reason] = sequence
          ? [result.classification, result.reason]
          : classify(result.scores, options);
        results.add(rowFor(file, entry.path, media, result.scores, classification, reason));
      } catch (error) {
        results.add({
          relative_path: entry.path,
          media,
          classification: "Error",
          error: error.message || String(error),
        });
        if (!modelReady) throw error;
      }
      $("progress").value = rows.length;
      if (performance.now() - lastRender >= 250) {
        render();
        lastRender = performance.now();
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
    }
    state(stopped ? "Stopped" : "Complete");
    status(
      `${stopped ? "Stopped" : "Finished"} · ${rows.length} of ${queue.length} files processed.`,
    );
  } catch (error) {
    state(stopped ? "Stopped" : "Error");
    status(stopped ? "Stopped." : error.message || String(error));
  } finally {
    clearInterval(elapsedTimer);
    updateElapsed();
    setBusy(false);
  }
};
$("copy").onclick = async () => {
  if (busy) return;
  let output;
  try {
    output = await window.showDirectoryPicker({
      mode: "readwrite",
      id: "dirtybytes-output",
    });
  } catch (error) {
    if (error.name !== "AbortError") status(error.message);
    return;
  }
  setBusy(true);
  $("stop").disabled = true;
  state("Copying");
  let copied = 0,
    errors = 0;
  try {
    for (const row of rows.filter((r) =>
      ["NSFW", "Review"].includes(r.classification),
    )) {
      try {
        let folder = await output.getDirectoryHandle(row.classification, {
          create: true,
        });
        const parts = row.relative_path.split("/");
        const name = parts.pop();
        for (const part of parts)
          folder = await folder.getDirectoryHandle(part, { create: true });
        let target = name,
          suffix = 1;
        const dot = name.lastIndexOf(".");
        const stem = dot > 0 ? name.slice(0, dot) : name,
          extension = dot > 0 ? name.slice(dot) : "";
        while (true) {
          try {
            await folder.getFileHandle(target);
            target = `${stem} (${++suffix})${extension}`;
          } catch (e) {
            if (e.name === "NotFoundError") break;
            throw e;
          }
        }
        const handle = await folder.getFileHandle(target, { create: true });
        const writer = await handle.createWritable();
        try {
          await writer.write(row.file);
          await writer.close();
        } catch (e) {
          await writer.abort();
          throw e;
        }
        copied++;
      } catch (error) {
        errors++;
        status(`Copy failed for ${row.relative_path}: ${error.message}`);
      }
    }
    status(
      `Copied ${copied} flagged files${errors ? `; ${errors} copy errors` : ""}.`,
    );
    state("Complete");
  } finally {
    setBusy(false);
  }
};
updateSelection();
render();
$("chooseFolder").disabled = false;
status("Choose a folder to begin.");
