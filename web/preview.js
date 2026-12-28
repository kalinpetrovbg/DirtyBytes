import { waitVideo, captureFrame } from "./media.js";
import { clock, explanation } from "./scanner.js";
const $ = id => document.getElementById(id);
const dialog = $("preview"), stage = $("stage");
let previewURL;
function clearPreview() {
  const video = stage.querySelector("video");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  stage.replaceChildren();
  stage.classList.add("covered");
  if (previewURL) URL.revokeObjectURL(previewURL);
  previewURL = null;
  $("reveal").onclick = null;
}
dialog.onclose = clearPreview;
$("closePreview").onclick = () => dialog.close();
export async function openPreview(row) {
  clearPreview();
  const video = row.media === "videos";
  const media = document.createElement(video ? "video" : "img");
  const url = previewURL = URL.createObjectURL(row.file);
  const reveal = $("reveal");
  $("previewName").textContent = row.file.name;
  $("previewInfo").textContent = [
    row.classification,
    video ? clock(row.detected_seconds, true) : "",
    explanation(row.reason),
  ].filter(Boolean).join(" · ");
  reveal.disabled = true;
  reveal.textContent = "Reveal";
  stage.textContent = "Loading preview…";
  dialog.showModal();
  try {
    if (video) {
      media.muted = true;
      media.playsInline = true;
      await waitVideo(media, "loadeddata", () => { media.src = url; });
      if (previewURL !== url) return;
      if (row.detected_seconds > 0)
        await waitVideo(media, "seeked", () => { media.currentTime = row.detected_seconds; });
      (await captureFrame(media)).close();
    } else {
      media.alt = row.file.name;
      media.src = url;
      await media.decode();
    }
    if (previewURL !== url || !dialog.open) return;
    stage.replaceChildren(media);
    reveal.disabled = false;
    reveal.onclick = () => {
      const covered = stage.classList.toggle("covered");
      if (video) {
        media.controls = !covered;
        if (covered) media.pause();
      }
      reveal.textContent = covered ? "Reveal" : "Hide";
    };
  } catch {
    if (previewURL === url) stage.textContent = "Preview unavailable. Check the original file.";
  }
}
