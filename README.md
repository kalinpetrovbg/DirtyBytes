<img src="web/dirtybytes.svg" alt="DirtyBytes logo" width="120" />

# DirtyBytes v1.7.1 — Local image and video scanner

DirtyBytes detects nudity and sexually explicit content in **both images and videos**, using Falconsai and NudeNet. The two AI models run locally on your device. The browser application and the Windows desktop application never need to upload your media for analysis.

## Faster video and GIF scans in v1.7.1

The regular 1, 3 and 10 second intervals, scene threshold and early exit on confirmation are unchanged. Scheduled frames bypass redundant scene comparisons. Windows compares consecutive decoded RGB samples at scanner resolution. The browser checks the exact pixels and dimensions prepared for each model and crop, retaining at most one input per view during that file. Identical inputs reuse the previous score. Similar images still require inference. Frame reuse is separate from the file-level **AI skipped** counter.

In a local CPU check with both ONNX models, two synthetic 12-second MPEG-4 clips (640×360, 24 fps) each had 13 Deep samples. Median decoding plus inference time over five alternating runs with three inference threads, excluding startup and I/O for reports:

| Clip | v1.7 | v1.7.1 | Samples evaluated by AI |
|---|---:|---:|---:|
| Static graphic | 3.024 s | 0.815 s | 13 → 3 |
| Moving graphic | 2.506 s | 2.382 s | 13 → 13 |

These measurements use the Python video pipeline on a Linux CPU. Compression can introduce differences even in static scenes. Small differences in timing for moving content can be run-to-run variation.

## Browsing results in v1.7

- Drop files or folders onto the window, select the appropriate media type and start the scan. Windows accepts Explorer selections on one drive and uses the common source folder. Choosing or editing the source clears that selection. In browsers without directory drop support, use **Choose folder**. Exclusions and limits still apply.
- Select **Blurred gallery** after scanning. Web displays 24 entries per page and Windows **Review flagged** displays 12. Select a thumbnail to open a covered preview, then use **Reveal**. Thumbnails are generated locally on demand. Sort by Falconsai or NudeNet score, size or modification time. Sorting keeps the original scan order available.
- **AI skipped** counts files that reused a previous result. Each file contributes at most once, even if a duplicate also has cached scores. This counts whole file analyses, not frames, model calls or estimated time savings.
- Select **HTML** in Web to export all results including current Safe decisions. Windows writes a matching HTML report beside each CSV in `_scanner` at scan time. Open **HTML report** to view it. The standalone report supports search, category filtering, sorting and pagination offline. Reports include paths, scores and metadata. Treat them as private. No media or thumbnails are embedded.

## Local settings and review

- Both interfaces remember media type, thresholds, exclusions, sampling, device, CPU threads and file limit. Windows also remembers report-only mode. Check the settings before starting a scan. Folder access must be granted again. Windows preferences live in `%LOCALAPPDATA%/DirtyBytes/preferences.json`. The browser uses local storage. CLI scans use explicit arguments independently of GUI preferences.
- **CPU threads** limits ONNX inference to 1–6 threads on Windows (CLI `--threads`) or 1–4 in supported browsers. Auto uses the available hardware up to those limits. Video decoding and GPU execution have separate resource needs.
- **Retry errors** processes failed files only. The browser keeps successful rows and retries failed entries matching the current selection. Reselect a folder if the browser holds stale files. Windows reuses the previous scan settings, including automatic copying if enabled, and writes a separate `results-retry.csv` or `videos-retry.csv`. This includes failed automatic copies. For unreadable directories, restore access and start a regular scan.
- **Copy selected** runs in the background. Keep the Windows review window open until copying finishes.

