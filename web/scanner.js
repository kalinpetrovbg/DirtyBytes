import config from "./config.json" with { type: "json" };

export const { models: MODEL_SPECS, intervals, thresholds } = config;
const { labels, rules, extensions } = config;
export function fileType(file) {
  const ext = file.name.split(".").pop().toLowerCase();
  if (extensions.images.includes(ext)) return "images";
  if (extensions.videos.includes(ext)) return "videos";
  return "";
}

export function classify(scores, options) {
  for (const rule of rules) {
    if (Object.entries(rule.minimum).every(([field, keys]) =>
      keys.every(key => scores[field] >= options[key])))
      return [rule.category, rule.reason];
  }
  throw Error("No matching classification rule.");
}

export function nudeScore(data, dims, width, height) {
  if (dims.length !== 3 || dims[1] !== 22)
    throw Error("Unexpected NudeNet output shape.");
  const count = dims[2];
  let best = 0,
    label = "";
  for (let i = 0; i < count; i++) {
    if (
      data[i] < 0 ||
      data[i] >= width ||
      data[count + i] < 0 ||
      data[count + i] >= height
    )
      continue;
    let winner = 0,
      score = data[4 * count + i];
    for (let c = 1; c < 18; c++) {
      const p = data[(c + 4) * count + i];
      if (p > score) {
        winner = c;
        score = p;
      }
    }
    if (labels[winner] && score >= 0.25 && score > best) {
      best = score;
      label = labels[winner];
    }
  }
  return { score: best, label };
}
export function csv(rows) {
  const fields = [
    "relative_path",
    "duplicate_of",
    "media",
    "classification",
    "marked_safe", "size_bytes", "modified_ms", "cached",
    "falconsai_nsfw",
    "nudenet_score",
    "nudenet_label",
    "falconsai_center",
    "falconsai_middle",
    "detected_seconds",
    "reason",
    "error",
  ];
  const cell = (value) => {
    let text = String(value ?? "");
    if (typeof value === "string" && /^[\s]*[=+\-@]|^[\t\r\n]/.test(text))
      text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  };
  return (
    "\ufeff" +
    [
      fields.join(";"),
      ...rows.map((row) => fields.map((key) => cell(row[key])).join(";")),
    ].join("\r\n")
  );
}



export function strongest(best, scores, options, position) {
  const [classification, reason] = classify(scores, options);
  const rank = { Normal: 0, Review: 1, NSFW: 2 };
  if (best) {
    if (rank[best.classification] > rank[classification]) return best;
    if (best.classification === classification &&
        best.scores.falconsai * best.scores.nudenet >= scores.falconsai * scores.nudenet)
      return best;
  }
  return {
    scores, classification, reason: reason + "_at_" + position,
    detected_seconds: classification !== "Normal" && position.endsWith("s")
      ? Number(position.slice(0, -1)) : null,
  };
}

export function sceneChanged(previous, pixels) {
  if (!previous) return false;
  let difference = 0;
  const limit = config.sceneDifference * pixels.length * 0.75;
  for (let i = 0; i < pixels.length; i += 4) {
    difference += Math.abs(previous[i] - pixels[i]) +
      Math.abs(previous[i + 1] - pixels[i + 1]) +
      Math.abs(previous[i + 2] - pixels[i + 2]);
    if (difference >= limit) return true;
  }
  return false;
}

// Each slot represents one model and one view, scoped to a single video or GIF.
// Match every packed RGBA pixel and the unpadded dimensions before skipping inference.
export async function inferOnce(cache, slot, input, infer) {
  if (!cache) return infer(input);
  const { pixels, w, h } = input;
  const words = new Uint32Array(pixels.buffer, pixels.byteOffset, pixels.byteLength / 4);
  const last = cache.get(slot);
  if (last && last.w === w && last.h === h && last.words.length === words.length) {
    let i = 0;
    while (i < words.length && words[i] === last.words[i]) i++;
    if (i === words.length) return last.result;
  }
  const result = await infer(input);
  cache.set(slot, { words, w, h, result });
  return result;
}

export function resultIndex() {
  const groups = { All: [], Safe: [], Duplicates: [], NSFW: [], Review: [], Normal: [], Error: [] };
  return {
    groups,
    selected: new Set(),
    cached: 0,
    add(row) {
      groups.All.push(row);
      if (row.cached && !row.duplicate_of) this.cached++;
      if (row.duplicate_of) groups.Duplicates.push(row);
      groups[row.marked_safe ? "Safe" : row.classification].push(row);
    },
  };
}

export function cacheKey(file, options, sequence) {
  return JSON.stringify([file.size, file.lastModified, sequence ? options : null]);
}

export function clock(seconds, precise = false) {
  const ms = Math.round(seconds * 1000);
  const whole = Math.floor(ms / 1000);
  const parts = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60];
  const base = parts.map(n => String(n).padStart(2, "0")).join(":");
  return precise ? base + "." + String(ms % 1000).padStart(3, "0") : base;
}

export function explanation(reason) {
  return rules.find(rule => rule.reason === reason?.split("_at_")[0])?.description || "";
}

export class ScanTimer {
  constructor(now = performance.now()) {
    this.start = now;
    this.pauseTime = null;
  }
  pause(now = performance.now()) {
    this.pauseTime ??= now;
  }
  resume(now = performance.now()) {
    if (this.pauseTime !== null) this.start += now - this.pauseTime;
    this.pauseTime = null;
  }
  elapsed(now = performance.now()) {
    return (this.pauseTime ?? now) - this.start;
  }
}


export async function predictViews(image, crops, falcons, nude, options) {
  function checked(n) {
    if (!Number.isFinite(n) || n < 0 || n > 1) throw Error("Invalid model result.");
    return n;
  }
  const f = checked(await falcons(image));
  let best = { score: 0, label: "" };
  let fc = null, fm = null;
  const confirmed = () => f >= options.review && best.score >= options.nude;
  const views = [image];
  for (let i = 0; i <= crops.length; i++) {
    if (i) views.push(crops[i - 1]());
    const hit = await nude(views[i]);
    if (checked(hit.score) > best.score) best = hit;
    if (confirmed()) break;
  }
  if (!confirmed() && f >= options.review) {
    fc = checked(await falcons(views[1]));
    if (fc >= options.high) fm = checked(await falcons(views[2]));
  }
  return {
    falconsai: f, falconsai_center: fc, falconsai_middle: fm,
    nudenet: best.score, nudenet_label: best.label,
  };
}

export function allowedPath(path, exclusions) {
  const parts = path.split("/").slice(1, -1).map(part => part.toLowerCase());
  return !exclusions.some(item => item.includes("/")
    ? (parts.join("/") + "/").startsWith(item + "/")
    : parts.includes(item));
}

export function matchesFilter(row, text, falcons, nude) {
  return (!text || row.relative_path.toLowerCase().includes(text)) &&
    (!falcons || row.falconsai_nsfw * 100 >= falcons) &&
    (!nude || row.nudenet_score * 100 >= nude);
}
