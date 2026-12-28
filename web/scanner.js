export const MODEL_SPECS = [
  {
    name: "Falconsai",
    url: "https://huggingface.co/onnx-community/nsfw_image_detection-ONNX/resolve/1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5/onnx/model.onnx",
    size: 343401688,
    hash: "a4316a4fb750169ac4fcabaabee1fcbd982b0ee8c0cc63fe3e944954bb9a7d9c",
  },
  {
    name: "NudeNet",
    url: "https://raw.githubusercontent.com/notAI-tech/NudeNet/6ccc81c6c305cccfd46d92b414f8a5c0a816574d/nudenet/320n.onnx",
    size: 12150158,
    hash: "c15d8273adad2d0a92f014cc69ab2d6c311a06777a55545f2c4eb46f51911f0f",
  },
];
const labels = {
  2: "BUTTOCKS_EXPOSED",
  3: "FEMALE_BREAST_EXPOSED",
  4: "FEMALE_GENITALIA_EXPOSED",
  6: "ANUS_EXPOSED",
  14: "MALE_GENITALIA_EXPOSED",
};
export const fileType = (file) => {
  const ext = file.name.split(".").pop().toLowerCase();
  if (
    [
      "jpg",
      "jpeg",
      "jfif",
      "png",
      "webp",
      "bmp",
      "tif",
      "tiff",
      "gif",
      "heic",
      "heif",
      "avif",
    ].includes(ext)
  )
    return "images";
  if (
    [
      "mp4",
      "mov",
      "m4v",
      "3gp",
      "3g2",
      "mkv",
      "webm",
      "avi",
      "mpg",
      "mpeg",
      "ts",
      "m2ts",
      "mts",
      "wmv",
      "flv",
      "ogv",
      "vob",
    ].includes(ext)
  )
    return "videos";
  return "";
};
export function classify(scores, { high, review, nude }) {
  if (scores.falconsai >= review && scores.nudenet >= nude)
    return ["NSFW", "both_models"];
  if (
    scores.falconsai >= review &&
    scores.falconsai_center >= high &&
    scores.falconsai_middle >= review
  )
    return ["Review", "consistent_falconsai"];
  if (scores.nudenet >= Math.max(high, nude))
    return ["Review", "strong_nudenet"];
  return ["Normal", "insufficient_signal"];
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
    "media",
    "classification",
    "falconsai_nsfw",
    "nudenet_score",
    "nudenet_label",
    "falconsai_center",
    "falconsai_middle",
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

export const intervals = { quick: 10, balanced: 3, deep: 1 };

export function strongest(best, scores, options, position) {
  const [classification, reason] = classify(scores, options);
  const rank = { Normal: 0, Review: 1, NSFW: 2 };
  if (best) {
    if (rank[best.classification] > rank[classification]) return best;
    if (best.classification === classification &&
        best.scores.falconsai * best.scores.nudenet >= scores.falconsai * scores.nudenet)
      return best;
  }
  return { scores, classification, reason: reason + "_at_" + position };
}

export function sceneChanged(previous, pixels) {
  if (!previous) return false;
  let difference = 0;
  for (let i = 0; i < pixels.length; i++) {
    if (i % 4 !== 3) difference += Math.abs(previous[i] - pixels[i]);
  }
  return difference >= 35 * pixels.length * 0.75;
}

export function resultIndex() {
  const groups = { All: [], NSFW: [], Review: [], Normal: [], Error: [] };
  return {
    groups,
    add(row) {
      groups.All.push(row);
      groups[row.classification].push(row);
    },
  };
}

export function cacheKey(file, options, sequence) {
  return JSON.stringify([file.size, file.lastModified, sequence ? options : null]);
}
