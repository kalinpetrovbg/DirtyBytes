import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from config import THRESHOLDS
from preferences import Preferences, set_theme
from review import Review, clock
from scanner_engine import ScanOptions, run_scan, safe_key
from dataclasses import replace
from video_runtime import VIDEO_INTERVALS

DEVICES = {"Automatic": "auto", "CPU": "cpu", "GPU (DirectML)": "gpu"}
MODES = {f"{name.title()} · {seconds} s": name for name, seconds in VIDEO_INTERVALS.items()}
MEDIA = {"Images": "photos", "Videos": "videos"}


class ScanControl:
    """The worker waits at file and frame boundaries. Stop always releases it."""

    def __init__(self):
        self.stopped = threading.Event()
        self.running = threading.Event()
        self.running.set()
        self.start = time.monotonic()
        self.paused_at = None

    def is_set(self):
        self.running.wait()
        return self.stopped.is_set()

    def pause(self):
        self.paused_at = time.monotonic()
        self.running.clear()

    def resume(self):
        if self.paused_at is not None:
            self.start += time.monotonic() - self.paused_at
            self.paused_at = None
        self.running.set()

    def set(self):
        self.stopped.set()
        self.resume()

    def elapsed(self):
        end = self.paused_at if self.paused_at is not None else time.monotonic()
        return end - self.start


