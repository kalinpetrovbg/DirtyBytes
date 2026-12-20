import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from scanner_engine import ScanOptions, run_scan

DEVICES = {"Автоматично": "auto", "CPU": "cpu", "GPU (DirectML)": "gpu"}
MEDIA = {"Снимки": "photos", "Видеа": "videos"}


class Desktop:
    def __init__(self, window):
        self.window = window
        self.events = queue.SimpleQueue()
        self.stop = None
        self.closing = False
        self.result_directory = None
        self.source = tk.StringVar()
        self.output = tk.StringVar()
        self.media = tk.StringVar(value="Снимки")
        self.device = tk.StringVar(value="Автоматично")
        self.limit = tk.StringVar()
        self.high = tk.StringVar(value="0,85")
        self.review = tk.StringVar(value="0,50")
        self.nude = tk.StringVar(value="0,60")
        self.report_only = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Избери източник и изходна папка.")
        self.inputs = []

        window.title("Локален скенер за снимки и видеа")
        window.minsize(680, 480)
        window.columnconfigure(0, weight=1)
        window.protocol("WM_DELETE_WINDOW", self.close)
        main = ttk.Frame(window, padding=20)
        main.grid(sticky="nsew")
        main.columnconfigure(0, weight=1)
        ttk.Label(main, text="Локален скенер за снимки и видеа", font=("Segoe UI", 20, "bold")).grid(sticky="w")
        ttk.Label(main, text="Откриване на голота и сексуално съдържание с Falconsai и NudeNet.").grid(
            sticky="w", pady=(2, 16),
        )
        folders = ttk.Frame(main)
        folders.grid(sticky="ew")
        folders.columnconfigure(1, weight=1)
        self.folder_field(folders, 0, "Източник", self.source)
        self.folder_field(folders, 1, "Изходна папка", self.output)
        ttk.Label(folders, text="Тип файлове").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
        media_picker = ttk.Combobox(folders, textvariable=self.media, values=tuple(MEDIA), state="readonly", width=15)
        media_picker.grid(row=2, column=1, sticky="w", pady=4)
        media_picker.bind("<<ComboboxSelected>>", self.on_media_changed)
        self.inputs.append(media_picker)

        settings = ttk.LabelFrame(main, text="Настройки", padding=(10, 8))
        settings.grid(sticky="ew", pady=(12, 8))
        fields = (
            ("Устройство", self.device),
            ("Лимит файлове", self.limit),
            ("Висок праг", self.high),
            ("Праг за преглед", self.review),
            ("Праг NudeNet", self.nude),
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
        ttk.Label(settings, text="Празен лимит означава целия архив.").grid(
            row=2, column=0, columnspan=5, sticky="w",
        )
        self.preview = ttk.Checkbutton(main, text="Само CSV отчет, без копиране", variable=self.report_only)
        self.preview.grid(sticky="w", pady=(0, 10))
        self.inputs.append(self.preview)

        self.progress = ttk.Progressbar(main, mode="determinate")
        self.progress.grid(sticky="ew", pady=(4, 6))
        ttk.Label(main, textvariable=self.status, wraplength=630, justify="left").grid(sticky="w", pady=(0, 12))
        actions = ttk.Frame(main)
        actions.grid(sticky="w")
        self.start_button = ttk.Button(actions, text="Сканирай / Продължи", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Спри", command=self.cancel, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.output_button = ttk.Button(actions, text="Отвори резултатите", command=self.open_results, state="disabled")
        self.output_button.pack(side="left")
        window.after(100, self.poll)

    def on_media_changed(self, _):
        if MEDIA[self.media.get()] == "videos":
            self.preview.grid_remove()
            self.start_button.configure(text="Сканирай видеа")
        else:
            self.preview.grid()
            self.start_button.configure(text="Сканирай / Продължи")

    def folder_field(self, parent, row, label, value):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        entry = ttk.Entry(parent, textvariable=value)
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        button = ttk.Button(parent, text="Избери…", command=lambda: self.choose_folder(value))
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
                raise ValueError("Избери източник и изходна папка.")
            if not Path(source).is_absolute() or not Path(output).is_absolute():
                raise ValueError("Въведи пълни пътища към папките, включително буквата на диска.")
            media = MEDIA[self.media.get()]
            options = ScanOptions(
                source=Path(source),
                output=Path(output),
                high=float(self.high.get().replace(",", ".")),
                review=float(self.review.get().replace(",", ".")),
                nude=float(self.nude.get().replace(",", ".")),
                limit=int(self.limit.get()) if self.limit.get().strip() else None,
                report_only=media == "photos" and self.report_only.get(),
                device=DEVICES[self.device.get()],
                media=media,
            )
            options.validate()
        except ValueError as error:
            messagebox.showerror("Провери настройките", str(error), parent=self.window)
            return
        self.stop = threading.Event()
        self.started = time.monotonic()
        self.progress.configure(value=0, maximum=1)
        self.status.set("Подготовка…")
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
            self.status.set("Спиране след текущия кадър…" if self.media.get() == "Видеа"
                            else "Спиране след текущата снимка…")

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
                    speed = f"  •  {rate:.1f} снимки/сек." if done and self.media.get() == "Снимки" else ""
                    self.status.set(f"{done:,} / {total:,}  •  {message}{speed}")
                else:
                    self.status.set(message)
                continue
            self.stop = None
            if self.closing:
                self.window.destroy()
                return
            if event == "error":
                self.status.set("Сканирането прекъсна. Запазените оценки остават достъпни.")
                messagebox.showerror("Грешка при сканиране", payload, parent=self.window)
            else:
                self.result_directory = payload.output
                self.status.set(summary_text(payload))
            self.set_busy(False)
        self.window.after(100, self.poll)


def summary_text(summary):
    action = "Спряно" if summary.cancelled else "Готово"
    errors = summary.counts["Error"] + summary.counts["FolderError"] + summary.copies["copy_error"]
    if summary.media == "videos":
        return (
            f"{action}  •  {summary.processed:,} / {summary.found:,} видеа  •  "
            f"Копирани {summary.copies['copied']:,}  •  Грешки {errors:,}"
        )
    return (
        f"{action}  •  {summary.processed:,} / {summary.found:,} снимки  •  "
        f"{summary.cached:,} от предишни сканирания\n"
        f"NSFW {summary.counts['NSFW']:,}  •  За преглед {summary.counts['Review']:,}  •  "
        f"Копирани {summary.copies['copied']:,}  •  Грешки {errors:,}  •  "
        f"Пропуснати папки с връзки {summary.skipped_links:,}"
    )


def launch():
    root = tk.Tk()
    Desktop(root)
    root.mainloop()
