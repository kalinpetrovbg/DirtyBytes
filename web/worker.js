import * as ort from "./runtime/ort.wasm.min.mjs";
import { MODEL_SPECS, nudeScore } from "./scanner.js";
ort.env.wasm.numThreads = self.crossOriginIsolated
  ? Math.min(4, navigator.hardwareConcurrency || 4)
  : 1;
ort.env.wasm.initTimeout = 20000;
ort.env.wasm.wasmPaths = new URL("./runtime/", import.meta.url).href;
let sessions;
const status = (message) => postMessage({ status: message });
async function modelBytes(spec) {
  let cache;
  try {
    cache = await caches.open("dirtybytes-models-v1");
  } catch {
    /* optional cache */
  }
  let response = await cache?.match(spec.url);
  if (!response) {
    status(`Downloading ${spec.name} (${Math.round(spec.size / 1e6)} MB)…`);
    response = await fetch(spec.url, { credentials: "omit" });
    if (!response.ok)
      throw Error(`Unable to download ${spec.name}: HTTP ${response.status}`);
    try {
      await cache?.put(spec.url, response.clone());
    } catch {
      /* scan still works */
    }
  }
  status(`Verifying ${spec.name}…`);
  const bytes = await response.arrayBuffer();
  const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
    .map((x) => x.toString(16).padStart(2, "0"))
    .join("");
  if (bytes.byteLength !== spec.size || hash !== spec.hash) {
    await cache?.delete(spec.url);
    throw Error(`${spec.name} integrity check failed. Retry the scan.`);
  }
  return new Uint8Array(bytes);
}
async function load() {
  const loaded = [];
  try {
    for (const spec of MODEL_SPECS) {
      const bytes = await modelBytes(spec);
      status(`Loading ${spec.name} into memory…`);
      const side = spec.name === "Falconsai" ? 224 : 320;
      try {
        loaded.push(
          await ort.InferenceSession.create(bytes, {
            executionProviders: ["wasm"],
            freeDimensionOverrides: {
              batch_size: 1,
              batch: 1,
              num_channels: 3,
              height: side,
              width: side,
            },
          }),
        );
      } catch (error) {
        const failure = Error(error.message || String(error));
        failure.retrySingleThread = ort.env.wasm.numThreads > 1;
        throw failure;
      }
    }
    sessions = loaded;
  } catch (error) {
    for (const session of loaded) await session.release();
    throw error;
  }
}
function canvas(w, h) {
  return new OffscreenCanvas(Math.max(1, w), Math.max(1, h));
}
function view(source, x, y, w, h) {
  const target = canvas(w, h);
  target
    .getContext("2d")
    .drawImage(source, x, y, w, h, 0, 0, target.width, target.height);
  return target;
}
function input(source, size, detector) {
  const target = canvas(size, size),
    ctx = target.getContext("2d", { willReadFrequently: true });
  const scale = size / Math.max(source.width, source.height);
  const w = detector ? Math.max(1, Math.round(source.width * scale)) : size;
  const h = detector ? Math.max(1, Math.round(source.height * scale)) : size;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, size, size);
  ctx.drawImage(source, 0, 0, w, h);
  const pixels = ctx.getImageData(0, 0, size, size).data,
    plane = size * size;
  const data = new Float32Array(plane * 3);
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const i = y * size + x;
      for (let c = 0; c < 3; c++)
        data[c * plane + i] = detector
          ? pixels[i * 4 + 2 - c] / 255
          : pixels[i * 4 + c] / 127.5 - 1;
    }
  return { tensor: new ort.Tensor("float32", data, [1, 3, size, size]), w, h };
}
async function run(session, tensor) {
  const result = await session.run({ [session.inputNames[0]]: tensor });
  return result[session.outputNames[0]];
}
async function falcons(source) {
  const result = await run(sessions[0], input(source, 224, false).tensor);
  return 1 / (1 + Math.exp(result.data[0] - result.data[1]));
}
async function nude(source) {
  const { tensor, w, h } = input(source, 320, true);
  const result = await run(sessions[1], tensor);
  return nudeScore(result.data, result.dims, w, h);
}
async function predict(bitmap) {
  const scale = Math.min(1, 768 / Math.max(bitmap.width, bitmap.height));
  const w = Math.max(1, Math.round(bitmap.width * scale)),
    h = Math.max(1, Math.round(bitmap.height * scale));
  const image = canvas(w, h);
  image.getContext("2d").drawImage(bitmap, 0, 0, w, h);
  bitmap.close();
  const x = Math.round(w / 8),
    y = Math.round(h / 8),
    top = Math.round(h * 0.15);
  const center = view(
    image,
    x,
    y,
    Math.max(1, w - 2 * x),
    Math.max(1, h - 2 * y),
  );
  const middle = view(image, 0, top, w, Math.max(1, h - 2 * top));
  const f = await falcons(image),
    fc = f >= 0.05 ? await falcons(center) : 0,
    fm = fc >= 0.05 ? await falcons(middle) : 0;
  let best = { score: 0, label: "" };
  for (const source of [image, center, middle]) {
    const score = await nude(source);
    if (score.score > best.score) best = score;
  }
  if (
    ![f, fc, fm, best.score].every(
      (n) => Number.isFinite(n) && n >= 0 && n <= 1,
    )
  )
    throw Error("Invalid model result.");
  return {
    falconsai: f,
    falconsai_center: fc,
    falconsai_middle: fm,
    nudenet: best.score,
    nudenet_label: best.label,
  };
}
self.onmessage = async ({ data }) => {
  try {
    if (data.type === "load") {
      if (!sessions && data.singleThread) ort.env.wasm.numThreads = 1;
      if (!sessions) await load();
      postMessage({ result: { threads: ort.env.wasm.numThreads } });
    } else if (data.type === "predict")
      postMessage({ result: await predict(data.bitmap) });
  } catch (error) {
    postMessage({
      error: error.message || String(error),
      retrySingleThread: Boolean(error.retrySingleThread),
    });
  }
};
