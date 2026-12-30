import test from "node:test";
import assert from "node:assert/strict";
import { intervals, strongest, resultIndex, sceneChanged, cacheKey, csv } from "./scanner.js";

const options = { high: 0.85, review: 0.5, nude: 0.6, sampling: "balanced" };
const review = { falconsai: 0.6, nudenet: 0.1, falconsai_center: 0.9, falconsai_middle: 0.6 };

test("Review survives a later Normal frame with a larger score product", () => {
  const best = strongest(null, review, options, "1s");
  const result = strongest(best, { falconsai: 0.49, nudenet: 0.59 }, options, "2s");
  assert.equal(result.classification, "Review");
  assert.equal(result.reason, "consistent_falconsai_at_1s");
  assert.match(csv([result]), /consistent_falconsai_at_1s/);
});

test("only confirmation within one frame overrides Review", () => {
  let best = strongest(null, review, options, "1s");
  best = strongest(best, { falconsai: 0.1, nudenet: 0.99 }, options, "2s");
  assert.equal(best.classification, "Review");
  best = strongest(best, { falconsai: 0.5, nudenet: 0.6 }, options, "3s");
  assert.equal(best.classification, "NSFW");
});

test("scene changes use color, ignoring alpha and small differences", () => {
  const black = [0, 0, 0, 255];
  assert.equal(sceneChanged(black, [5, 2, 1, 0]), false);
  assert.equal(sceneChanged(black, [255, 255, 255, 255]), true);
});

test("cache expires on file changes and sequence settings", () => {
  const file = { size: 44, lastModified: 1 };
  const key = cacheKey(file, options, true);
  assert.notEqual(key, cacheKey({ ...file, lastModified: 2 }, options, true));
  for (const change of [{ sampling: "deep" }, { high: 0.95 }]) {
    const next = { ...options, ...change };
    assert.notEqual(key, cacheKey(file, next, true));
    assert.equal(cacheKey(file, options, false), cacheKey(file, next, false));
  }
});

test("large result sets retain category order and counts", () => {
  const index = resultIndex();
  for (let i = 0; i < 100000; i++)
    index.add({ i, classification: i % 10 ? "Normal" : "Review" });
  assert.equal(index.groups.All.length, 100000);
  assert.equal(index.groups.Normal.length, 90000);
  assert.equal(index.groups.Review.at(-1).i, 99990);
});

test("video intervals in seconds", () => {
  assert.deepEqual(intervals, { quick: 10, balanced: 3, deep: 1 });
});

import cases from "../classification_cases.json" with { type: "json" };
import { classify, predictViews, clock, ScanTimer } from "./scanner.js";

test("shared cases match all six inferences with the expected call counts", async () => {
  for (const { f, n, options: overrides, expected, calls } of cases) {
    const settings = { ...options, ...overrides };
    let count = 0;
    const scores = await predictViews(0, [() => 1, () => 2],
      i => { count++; return f[i]; },
      i => { count++; return { score: n[i], label: "" }; }, settings);
    const full = { falconsai: f[0], falconsai_center: f[1], falconsai_middle: f[2], nudenet: Math.max(...n) };
    assert.deepEqual(classify(full, settings), expected);
    assert.deepEqual(classify(scores, settings), expected);
    assert.equal(count, calls);
  }
});

test("zero and fractional seconds survive classification and CSV export", () => {
  assert.equal(strongest(null, review, options, "0.00s").detected_seconds, 0);
  const hit = strongest(null, review, options, "2.25s");
  assert.match(csv([hit]), /"2.25"/);
  assert.equal(clock(hit.detected_seconds, true), "00:00:02.250");
});

test("pause time does not affect rate or remaining time", () => {
  const timer = new ScanTimer(100);
  timer.pause(600);
  assert.equal(timer.elapsed(5000), 500);
  timer.resume(6000);
  assert.equal(timer.elapsed(6500), 1000);
});

test("optimized decisions match all 46,656 combinations of six boundary scores", async () => {
  const values = [0.1, 0.49, 0.5, 0.6, 0.85, 1];
  const count = values.length ** 6;
  let calls = 0;
  for (let k = 0; k < count; k++) {
    const scores = Array.from({ length: 6 }, (_, i) =>
      values[Math.floor(k / values.length ** i) % values.length]);
    const optimized = await predictViews(0, [() => 1, () => 2],
      i => { calls++; return scores[i]; },
      i => { calls++; return { score: scores[i + 3] }; }, options);
    const full = {
      falconsai: scores[0], falconsai_center: scores[1], falconsai_middle: scores[2],
      nudenet: Math.max(...scores.slice(3)),
    };
    assert.deepEqual(classify(optimized, options), classify(full, options));
  }
  assert.ok(calls < count * 6);
  console.log(`Simulated model calls: ${calls} of ${count * 6}`);
});

test("seek waits for a new frame and releases both snapshots", async () => {
  const { captureFrame } = await import("./media.js");
  const original = { VideoFrame: globalThis.VideoFrame, createImageBitmap: globalThis.createImageBitmap };
  const closed = [];
  const stamps = [750000, 1000000];
  try {
    globalThis.VideoFrame = class {
      constructor() { this.timestamp = stamps.shift(); }
      close() { closed.push(this.timestamp); }
    };
    globalThis.createImageBitmap = async frame => frame.timestamp;
    assert.equal(await captureFrame({ currentTime: 1, src: "test" }), 1000000);
    assert.deepEqual(closed, [750000, 1000000]);
  } finally {
    Object.assign(globalThis, original);
  }
});

