import { recordScan, restoreSettings, isSafe, safeKey } from "./preferences.js";
import { allowedPath, thresholds, intervals, clock, ScanTimer, classify, fileType, csv, resultIndex, cacheKey } from "./scanner.js";
import { duplicateIndex } from "./duplicates.js";
import { scanVideo, scanGif } from "./media.js";
import { renderResults, resultCards, rowFor } from "./results.js";
import { collectFolder, download, copyFile, droppedFiles, exportHTML } from "./files.js";
const $ = (id) => document.getElementById(id);
let files = [],
  folderName = "",
  results = resultIndex(),
  rows = results.groups.All,
  cancelLoad, timer, resumeScan,
  worker,
  busy = false,
  stopped = false,
  usingGPU = false,
  modelReady = false,
  resultPage = 0,
  scoresCache = new WeakMap();
for (const [key, value] of Object.entries(thresholds)) $(key).value = value.toFixed(2);
for (const [key, seconds] of Object.entries(intervals)) {
  const title = key[0].toUpperCase() + key.slice(1);
  const extra = key === "quick" ? "" : " + scene changes";
  $("videoMode").add(new Option(title + " · " + seconds + " s" + extra, key));
}
$("videoMode").value = "balanced";
restoreSettings();

function render() {
  resultPage = renderResults(results, busy, resultPage, render);
}
const mode = () => document.querySelector("[name=mode]:checked").value;
function selected() {
  const type = mode();
  const excluded = $("exclude").value.toLowerCase().split(",")
    .map(x => x.trim().replaceAll("\\", "/").replace(/^\/+|\/+$/g, "")).filter(Boolean);
  return files.filter(file => (type === "both" || fileType(file) === type)
    && (!excluded.length || allowedPath(file.path, excluded)));
}
const status = (text) => ($("status").textContent = text);
const state = (text) => ($("state").textContent = text);
function showElapsed(milliseconds) {
  const time = $("scanTime");
  time.textContent = clock(milliseconds / 1000);
  time.dateTime = "PT" + Math.floor(milliseconds / 1000) + "S";
}
function updateSelection() {
  $("sampling").hidden = mode() === "images";
  const images = files.filter((f) => fileType(f) === "images").length,
    videos = files.length - images;
  const count = selected().length;
  $("selection").textContent = folderName
    ? `${folderName} · ${images} images · ${videos} videos · ${count} selected for scanning`
    : "No folder selected";
  $("start").disabled = busy || !count;
}
$("exclude").oninput = updateSelection;
for (const key of ["search", "minF", "minN"]) $(key).oninput = () => showResults($("filter").value);
$("resetFilters").onclick = () => {
  for (const key of ["search", "minF", "minN"]) $(key).value = "";
  showResults("All");
};
$("clearSelected").onclick = () => { results.selected.clear(); render(); };
function pick(name, entries) {
  folderName = name;
  files = entries;
  scoresCache = new WeakMap();
  results = resultIndex();
  rows = results.groups.All;
  resultPage = 0;
  $("progress").value = 0;
  showElapsed(0);
  $("rate").textContent = "— files/s";
  $("eta").textContent = "Remaining —";
  state("Ready");
  render();
  updateSelection();
  status(
    files.length
      ? "Ready to scan."
      : "No supported media files found in this folder.",
  );
}
const zone = document.querySelector(".folder-picker");
document.addEventListener("dragover", event => {
  event.preventDefault();
  if (!busy) zone.classList.add("dragging");
});
document.addEventListener("dragleave", event => {
  if (!event.relatedTarget) zone.classList.remove("dragging");
});
document.addEventListener("drop", async event => {
  event.preventDefault();
  zone.classList.remove("dragging");
  if (busy || document.querySelector("dialog[open]")) return;
  setBusy(true);
  $("stop").disabled = true;
  status("Reading dropped files…");
  try {
    const entries = await droppedFiles(event.dataTransfer);
    if (entries.length) pick("Dropped files", entries);
    else status("No supported files dropped. Try Choose folder.");
  } catch (error) {
    status(error.message);
  } finally {
    setBusy(false);
  }
});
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
$("threads").onchange = $("device").onchange = () => {
  worker?.terminate();
  worker = null;
  modelReady = false;
  scoresCache = new WeakMap();
  $("engineInfo").textContent = "AI processing will start with the next scan";
};

