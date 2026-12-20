<img src="web/dirtybytes.svg" alt="DirtyBytes logo" width="120" />

# DirtyBytes — Local image and video scanner

DirtyBytes detects nudity and sexually explicit content in **both images and videos**, using Falconsai and NudeNet. The two AI models run locally on your device. The browser application and the Windows desktop application never need to upload your media for analysis.

## Web application

[Open DirtyBytes in your browser](https://kalinpetrovbg.github.io/DirtyBytes/)

- Scan **images, videos, or both** in a single session. Images are selected by default. Choose a folder to scan its supported media, including all subfolders. In Chrome and Edge, the directory picker requests read-only access. Other browsers may display an upload permission prompt for folder selection; the files are processed locally.
- Both AI models run in the browser using ONNX Runtime Web. DirtyBytes automatically uses up to four CPU threads when supported, with a single-thread fallback. The first run downloads approximately 356 MB of models; browser caching may speed up subsequent runs.
- Images are classified as `NSFW`, `Review`, or `Normal`. Videos are checked at the start, every three seconds, and near the end. A video is flagged as `NSFW` when both models confirm a sampled frame.
- Adjust the detection thresholds and optionally limit the number of files to scan. The elapsed-time counter displays scan duration, including model preparation.
- Select a result card to filter the live results table by category, or select Processed to show all results. Export a CSV report, download flagged files individually, or copy flagged originals to a selected folder in browsers supporting the File System Access API.

Use a current version of Chrome or Edge for the best folder-access experience. Image and video decoding depends on the browser and operating system. Files that cannot be decoded appear as errors in the report. The browser version uses CPU WebAssembly, requires enough memory to load both models, and retains image scores for the current folder selection. The desktop edition supports additional codecs, DirectML GPU acceleration, and persistent scan resumption.

## Windows desktop application

Standalone application for Windows 10/11 (x64). It processes images and video frames locally with Falconsai and NudeNet. An internet connection is needed for the initial download of dependencies and models. The models occupy approximately 356 MB in total.

### Getting started

1. Download the [repository ZIP](https://github.com/kalinpetrovbg/DirtyBytes/archive/refs/heads/main.zip), extract it, and open `Start Scanner.cmd`. On first launch, the script runs setup automatically. Python 3.14 x64 with the Python Launcher and Tcl/Tk is required. If you move the application, copy its entire directory.
2. Select your source image or video folder, or enter the letter of an external drive, such as `E:\`. Select an output folder, such as `D:\Photo Scan`. It can also be a subfolder of the scanned drive, such as `E:\Photo Scan`. The scanner skips the output folder during traversal.
3. For an image test, enter a file limit of `500` and enable report-only mode. The limit selects the first files encountered during traversal. For a representative sample, prepare a separate folder containing photos from different parts of your archive.
4. Start or resume the scan, then open the results. The report is saved as `_scanner\results.csv`. If Excel displays everything in a single column, import the CSV as UTF-8 with a semicolon delimiter.
5. To copy flagged images, disable report-only mode. Clear the limit to scan the entire archive. Reusing the same source and output folders lets DirtyBytes reuse scores from the test scan.

### Video scanning

Select Videos as the file type, choose the source and output folders, and start the video scan. DirtyBytes recursively scans video files, checking the first frame, a frame every three seconds, and the final frame if it falls between samples. If both models confirm a frame, it copies the entire original video into the selected folder while preserving the original subfolder structure.

Only copies of confirmed videos are stored in this mode. When run again, the scanner starts video traversal from the beginning and recognizes existing identical copies. Supported formats are MP4, MOV, M4V, 3GP, 3G2, MKV, WebM, AVI, MPG, MPEG, TS, M2TS, MTS, WMV, FLV, OGV and VOB.

### Image results and resumption

- `NSFW\` contains copies when both models agree. `Review\` contains copies with consistent Falconsai scores on the original and cropped views, or a very high NudeNet score alone. Subfolders preserve the archive structure. Different files with the same name receive a suffix such as `(2)`.
- The CSV records each category, the `reason` for classification, model scores, copy status, and errors. `Normal` indicates insufficient evidence to flag a file at the chosen thresholds. Examine both false positives and missed detections when tuning thresholds.
- Stop finishes the current image and writes a partial report to `_scanner\results-partial.csv`. Reconnect the drive if it was removed and select the same source and output folders. When Windows identifies the same volume, changing the drive letter preserves access to the existing scores.
- Changing thresholds recalculates categories from saved scores. The first scan after an analysis update generates scores for the new version. Existing copies remain on disk. Choose a new output folder to create a separate set of copies under the updated rules.
- Supported formats include JPEG, PNG, WebP, BMP, TIFF, GIF, HEIC/HEIF and AVIF. For animated and multipage files, the default frame opened by the decoder is analyzed. When a file is flagged, the entire original file is copied. Unreadable images are recorded in the report. Symbolic links and Windows reparse points, including cloud placeholders, are skipped.

### Thresholds and device selection

The default high threshold is 0.85, the Falconsai review threshold is 0.50, and the NudeNet threshold is 0.60. For `NSFW`, the original frame must exceed the Falconsai review threshold and at least one view must exceed the NudeNet threshold. NudeNet examines the whole image and two closer views for selected classes of exposed nudity. The high threshold is used when a single model signals `Review`. The model scores measure different things.

Automatic device selection uses DirectML if a compatible graphics card is available and CPU otherwise. CPU and GPU (DirectML) may also be selected explicitly. Performance depends on your device, image sizes, and disk speed.

### Command line

```powershell
Set-Location C:\Python\DirtyBytes
py -3.14 -I scan.py --cli 'E:\Photos' 'D:\Photo Scan' --report-only --limit 500
py -3.14 -I scan.py --cli 'E:\Photos' 'D:\Photo Scan' --device auto
py -3.14 -I scan.py --cli 'E:\Videos' 'D:\Video Scan' --media videos
py -3.14 -I test_scanner.py -v
```

## Web development and deployment

The browser application lives in `web/`. Install its pinned dependencies, build the static site, and serve it locally:

```powershell
npm ci --prefix web
node web/build.mjs
py -m http.server 8000 --directory web/dist
```

Open `http://localhost:8000`. GitHub Actions builds and publishes the same static files to GitHub Pages when changes are pushed to `main`.

## Models and runtimes

[Falconsai](https://huggingface.co/Falconsai/nsfw_image_detection), [Falconsai ONNX model](https://huggingface.co/onnx-community/nsfw_image_detection-ONNX), [NudeNet](https://github.com/notAI-tech/NudeNet/tree/v3), [ONNX Runtime Web](https://onnxruntime.ai/docs/get-started/with-javascript/web.html), [ONNX Runtime DirectML](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html).