import { duplicateIndex } from "./duplicates.js";
import { Backend } from "./backend.js";

test("duplicate detection checks content beyond the first chunk and preserves the first path", async () => {
  const lookup = duplicateIndex({ checkpoint: () => {}, stopped: () => false });
  const prefix = new Uint8Array(4 * 1024 * 1024);
  const a = new Blob([prefix, "a"]), b = new Blob([prefix, "b"]);
  (await lookup(a, "images")).remember("first.png");
  const different = await lookup(b, "images");
  assert.equal(different.original, undefined);
  different.remember("other.png");
  assert.equal((await lookup(new Blob([prefix, "a"]), "images")).original, "first.png");
  assert.equal((await lookup(b, "images")).original, "other.png");
  assert.equal((await lookup(a, "videos")).original, undefined);
});

test("CPU only, absent adapter and GPU initialization failure all use WASM", async () => {
  for (const [prefer, adapter] of [[false, {}], [true, null], [true, {info: {isFallbackAdapter: true}}], [true, {}]]) {
    const loads = [];
    const engine = new Backend(provider => {
      loads.push(provider);
      if (provider === "webgpu") throw Error("unsupported operation");
    }, () => {});
    await engine.start(prefer, { requestAdapter: () => adapter });
    assert.equal(engine.gpu, false);
    assert.deepEqual(loads, prefer && adapter && !adapter.info?.isFallbackAdapter ? ["webgpu", "wasm"] : ["wasm"]);
  }
});

test("device loss retries the same prediction once on CPU", async () => {
  const loads = [];
  const engine = new Backend(provider => loads.push(provider), () => {});
  await engine.start(true, { requestAdapter: () => ({}) });
  assert.equal(engine.gpu, true);
  let attempts = 0;
  const result = await engine.run(() => {
    attempts++;
    if (engine.gpu) throw Error("device lost");
    return 17;
  });
  assert.equal(result, 17);
  assert.equal(attempts, 2);
  assert.deepEqual(loads, ["webgpu", "wasm"]);
  await assert.rejects(engine.run(() => { throw Error("CPU failed"); }), /CPU failed/);
});

import { allowedPath, matchesFilter } from "./scanner.js";

test("exclusions distinguish directory boundaries and anchored subpaths", () => {
  const skip = ["cache", "work/private"];
  assert.equal(allowedPath("root/other/Cache/a.jpg", skip), false);
  assert.equal(allowedPath("root/work/private/sub/a.jpg", skip), false);
  assert.equal(allowedPath("root/work/private2/a.jpg", skip), true);
  assert.equal(allowedPath("root/x/work/private/a.jpg", skip), true);
});
test("score filters combine both model minima with a case-insensitive path", () => {
  const row = {relative_path:"Trip/photo.jpg", falconsai_nsfw:.61, nudenet_score:.5};
  assert.ok(matchesFilter(row, "trip", 61, 50));
  assert.ok(!matchesFilter(row, "trip", 61, 51));
  assert.ok(!matchesFilter(row, "other", 0, 0));
});

test("dropped folders read every batch and retain nested paths", async () => {
  const { droppedFiles } = await import("./files.js");
  function directory(batches) {
    return {isDirectory:true, createReader:() => ({readEntries:ok => ok(batches.shift() || [])})};
  }
  const file = (name, fullPath) => ({name, fullPath, file:ok => ok({name})});
  const folder = directory([[file("a.jpg","/root/a.jpg")],
    [directory([[file("b.mp4","/root/sub/b.mp4"), file("skip.txt","/root/sub/skip.txt")]])]]);
  const rows = await droppedFiles({items:[{kind:"file",webkitGetAsEntry:() => folder}]});
  assert.deepEqual(rows.map(row => row.path), ["root/a.jpg","root/sub/b.mp4"]);
  assert.equal((await rows[1].getFile()).name, "b.mp4");
});

test("reused file count never counts a duplicate as a second cache hit", () => {
  const index = resultIndex();
  index.add({classification:"NSFW", cached:true});
  index.add({classification:"NSFW", cached:true, duplicate_of:"a.jpg"});
  index.add({classification:"Normal"});
  assert.equal(index.cached, 1);
  assert.equal(index.cached + index.groups.Duplicates.length, 2);
});

test("repeat inference requires identical model pixels, dimensions and view", async () => {
  const { inferOnce } = await import("./scanner.js");
  const cache = new Map();
  let calls = 0;
  const infer = () => ++calls;
  const input = { pixels:new Uint8ClampedArray(128), w:8, h:4 };
  assert.equal(await inferOnce(cache,"f0",input,infer),1);
  assert.equal(await inferOnce(cache,"f0",structuredClone(input),infer),1);
  const changed = structuredClone(input);
  changed.pixels[126] = 1;
  assert.equal(await inferOnce(cache,"f0",changed,infer),2);
  assert.equal(await inferOnce(cache,"n0",changed,infer),3);
  assert.equal(await inferOnce(cache,"n0",{ ...changed, h:3 },infer),4);
  cache.clear();
  assert.equal(await inferOnce(cache,"f0",changed,infer),5);
  assert.equal(await inferOnce(null,"f0",changed,infer),6);
});