- Switch between light and dark mode. Each app keeps its own theme and up to 30 scan summaries locally. History contains dates, durations, status and counts without filenames or previews. **Clear history** removes these summaries. Reports and resume data are stored separately.
- Exclude folders before applying the file limit. Enter comma-separated names or paths relative to the selected root, such as `Private, Work/Archive`. A folder name matches at any depth. Matching ignores case. The Windows CLI accepts repeated `--exclude` options.
- Filter by path and minimum scores for either model. Use **Mark as safe** to omit a false positive from subsequent copies, including future GUI scans. Undo the decision in review. Each app stores a local hash of the path, file size and modification time. No additional media reads are required. A replacement with identical metadata can inherit a decision. Browsers only expose paths starting at the chosen folder name, so distinct roots with identical names can also match. The original model scores and scan history remain unchanged. Both CSVs include `marked_safe`. The desktop CSV records the state at scan time, before manual review.
- Use the checkboxes in supported browsers or Ctrl/Shift in **Review flagged** on Windows, then choose **Copy selected**. On Windows, enable report-only mode before scanning to review files before copying. Marking a file safe never removes a copy already made.

## Exact duplicates

The browser and Windows scanner reuse the first successful result for byte-identical files in the same scan. Each file keeps its own path, category, preview and copy behavior. **Duplicates** in the web filter shows the extra copies. The CSV column `duplicate_of` identifies the first file. Originals are never deleted or moved.

The scanner compares sizes within each decoding group (still images, GIFs or videos) before reading matching candidates in 4 MiB blocks. Desktop uses SHA-256 and the browser chains SHA-256 over successive blocks. Fingerprints stay in memory for one scan. This adds disk reads for equal-sized files. Resized, edited and re-encoded media are treated as separate files.

## Reviewing a scan

- Use **Pause** and **Resume** between files or frames. Work already in progress may finish first. The timer excludes pauses. Speed is the average number of processed files per active second, including setup and cached results. Remaining time is estimated after the first completed file and can vary with video length.
- In the browser, choose **Preview** on a flagged row. On Windows, select **Review flagged** after scanning, then choose a file. The preview starts blurred. Use **Reveal** to inspect the file, **Hide** to blur it again, and Escape to close. Previews use local originals. No thumbnails are saved.
- The displayed reason explains the classification. Video previews open paused at the selected sample. Use the player controls to start playback. Desktop playback is muted. The CSV column `detected_seconds` records the first confirmed NSFW sample or the strongest Review sample when there was no confirmation. The time describes a sample, not the exact start of a scene.

## Web application