function showBackend({ gpu, threads = 1 }) {
  usingGPU = Boolean(gpu);
  $("engineInfo").textContent = gpu ? "Local AI · WebGPU" :
    `Local AI · ${threads} CPU ${threads === 1 ? "thread" : "threads"}`;
}
function call(type, bitmap, singleThread = false, options) {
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
        if (data.fatal) {
          modelReady = false;
          worker?.terminate();
          worker = null;
        }
        const error = Error(data.error);
        error.retrySingleThread = data.retrySingleThread;
        reject(error);
      } else {
        if (data.gpu !== undefined) showBackend(data);
        resolve(data.result);
      }
    };
    worker.onerror = (e) => {
      modelReady = false;
      worker.terminate();
      worker = null;
      const error = Error(e.message || "AI worker failed to start.");
      error.retrySingleThread = true;
      reject(error);
    };
    // Keep the source on the main thread during GPU inference for crash recovery.
    if (bitmap) worker.postMessage({ type, bitmap, options }, usingGPU ? [] : [bitmap]);
    else worker.postMessage({ type, singleThread, threads: Number($("threads").value), preferGPU: $("device").value === "auto" });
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
  showBackend(result);
  modelReady = true;
}
async function predict(bitmap, options) {
  if (!usingGPU) return call("predict", bitmap, false, options);
  let timeout;
  try {
    return await Promise.race([
      call("predict", bitmap, false, options),
      new Promise((_, reject) => {
        timeout = setTimeout(() => reject(Error("GPU prediction timed out.")), 30000);
      }),
    ]);
  } catch (error) {
    // The worker handles provider errors. A crash or hang needs a fresh CPU worker.
    if (stopped) throw error;
    worker?.terminate();
    worker = null;
    modelReady = false;
    usingGPU = false;
    status("Restarting AI on CPU…");
    try {
      const result = await call("load", null, true);
      showBackend(result);
      modelReady = true;
    } finally {
      cancelLoad = null;
    }
    return await call("predict", bitmap, false, options);
  } finally {
    clearTimeout(timeout);
    bitmap.close();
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
$("filter").onchange = $("sort").onchange = () => showResults($("filter").value);
$("direction").onclick = () => {
  $("direction").textContent = $("direction").textContent === "Descending" ? "Ascending" : "Descending";
  showResults($("filter").value);
};
$("gallery").onclick = () => {
  const active = $("gallery").getAttribute("aria-pressed") !== "true";
  $("gallery").setAttribute("aria-pressed", String(active));
  $("gallery").textContent = active ? "Table view" : "Blurred gallery";
  showResults($("filter").value);
};
$("htmlReport").onclick = () => exportHTML(rows).catch(e => status(e.message));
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
let pauseGate;
const waitForResume = () => pauseGate;
$("pause").onclick = () => {
  if (resumeScan) {
    resumeScan();
    state("Scanning");
    return;
  }
  timer.pause();
  pauseGate = new Promise(resolve => {
    resumeScan = () => {
      timer.resume();
      resumeScan = null;
      $("pause").textContent = "Pause";
      resolve();
    };
  });
  $("pause").textContent = "Resume";
  state("Paused");
};
$("stop").onclick = () => {
  stopped = true;
  resumeScan?.();
  $("pause").disabled = true;
  cancelLoad?.();
  $("stop").disabled = true;
  status("Stopping after the current inference…");
};
$("start").onclick = () => scan(false);
$("retry").onclick = () => scan(true);
async function scan(retry) {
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
  const previous = retry ? results : null;
  const failed = new Set(previous?.groups.Error.map(row => row.relative_path));
  const queue = retry ? selected().filter(entry => failed.has(entry.path)) : selected().slice(0, limit);
  if (retry && !queue.length) {
    status("No failed files match the current media and folder settings.");
    return;
  }
  if (!queue.length) return;
  results = resultIndex();
  rows = results.groups.All;
  resultPage = 0;
  stopped = false;
  $("progress").max = queue.length;
  $("progress").value = 0;
  timer = new ScanTimer();
  const updateElapsed = () => {
    const elapsed = timer.elapsed();
    showElapsed(elapsed);
    const rate = rows.length / Math.max(elapsed / 1000, 0.001);
    $("rate").textContent = rate ? rate.toFixed(2) + " files/s" : "— files/s";
    const eta = rate && !stopped ? clock(Math.ceil((queue.length - rows.length) / rate)) : "—";
    $("eta").textContent = "Remaining " + eta;
  };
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
    $("start").hidden = true;
    $("pause").hidden = false;
    $("pause").disabled = false;
    const controls = {
      checkpoint: () => resumeScan ? waitForResume() : undefined,
      predict: bitmap => predict(bitmap, options),
      stopped: () => stopped,
      status,
    };
    const lookup = duplicateIndex(controls);
    let lastRender = 0;
    for (const entry of queue) {
      if (resumeScan) await waitForResume();
      if (stopped) break;
      const media = fileType(entry);
      status(`Scanning ${entry.path}…`);
      try {
        const file = await entry.getFile();
        const gif = /\.gif$/i.test(file.name);
        const sequence = media === "videos" || gif;
        const { original, remember } = await lookup(file, gif ? "gif" : media);
        if (stopped) break;
        const cached = scoresCache.get(entry);
        const key = cacheKey(file, options, sequence || cached?.partial);
        let result = original?.result ?? (cached?.key === key ? cached.result : null);
        if (!result) {
          if (sequence) {
            const scanMedia = gif ? scanGif : scanVideo;
            const sequenceOptions = { ...options, sequence: true };
            try {
              result = await scanMedia(file, options, {
                ...controls, predict: bitmap => predict(bitmap, sequenceOptions),
              });
            } finally {
              worker?.postMessage({ type: "endSequence" });
            }
          } else result = { scores: await controls.predict(await createImageBitmap(file)) };
          if (!result || stopped) break;
        }
        if (!original) remember({ path: entry.path, result });
        if (original || cached?.key !== key) {
          const partial = result.scores.falconsai_middle == null;
          scoresCache.set(entry, { key: cacheKey(file, options, sequence || partial), result, partial });
        }
        const [classification, reason] = sequence
          ? [result.classification, result.reason]
          : classify(result.scores, options);
        const keyForSafe = ["Review", "NSFW"].includes(classification)
          ? await safeKey(entry.path, file) : null;
        results.add({
          cached: !original && cached?.key === key,
          size_bytes: file.size,
          modified_ms: file.lastModified,
          safeKey: keyForSafe,
          marked_safe: isSafe(keyForSafe),
          ...rowFor(file, entry.path, media, result.scores, classification, reason),
          detected_seconds: result.detected_seconds,
          duplicate_of: original?.path,
        });
      } catch (error) {
        if (stopped) break;
        results.add({
          relative_path: entry.path,
          media,
          classification: "Error",
          error: error.message || String(error),
        });
        if (!modelReady) throw error;
      }
      if (resumeScan) await waitForResume();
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
    resumeScan?.();
    $("start").hidden = false;
    $("pause").hidden = true;
    clearInterval(elapsedTimer);
    updateElapsed();
    recordScan(results.groups, $("scanTime").textContent, $("state").textContent);
    if (previous) {
      const replacements = new Map(rows.map(row => [row.relative_path, row]));
      results = resultIndex();
      for (const row of previous.groups.All)
        results.add(replacements.get(row.relative_path) ?? row);
      results.selected = previous.selected;
      rows = results.groups.All;
    }
    setBusy(false);
  }
}
$("copy").onclick = () => startCopy(false);
$("copySelected").onclick = () => startCopy(true);
async function startCopy(selectedOnly) {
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
      !r.marked_safe && ["NSFW", "Review"].includes(r.classification) && (!selectedOnly || results.selected.has(r)),
    )) {
      try {
        await copyFile(output, row);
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
