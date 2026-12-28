import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from scanner_engine import ScanOptions, run_scan
from video_runtime import VIDEO_INTERVALS

DEVICES = {"Automatic": "auto", "CPU": "cpu", "GPU (DirectML)": "gpu"}
MODES = {f"{name.title()} · {seconds} s": name for name, seconds in VIDEO_INTERVALS.items()}
MEDIA = {"Images": "photos", "Videos": "videos"}


class Desktop:
    def __init__(self, window):
        self.window = window
        self.events = queue.SimpleQueue()
        self.stop = None
        self.closing = False
        self.result_directory = None
        self.source = tk.StringVar()
        self.output = tk.StringVar()
        self.media = tk.StringVar(value="Images")
        self.video_mode = tk.StringVar(value="Balanced · 3 s")
        self.device = tk.StringVar(value="Automatic")
        self.limit = tk.StringVar()
        self.high = tk.StringVar(value="0,85")
        self.review = tk.StringVar(value="0,50")
        self.nude = tk.StringVar(value="0,60")
        self.report_only = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Choose a source and output folder.")
        self.inputs = []

        window.title("Local image and video scanner")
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
        self.folder_field(folders, 1, "Output folder", self.output)
        ttk.Label(folders, text="Media type").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        media_picker = ttk.Combobox(folders, textvariable=self.media, values=tuple(MEDIA), state="readonly", width=15)
        media_picker.grid(row=2, column=1, sticky="w", pady=4)
        media_picker.bind("<<ComboboxSelected>>", self.on_media_changed)
        self.inputs.append(media_picker)

        self.sampling = ttk.Combobox(folders, textvariable=self.video_mode,
                                     values=tuple(MODES), state="readonly", width=15)
        self.sampling.grid(row=2, column=1, sticky="w", padx=(190, 0))
        self.sampling.grid_remove()
        self.inputs.append(self.sampling)
        settings = ttk.LabelFrame(main, text="Settings", padding=(10, 8))
        settings.grid(sticky="ew", pady=(12, 8))
        fields = (
            ("Device", self.device),
            ("File limit", self.limit),
            ("High threshold", self.high),
            ("Review threshold", self.review),
            ("NudeNet threshold", self.nude),
        )
        for column, (label, value) in enumerate(fields):
            ttk.Label(settings, text=label).grid(row=0, column=column, sticky="w", padx=(0, 8))
            if value is self.device:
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
        actions = ttk.Frame(main)
        actions.grid(sticky="w")
        self.start_button = ttk.Button(actions, text="Scan / Resume", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Stop", command=self.cancel, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.output_button = ttk.Button(actions, text="Open results", command=self.open_results, state="disabled")
        self.output_button.pack(side="left")
        window.after(100, self.poll)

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

    def start(self):
        try:
            source, output = self.source.get().strip().strip('"'), self.output.get().strip().strip('"')
            if not (source and output):
                raise ValueError("Choose a source and output folder.")
            if not Path(source).is_absolute() or not Path(output).is_absolute():
                raise ValueError("Enter absolute folder paths, including the drive letter.")
            media = MEDIA[self.media.get()]
            options = ScanOptions(
                source=Path(source),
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
        self.stop = threading.Event()
        self.started = time.monotonic()
        self.progress.configure(value=0, maximum=1)
        self.status.set("Preparing…")
        self.set_busy(True)
        threading.Thread(target=self.worker, args=(options,), name="photo-scan").start()

    def set_busy(self, busy):
        for item in self.inputs:
            item.state(["disabled" if busy else "!disabled"])
        self.start_button.state(["disabled" if busy else "!disabled"])
        self.stop_button.state(["!disabled" if busy else "disabled"])
        self.output_button.state(["!disabled" if self.result_directory and not busy else "disabled"])

    def worker(self, options):
        try:
            summary = run_scan(options, self.stop, lambda *status: self.events.put(("progress", status)))
        except Exception as error:
            self.events.put(("error", str(error)))
        else:
            self.events.put(("finished", summary))

    def cancel(self):
        if self.stop is not None:
            self.stop.set()
            self.stop_button.state(["disabled"])
            self.status.set("Stopping after the current frame…" if self.media.get() == "Videos"
                            else "Stopping after the current image…")

    def close(self):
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
                if self.stop is not None and self.stop.is_set():
                    continue
                message, done, total = payload
                self.progress.configure(value=done, maximum=max(1, total))
                if total:
                    seconds = time.monotonic() - self.started
                    rate = done / max(seconds, 0.1)
                    speed = f"  •  {rate:.1f} images/sec." if done and self.media.get() == "Images" else ""
                    self.status.set(f"{done:,} / {total:,}  •  {message}{speed}")
                else:
                    self.status.set(message)
                continue
            self.stop = None
            if self.closing:
                self.window.destroy()
                return
            if event == "error":
                self.status.set("Scan interrupted. Saved scores remain available.")
                messagebox.showerror("Scan error", payload, parent=self.window)
            else:
                self.result_directory = payload.output
                self.status.set(summary_text(payload))
            self.set_busy(False)
        self.window.after(100, self.poll)


def summary_text(summary):
    action = "Stopped" if summary.cancelled else "Complete"
    errors = summary.counts["Error"] + summary.counts["FolderError"] + summary.copies["copy_error"]
    if summary.media == "videos":
        return (
            f"{action}  •  {summary.processed:,} / {summary.found:,} videos  •  "
            f"{summary.cached:,} cached\nNSFW {summary.counts['NSFW']:,}  •  "
            f"Review {summary.counts['Review']:,}  •  Copied {summary.copies['copied']:,}  •  Errors {errors:,}"
        )
    return (
        f"{action}  •  {summary.processed:,} / {summary.found:,} images  •  "
        f"{summary.cached:,} from previous scans\n"
        f"NSFW {summary.counts['NSFW']:,}  •  Review {summary.counts['Review']:,}  •  "
        f"Copied {summary.copies['copied']:,}  •  Errors {errors:,}  •  "
        f"Skipped linked folders {summary.skipped_links:,}"
    )


def launch():
    root = tk.Tk()
    Desktop(root)
    root.mainloop()
