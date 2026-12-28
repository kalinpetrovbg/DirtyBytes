import { waitVideo, captureFrame } from "./media.js";
import { openPreview } from "./preview.js";

async function thumbnail(row, canvas) {
  const video = row.media === "videos";
  const media = document.createElement(video ? "video" : "img");
  const url = URL.createObjectURL(row.file);
  let frame;
  try {
    if (video) {
      media.muted = true;
      await waitVideo(media, "loadeddata", () => { media.src = url; });
      if (row.detected_seconds > 0)
        await waitVideo(media, "seeked", () => { media.currentTime = row.detected_seconds; });
      frame = await captureFrame(media);
    } else {
      media.src = url;
      await media.decode();
    }
    const source = frame || media;
    const w = frame?.width ?? media.naturalWidth;
    const h = frame?.height ?? media.naturalHeight;
    const scale = Math.max(canvas.width / w, canvas.height / h);
    const ctx = canvas.getContext("2d");
    ctx.filter = "blur(5px)";
    ctx.drawImage(source, (canvas.width-w*scale)/2, (canvas.height-h*scale)/2, w*scale, h*scale);
  } finally {
    frame?.close();
    media.removeAttribute("src");
    if (video) media.load();
    URL.revokeObjectURL(url);
  }
}

// A fixed, tiny backing canvas prevents the original from flashing while loading.
export async function fillGallery(cards) {
  for (const [cell, row] of cards) {
    if (!cell.isConnected) break;
    const button = document.createElement("button");
    button.className = "thumb";
    button.setAttribute("aria-label", "Preview " + row.relative_path);
    button.onclick = () => openPreview(row);
    const canvas = document.createElement("canvas");
    canvas.width = 64;
    canvas.height = 40;
    button.append(canvas);
    cell.prepend(button);
    try {
      await thumbnail(row, canvas);
    } catch {
      button.textContent = "Preview unavailable";
    }
  }
}
