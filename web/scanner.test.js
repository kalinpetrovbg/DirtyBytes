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