class Desktop:
    def __init__(self, window):
        self.window = window
        self.events = queue.SimpleQueue()
        self.stop = None
        self.closing = False
        self.result_directory = None
        self.dropped = None
        self.source = tk.StringVar()
        self.source.trace_add("write", self.reset_drop)
        self.output = tk.StringVar()
        self.media = tk.StringVar(value="Images")
        self.video_mode = tk.StringVar(value=next(k for k, v in MODES.items() if v == "balanced"))
        self.device = tk.StringVar(value="Automatic")
        self.limit = tk.StringVar()
        self.high = tk.StringVar(value=f"{THRESHOLDS['high']:.2f}")
        self.review = tk.StringVar(value=f"{THRESHOLDS['review']:.2f}")
        self.nude = tk.StringVar(value=f"{THRESHOLDS['nude']:.2f}")
        self.report_only = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Choose a source and output folder.")
        self.inputs = []

        window.title("DirtyBytes v1.7 · Local image and video scanner")
        self.prefs = Preferences()
        self.retry = None
        self.threads = tk.StringVar(value="Auto")
        self.exclude = tk.StringVar()
        self.settings = ("threads", "exclude", "high", "review", "nude", "media", "video_mode", "device", "limit", "report_only")
        for key in self.settings:
            if key in self.prefs.settings:
                getattr(self, key).set(self.prefs.settings[key])
        set_theme(window, self.prefs.dark)
        self.safe = set()
        window.minsize(680, 480)
        window.columnconfigure(0, weight=1)
        window.protocol("WM_DELETE_WINDOW", self.close)
        main = ttk.Frame(window, padding=20)
        main.grid(sticky="nsew")
        main.columnconfigure(0, weight=1)
        ttk.Label(main, text="Local image and video scanner", font=("Segoe UI", 20, "bold")).grid(sticky="w")
        ttk.Label(main, text="Detect nudity and sexual content with Falconsai and NudeNet.").grid(
            sticky="w", pady=(2, 16),
        )
        folders = ttk.Frame(main)
        folders.grid(sticky="ew")
        folders.columnconfigure(1, weight=1)
        self.folder_field(folders, 0, "Source", self.source)
        self.drop_hint = ttk.Label(folders, text="Drop files or folders here, or choose a source above.")
        self.drop_hint.grid(row=5, column=1, sticky="w")
        if hasattr(window, "drop_target_register"):
            window.drop_target_register("DND_Files")
            window.dnd_bind("<<Drop>>", self.drop)
        self.folder_field(folders, 1, "Output folder", self.output)
        ttk.Label(folders, text="Media type").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        media_picker = ttk.Combobox(folders, textvariable=self.media, values=tuple(MEDIA), state="readonly", width=15)
        media_picker.grid(row=2, column=1, sticky="w", pady=4)
        media_picker.bind("<<ComboboxSelected>>", self.on_media_changed)
        self.inputs.append(media_picker)

        self.sampling = ttk.Combobox(folders, textvariable=self.video_mode,
                                     values=tuple(MODES), state="readonly", width=15)
        self.sampling.grid(row=2, column=1, sticky="w", padx=(190, 0))
        self.on_media_changed(None)
        self.inputs.append(self.sampling)
        ttk.Label(folders, text="Exclude folders").grid(row=3, column=0, sticky="w")
        excluded = ttk.Entry(folders, textvariable=self.exclude)
        excluded.grid(row=3, column=1, sticky="ew", pady=4)
        self.inputs.append(excluded)
        ttk.Label(folders, text="Comma-separated names or relative paths, e.g. Cache, Work/Private").grid(
            row=4, column=1, sticky="w")
        settings = ttk.LabelFrame(main, text="Settings", padding=(10, 8))
        settings.grid(sticky="ew", pady=(12, 8))
        fields = (
            ("Device", self.device),
            ("CPU threads", self.threads),
            ("File limit", self.limit),
            ("High threshold", self.high),
            ("Review threshold", self.review),
            ("NudeNet threshold", self.nude),
        )
        for column, (label, value) in enumerate(fields):
            ttk.Label(settings, text=label).grid(row=0, column=column, sticky="w", padx=(0, 8))
            if value is self.threads:
                entry = ttk.Combobox(settings, textvariable=value, values=("Auto", 1, 2, 3, 4, 5, 6), state="readonly", width=9)
            elif value is self.device:
                entry = ttk.Combobox(settings, textvariable=value, values=tuple(DEVICES), state="readonly", width=15)
            else:
                entry = ttk.Entry(settings, textvariable=value, width=12)
            entry.grid(row=1, column=column, sticky="ew", padx=(0, 8), pady=(4, 6))
            settings.columnconfigure(column, weight=1)
            self.inputs.append(entry)
        ttk.Label(settings, text="Leave the file limit blank to scan the entire archive.").grid(
            row=2, column=0, columnspan=5, sticky="w",
        )
        self.preview = ttk.Checkbutton(main, text="CSV report only (no copying)", variable=self.report_only)
        self.preview.grid(sticky="w", pady=(0, 10))
        self.inputs.append(self.preview)

        self.progress = ttk.Progressbar(main, mode="determinate")
        self.progress.grid(sticky="ew", pady=(4, 6))
        ttk.Label(main, textvariable=self.status, wraplength=630, justify="left").grid(sticky="w", pady=(0, 12))
        self.metrics = ttk.Label(main, text="— files/s   •   Remaining —")
        self.metrics.grid(sticky="w", pady=(0, 8))
        actions = ttk.Frame(main)
        actions.grid(sticky="w")
        self.start_button = ttk.Button(actions, text="Scan / Resume", command=self.start)
        self.start_button.pack(side="left")
        self.pause_button = ttk.Button(actions, text="Pause", command=self.pause, state="disabled")
        self.pause_button.pack(side="left", padx=(8, 0))
        self.stop_button = ttk.Button(actions, text="Stop", command=self.cancel, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.output_button = ttk.Button(actions, text="Open results", command=self.open_results, state="disabled")
        self.output_button.pack(side="left")
        self.flagged = []
        tools = ttk.Frame(main)
        tools.grid(sticky="w", pady=8)
        self.dark = tk.BooleanVar(value=self.prefs.dark)
        ttk.Checkbutton(tools, text="Dark mode", variable=self.dark, command=self.theme).pack(side="left")
        ttk.Button(tools, text="History", command=lambda: self.prefs.show(window)).pack(side="left", padx=12)
        self.review_button = ttk.Button(actions, text="Review flagged", state="disabled",
                                        command=lambda: Review(window, self.flagged, self.safe, self.prefs))
        self.retry_button = ttk.Button(tools, text="Retry errors", state="disabled", command=self.retry_errors)
        self.retry_button.pack(side="left")
        self.html_button = ttk.Button(tools, text="HTML report", state="disabled", command=lambda: os.startfile(self.html))
        self.html_button.pack(side="left", padx=8)
        self.review_button.pack(side="left", padx=8)
        window.after(100, self.poll)

    def theme(self):
        self.prefs.dark = self.dark.get()
        set_theme(self.window, self.prefs.dark)
        self.prefs.save()

    def on_media_changed(self, _):
        if MEDIA[self.media.get()] == "videos":
            self.sampling.grid()
        else:
            self.sampling.grid_remove()

    def folder_field(self, parent, row, label, value):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        entry = ttk.Entry(parent, textvariable=value)
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        button = ttk.Button(parent, text="Choose…", command=lambda: self.choose_folder(value))
        button.grid(row=row, column=2, padx=(8, 0), pady=4)
        self.inputs.extend((entry, button))

    def choose_folder(self, value):
        initial = Path(value.get()) if value.get() else Path.home()
        selected = filedialog.askdirectory(initialdir=initial if initial.is_dir() else initial.parent, parent=self.window)
        if selected:
            value.set(str(Path(selected)))
            if value is self.source and not self.output.get():
                source = Path(selected)
                suggested = source.parent / f"{source.name} - Photo Scan" if source.name else source / "Photo Scan"
                self.output.set(str(suggested))

    def reset_drop(self, *_):
        self.dropped = None
        self.drop_hint.configure(text="Drop files or folders here, or choose a source above.")

    def drop(self, event):
        if self.stop is not None or self.window.grab_current():
            return "refuse_drop"
        try:
            paths = [Path(p) for p in self.window.tk.splitlist(event.data)]
            if not paths or any(not p.is_absolute() or p.is_symlink() or p.is_junction() for p in paths):
                raise ValueError("Drop local files or folders from one drive.")
            root = Path(os.path.commonpath([p if p.is_dir() else p.parent for p in paths]))
            chosen = frozenset(p.relative_to(root) for p in paths)
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not select files", str(error), parent=self.window)
            return "refuse_drop"
        self.source.set(str(root))
        self.dropped = chosen
        self.drop_hint.configure(text=f"{len(chosen)} dropped items only · Choose a folder to clear selection")
        if not self.output.get():
            self.output.set(str(root.parent / (root.name + " - Photo Scan")))
        return "copy"

    def save_settings(self):
        self.prefs.settings = {key: getattr(self, key).get() for key in self.settings}
        self.prefs.save()

    def retry_errors(self):
        if self.retry:
            self.begin(replace(self.retry, safe_keys=frozenset(self.prefs.safe)))

    def start(self):
        try:
            source, output = self.source.get().strip().strip('"'), self.output.get().strip().strip('"')
            if not (source and output):
                raise ValueError("Choose a source and output folder.")
            if not Path(source).is_absolute() or not Path(output).is_absolute():
                raise ValueError("Enter absolute folder paths, including the drive letter.")
            media = MEDIA[self.media.get()]
            options = ScanOptions(
                source=Path(source), dropped=self.dropped,
                threads=0 if self.threads.get() == "Auto" else int(self.threads.get()),
                safe_keys=frozenset(self.prefs.safe),
                exclude=tuple(self.exclude.get().split(",")),
                output=Path(output),
                high=float(self.high.get().replace(",", ".")),
                review=float(self.review.get().replace(",", ".")),
                nude=float(self.nude.get().replace(",", ".")),
                limit=int(self.limit.get()) if self.limit.get().strip() else None,
                report_only=self.report_only.get(),
                video_mode=MODES[self.video_mode.get()],
                device=DEVICES[self.device.get()],
                media=media,
            )
            options.validate()
        except ValueError as error:
            messagebox.showerror("Check settings", str(error), parent=self.window)
            return
        self.save_settings()
        self.begin(options)

    def begin(self, options):
        self.html_button.configure(state="disabled")
        self.current = options
        self.safe = set()
        self.stop = ScanControl()
        self.flagged = []
        self.result_directory = None
        self.metrics.configure(text="— files/s   •   Remaining —")
        self.progress.configure(value=0, maximum=1)
        self.status.set("Preparing…")
        self.set_busy(True)
        threading.Thread(target=self.worker, args=(options,), name="photo-scan").start()

    def set_busy(self, busy):
        for item in self.inputs:
            item.state(["disabled" if busy else "!disabled"])
        self.retry_button.configure(state="normal" if self.retry and not busy else "disabled")
        self.pause_button.configure(text="Pause", state="normal" if busy else "disabled")
        self.review_button.configure(state="normal" if self.flagged and not busy else "disabled")
        self.start_button.state(["disabled" if busy else "!disabled"])
        self.stop_button.state(["!disabled" if busy else "disabled"])
        self.output_button.state(["!disabled" if self.result_directory and not busy else "disabled"])

    def worker(self, options):
        try:
            summary = run_scan(options, self.stop, lambda *status: self.events.put(("progress", status)),
                               on_flag=lambda *item: self.flagged.append(item))
        except Exception as error:
            self.events.put(("error", str(error)))
        else:
            self.events.put(("finished", summary))

    def pause(self):
        if self.stop.paused_at is None:
            self.stop.pause()
            self.pause_button.configure(text="Resume")
        else:
            self.stop.resume()
            self.pause_button.configure(text="Pause")

    def cancel(self):
        if self.stop is not None:
            self.stop.set()
            self.pause_button.configure(state="disabled")
            self.stop_button.state(["disabled"])
            self.status.set("Stopping after the current frame…" if self.media.get() == "Videos"
                            else "Stopping after the current image…")

    def close(self):
        self.save_settings()
        if self.stop is None:
            self.window.destroy()
        else:
            self.closing = True
            self.cancel()

    def open_results(self):
        if self.result_directory:
            os.startfile(self.result_directory)

    def poll(self):
        while not self.events.empty():
            event, payload = self.events.get_nowait()
            if event == "progress":
                if self.stop is not None and self.stop.stopped.is_set():
                    continue
                message, done, total = payload
                self.progress.configure(value=done, maximum=max(1, total))
                if total:
                    self.status.set(f"{done:,} / {total:,}  •  {message}")
                else:
                    self.status.set(message)
                continue
            if event == "finished":
                self.update_metrics(payload.processed, payload.found)
                self.safe = {i for i, (path, _, snapshot, *_) in enumerate(self.flagged)
                             if self.prefs.safe and safe_key(path, snapshot) in self.prefs.safe}
                if not payload.cancelled or self.current.retry is None:
                    self.retry = replace(self.current, retry=frozenset(payload.failed), limit=None) if payload.failed else None
                self.prefs.record(payload, clock(self.stop.elapsed())[:-4])
            self.stop = None
            if self.closing:
                self.window.destroy()
                return
            if event == "error":
                self.status.set("Scan interrupted. Saved scores remain available.")
                messagebox.showerror("Scan error", payload, parent=self.window)
            else:
                self.result_directory = payload.output
                self.html = payload.html
                if self.html:
                    self.html_button.configure(state="normal")
                self.status.set(summary_text(payload))
            self.set_busy(False)
        if self.stop:
            self.update_metrics(int(self.progress["value"]), int(self.progress["maximum"]))
        self.window.after(100, self.poll)

    def update_metrics(self, done, total):
        elapsed = self.stop.elapsed()
        rate = done / max(elapsed, 0.001)
        eta = clock(round((total - done) / rate))[:-4] if rate and not self.stop.stopped.is_set() else "—"
        paused = "Paused   •   " if self.stop.paused_at is not None else ""
        self.metrics.configure(text=f"{paused}Elapsed {clock(elapsed)[:-4]}   •   {rate:.2f} files/s   •   Remaining {eta}")


def summary_text(summary):
    action = "Stopped" if summary.cancelled else "Complete"
    reused = summary.cached + summary.duplicates
    action += f"  •  AI skipped for {reused:,} files"
    if summary.html_error:
        action += f"  •  HTML failed: {summary.html_error}"
    errors = summary.counts["Error"] + summary.counts["FolderError"] + summary.copies["copy_error"]
    if summary.media == "videos":
        return (
            f"{action}  •  {summary.processed:,} / {summary.found:,} videos  •  "
            f"{summary.cached:,} cached  •  {summary.duplicates:,} duplicates\nNSFW {summary.counts['NSFW']:,}  •  "
            f"Review {summary.counts['Review']:,}  •  Copied {summary.copies['copied']:,}  •  Errors {errors:,}"
        )
    return (
        f"{action}  •  {summary.processed:,} / {summary.found:,} images  •  "
        f"{summary.cached:,} cached  •  {summary.duplicates:,} duplicates\n"
        f"NSFW {summary.counts['NSFW']:,}  •  Review {summary.counts['Review']:,}  •  "
        f"Copied {summary.copies['copied']:,}  •  Errors {errors:,}  •  "
        f"Skipped linked folders {summary.skipped_links:,}"
    )


def launch():
    from tkinterdnd2 import TkinterDnD
    root = TkinterDnD.Tk()
    Desktop(root)
    root.mainloop()
