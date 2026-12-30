import { strongest, intervals, sceneChanged } from "./scanner.js";
export function waitVideo(video, event, action) {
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
// A seek can finish before the compositor replaces its previous frame.
// Snapshot the decoded frame so the scene check and both models see identical pixels.
export async function captureFrame(video) {
  for (let attempt = 0; ; attempt++) {
    let frame;
    try {
      if (typeof VideoFrame === "undefined") return await createImageBitmap(video);
      frame = new VideoFrame(video);
      const age = video.currentTime - frame.timestamp / 1e6;
      // Low-rate sources can legitimately hold a frame longer than the scan step.
      if (age < 0.2 || attempt >= 4) return await createImageBitmap(frame);
    } catch (error) {
      if (attempt >= 10 || !video.src || video.error) throw error;
      if (attempt >= 4 && typeof VideoFrame !== "undefined") {
        try { return await createImageBitmap(video); } catch { /* still decoding */ }
      }
    } finally {
      frame?.close();
    }
    await new Promise(resolve => setTimeout(resolve, 16));
  }
}

export async function scanVideo(file, options, { checkpoint, predict, status, stopped }) {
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
      await checkpoint();
      if (stopped()) return null;
      if (Math.abs(video.currentTime - time) > 0.001)
        await waitVideo(video, "seeked", () => {
          video.currentTime = time;
        });
      await checkpoint();
      if (stopped()) return null;
      const bitmap = await captureFrame(video);
      if (options.sampling !== "quick") {
        context.drawImage(bitmap, 0, 0, 32, 18);
        const pixels = context.getImageData(0, 0, 32, 18).data;
        const due = time >= last || time % interval === 0;
        const skip = !due && !sceneChanged(previous, pixels);
        previous = pixels;
        if (skip) {
          bitmap.close();
          continue;
        }
      }
      status(
        `${file.name} · ${Math.round(time)}s / ${Math.round(video.duration)}s`,
      );
      const scores = await predict(bitmap);
      best = strongest(best, scores, options, time.toFixed(3) + "s");
      if (best.classification === "NSFW" || time >= last) break;
    }
    return stopped() ? null : best;
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}
export async function scanGif(file, options, { checkpoint, predict, stopped }) {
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
      await checkpoint();
      if (stopped()) return null;
      const { image } = await decoder.decode({ frameIndex: i });
      try {
        const scores = await predict(await createImageBitmap(image));
        best = strongest(best, scores, options, "frame_" + (i + 1));
      } finally {
        image.close();
      }
      if (best.classification === "NSFW") break;
    }
    return stopped() ? null : best;
  } finally {
    decoder.close();
  }
}