[Open DirtyBytes in your browser](https://kalinpetrovbg.github.io/DirtyBytes/)

- Scan **images, videos, or both** in a single session. Images are selected by default. Choose a folder to scan its supported media, including all subfolders. In Chrome and Edge, the directory picker requests read-only access. Other browsers may display an upload permission prompt for folder selection; the files are processed locally.
- Both AI models run in the browser using ONNX Runtime Web. **Auto** attempts WebGPU on a compatible adapter. If GPU initialization or prediction fails, the browser switches to WebAssembly on CPU and retries the current prediction. Select **CPU only** to avoid GPU use. The active backend appears in the scanner. CPU mode uses up to four threads with a single-thread fallback. The first run downloads approximately 356 MB of models; browser caching may speed up subsequent runs.
- Both images and videos can be `NSFW`, `Review`, or `Normal`. A single Review frame keeps the file in Review unless both models confirm the same frame. GIF frames are checked in sequence until confirmation. Browsers without GIF frame decoding report an error.
- Stop cancels model preparation. During inference it stops after the current prediction. The table updates in batches while scanning.
- Adjust the detection thresholds and optionally limit the number of files to scan. The elapsed-time counter displays scan duration, including model preparation.
- Select a result card to filter the live results table by category, or select Processed to show all results. Export a CSV report, download flagged files individually, or copy flagged originals to a selected folder in browsers supporting the File System Access API.

Use a current version of Chrome or Edge for the best folder-access experience. Image and video decoding depends on the browser and operating system. Files that cannot be decoded appear as errors in the report. The browser version requires enough memory to load both models, and retains image and video results for the current folder selection only. The desktop edition supports additional codecs, DirectML GPU acceleration, and persistent scan resumption.

## Windows desktop application

Standalone application for Windows 10/11 (x64). It processes images and video frames locally with Falconsai and NudeNet. For the portable edition, open the latest successful [Windows portable build](https://github.com/kalinpetrovbg/DirtyBytes/actions/workflows/portable.yml), sign in to GitHub and download the ZIP under **Artifacts**. Extract the whole archive and launch `DirtyBytes.exe`. Keep the accompanying `_internal` folder. The package includes Python and both models. GitHub expires build artifacts after its retention period.

Running from source requires an internet connection for the initial download of dependencies and models. The models occupy approximately 356 MB in total.

### Getting started

1. If using the portable app, skip to step 2. For source setup, download the [repository ZIP](https://github.com/kalinpetrovbg/DirtyBytes/archive/refs/heads/main.zip), extract it, and open `Start Scanner.cmd`. On first launch, the script runs setup automatically. Python 3.14 x64 with the Python Launcher and Tcl/Tk is required. If you move the application, copy its entire directory.
2. Select your source image or video folder, or enter the letter of an external drive, such as `E:\`. Select an output folder, such as `D:\Photo Scan`. It can also be a subfolder of the scanned drive, such as `E:\Photo Scan`. The scanner skips the output folder during traversal.
3. For an image test, enter a file limit of `500` and enable report-only mode. The limit selects the first files encountered during traversal. For a representative sample, prepare a separate folder containing photos from different parts of your archive.
4. Start or resume the scan, then open the results. The report is saved as `_scanner\results.csv`. If Excel displays everything in a single column, import the CSV as UTF-8 with a semicolon delimiter.
5. To copy flagged images, disable report-only mode. Clear the limit to scan the entire archive. Reusing the same source and output folders lets DirtyBytes reuse scores from the test scan.

### Video scanning

Both apps check the start and end of a clip and use the following sampling modes.

| Mode | Regular interval | Extra frames at abrupt scene changes |
| --- | --- | --- |
| Quick | 10 seconds | No |
| Balanced (default) | 3 seconds | Yes |
| Deep | 1 second | Yes |

Scene detection compares small color previews of consecutive decoded frames on desktop and previews every 250 ms on the web. Large color changes trigger extra model checks. Sampling can still miss short or subtle changes. Deep takes longer. Analysis ends at the first confirmed NSFW frame.

Desktop saves video results in `_scanner/videos.csv` or `_scanner/videos-partial.csv` when stopped. Leave report-only enabled to avoid copying. With copying enabled, only confirmed videos are copied, preserving the original subfolders. Review videos remain listed in the report.

Use the same source and output to resume. Desktop caches completed videos and GIFs in SQLite. Changing the file size, modification time, models, thresholds or video mode invalidates the corresponding result. Interrupted files are checked again. The cache and CSV contain filenames and model scores. Keep the output folder private.

Supported formats are MP4, MOV, M4V, 3GP, 3G2, MKV, WebM, AVI, MPG, MPEG, TS, M2TS, MTS, WMV, FLV, OGV and VOB.

### Image results and resumption

- `NSFW\` contains copies when both models agree. `Review\` contains copies with consistent Falconsai scores on the original and cropped views, or a very high NudeNet score alone. Subfolders preserve the archive structure. Different files with the same name receive a suffix such as `(2)`.
- The CSV records each category, the `reason` for classification, model scores, copy status, and errors. `Normal` indicates insufficient evidence to flag a file at the chosen thresholds. Examine both false positives and missed detections when tuning thresholds.
- Stop finishes the current image and writes a partial report to `_scanner\results-partial.csv`. Reconnect the drive if it was removed and select the same source and output folders. When Windows identifies the same volume, changing the drive letter preserves access to the existing scores.
- Changing thresholds reuses complete still image scores and rescans files with partial scores, GIFs and videos. The first scan after an analysis update generates scores for the new version. Existing copies remain on disk. Choose a new output folder to create a separate set of copies under the updated rules.
- Supported formats include JPEG, PNG, WebP, BMP, TIFF, GIF, HEIC/HEIF and AVIF. GIFs are checked frame by frame until confirmed. Other animated and multipage formats use the default frame. When a file is flagged, the entire original file is copied. Unreadable images are recorded in the report. Symbolic links and Windows reparse points, including cloud placeholders, are skipped.

### Thresholds and device selection

The default high threshold is 0.85, the Falconsai review threshold is 0.50, and the NudeNet threshold is 0.60. For `NSFW`, the original frame must reach the Falconsai review threshold and at least one view must reach the NudeNet threshold. NudeNet examines the whole image and up to two closer views for selected classes of exposed nudity. The high threshold is used when a single model signals `Review`. The model scores measure different things.

Automatic device selection uses DirectML if a compatible graphics card is available and CPU otherwise. CPU and GPU (DirectML) may also be selected explicitly. Performance depends on your device, image sizes, and disk speed.

### Command line

```powershell
Set-Location C:\Python\DirtyBytes
py -3.14 -I scan.py --cli 'E:\Photos' 'D:\Photo Scan' --report-only --limit 500
py -3.14 -I scan.py --cli 'E:\Photos' 'D:\Photo Scan' --device auto
py -3.14 -I scan.py --cli 'E:\Videos' 'D:\Video Scan' --media videos --video-mode balanced --report-only
py -3.14 -I test_scanner.py -v
```

## Web development and deployment

The browser application lives in `web/`. Install its pinned dependencies, build the static site, and serve it locally:

```powershell
npm ci --prefix web
npm test --prefix web
node web/build.mjs
py -m http.server 8000 --directory web/dist
```

Open `http://localhost:8000`. GitHub Actions builds and publishes the same static files to GitHub Pages when changes are pushed to `main`.

## Shared settings and inference

Both clients read [web/config.json](web/config.json) for model URLs, sizes, hashes, class labels, extensions, thresholds, sampling intervals and ordered classification rules. Keep this file with the Windows application. Web modules separate file access, media decoding, results and preview from scan controls.

The scanner first evaluates both models on the full frame. It stops on joint confirmation and skips Falconsai crops that cannot affect the decision. Empty crop scores mean the model was not run on that view. With early confirmation the reported NudeNet score is the first confirming score, which may be lower than the maximum over every possible crop.

[Shared test cases](classification_cases.json) compare optimized decisions with full evaluation on both platforms. Run `python -m unittest -v test_scanner` on Windows and `npm test --prefix web` for JavaScript. After building, `python web/browser_test.py` exercises the browser UI with synthetic files, Playwright Chromium, Pillow and FFmpeg. These tests use deterministic scores and do not measure real model accuracy.

## Performance benchmark

After Windows setup, run `py -3.14 -I benchmark.py --rounds 3`. The benchmark verifies both models, warms them up, then times three modes in rotating order on eight generated PNGs, a six-second MP4 and copies of all nine files. It compares all six model calls per sampled frame, optimized inference, and optimized inference with exact duplicate detection. Each mode must produce the same classification reasons. The median includes decoding and duplicate checks where applicable. Setup, model loading, UI, database and file copying are excluded. Results depend on hardware, content and duplicate rate. The benchmark measures CPU throughput, not detection accuracy.

### Example CPU results

Linux on a virtualized Intel Xeon Platinum 8573C, ONNX Runtime 1.24.4, three rounds. The two verified ONNX models produced the same decisions for all 18 files in each mode.

| Mode | Frames analyzed | Median seconds | Files per second |
| --- | ---: | ---: | ---: |
| Six model calls per frame | 22 | 29.381 | 0.61 |
| Optimized inference | 22 | 13.079 | 1.38 |
| Optimized with duplicate detection | 11 | 6.416 | 2.81 |

Half the files were exact duplicates. The 2.04× speedup over optimized inference applies to this workload. Unique files have no duplicate inference to skip.

## Models and runtimes

[Falconsai](https://huggingface.co/Falconsai/nsfw_image_detection), [Falconsai ONNX model](https://huggingface.co/onnx-community/nsfw_image_detection-ONNX), [NudeNet](https://github.com/notAI-tech/NudeNet/tree/v3), [ONNX Runtime Web](https://onnxruntime.ai/docs/get-started/with-javascript/web.html), [ONNX Runtime DirectML](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html).
