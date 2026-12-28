import { mkdir, copyFile } from "node:fs/promises";
const root = new URL("./", import.meta.url);
const dest = new URL("dist/", root);
await mkdir(new URL("runtime/", dest), { recursive: true });
for (const name of [
  "index.html",
  "dirtybytes.png",
  "dirtybytes.svg",
  "style.css",
  "app.js",
  "scanner.js",
  "files.js",
  "gallery.js",
  "report.html",
  "duplicates.js",
  "backend.js",
  "preferences.js",
  "results.js",
  "media.js",
  "preview.js",
  "config.json",
  "worker.js",
  "bootstrap.js",
  "isolation-worker.js",
]) {
  await copyFile(new URL(name, root), new URL(name, dest));
}
for (const name of [
  "ort.wasm.min.mjs",
  "ort.webgpu.min.mjs",
  "ort-wasm-simd-threaded.jsep.mjs",
  "ort-wasm-simd-threaded.jsep.wasm",
  "ort-wasm-simd-threaded.mjs",
  "ort-wasm-simd-threaded.wasm",
]) {
  await copyFile(
    new URL(`node_modules/onnxruntime-web/dist/${name}`, root),
    new URL(`runtime/${name}`, dest),
  );
}
