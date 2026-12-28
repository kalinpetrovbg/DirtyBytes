"""Local, opt-in preview for flagged files. No thumbnails are written to disk."""
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from PIL import Image, ImageFilter, ImageTk

from models_runtime import read_image
from scanner_engine import signature, copy_media, safe_key
from video_runtime import preview_frames

from config import REASONS
from gallery import Gallery

def clock(seconds):
    seconds, ms = divmod(round(seconds * 1000), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def decode(path, snapshot, detected, stop, frames):
    def send(item):
        while not stop.is_set():
            try:
                frames.put(item, timeout=0.1)
                return
            except queue.Full:
                pass

    try:
        if signature(path) != snapshot:
            raise OSError("File changed. Scan again before viewing.")
        if detected is None:
            send(read_image(path))
        else:
            for image in preview_frames(path, stop, detected):
                send(image)
        send(None)
    except Exception as error:
        send(str(error))


class Review:
    def __init__(self, parent, items, safe=None, prefs=None):
        self.prefs = prefs
        self.copying = False
        self.safe = set() if safe is None else safe
        self.items = items
        self.window = tk.Toplevel(parent)
        self.window.grab_set()
        self.window.title("DirtyBytes · Flagged files")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.stop = threading.Event()
        self.pending = None
        self.list = ttk.Treeview(self.window, columns=("file", "result", "time"), show="headings",
                                 selectmode="extended", height=6)
        for key, title, width in [("file", "File", 355), ("result", "Result", 90), ("time", "Detected at", 120)]:
            self.list.heading(key, text=title)
            self.list.column(key, width=width)
        scroll = ttk.Scrollbar(self.window, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.window.columnconfigure(0, weight=1)
        filters = ttk.Frame(self.window)
        filters.grid(row=4, column=0, pady=6)
        self.fields = []
        for label, width in [("File or path", 18), ("Falconsai ≥ %", 5), ("NudeNet ≥ %", 5)]:
            ttk.Label(filters, text=label).pack(side="left", padx=4)
            field = ttk.Entry(filters, width=width)
            field.pack(side="left")
            self.fields.append(field)
        ttk.Button(filters, text="Filter", command=self.refresh).pack(side="left", padx=5)
        ttk.Label(self.window, text="Ctrl/Shift to select multiple files. Safe is remembered for unchanged files.").grid(
            row=5, column=0, pady=6)
        self.info = ttk.Label(self.window, wraplength=540)
        self.info.grid(row=1, column=0, pady=8)
        self.view = tk.Label(self.window, background="#101629", foreground="white")
        self.view.grid(row=2, column=0, sticky="ew")
        actions = ttk.Frame(self.window)
        actions.grid(row=3, column=0, pady=10)
        self.reveal = ttk.Button(actions, command=self.toggle)
        self.reveal.pack(side="left")
        self.play = ttk.Button(actions, command=self.playback, text="Play muted")
        self.play.pack(side="left", padx=8)
        ttk.Button(actions, text="Close", command=self.close).pack(side="left")
        self.list.bind("<<TreeviewSelect>>", self.select)
        ttk.Button(actions, text="Mark as safe", command=lambda: self.mark(True)).pack(side="left", padx=4)
        ttk.Button(actions, text="Undo safe", command=lambda: self.mark(False)).pack(side="left")
        self.copy_button = ttk.Button(actions, text="Copy selected", command=self.copy)
        self.copy_button.pack(side="left", padx=4)
        toolbar = ttk.Frame(self.window)
        toolbar.grid(row=6, column=0, pady=6)
        self.order = tk.StringVar(value="Scan order")
        order = ttk.Combobox(toolbar, state="readonly", textvariable=self.order,
                             values=("Scan order", "Falconsai", "NudeNet", "Size", "Modified"))
        order.pack(side="left")
        order.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.ascending = tk.BooleanVar()
        ttk.Checkbutton(toolbar, text="Ascending", variable=self.ascending, command=self.refresh).pack(side="left")
        ttk.Button(toolbar, text="Blurred gallery", command=self.gallery).pack(side="left", padx=8)
        self.refresh()

    def gallery(self):
        if self.list.get_children():
            self.cancel()
            self.playing = False
            if getattr(self, "image", None) is not None and not self.hidden:
                self.toggle()
            Gallery(self)

    def sort_key(self, index):
        item = self.items[index]
        order = self.order.get()
        if order in ("Size", "Modified"):
            return item[2][order == "Modified"]
        if len(item) > 6:
            return item[6].falconsai if order == "Falconsai" else item[6].nudenet
        return 0

    def refresh(self):
        query, low_f, low_n = [field.get().strip() for field in self.fields]
        try:
            f, n = float(low_f or 0), float(low_n or 0)
            if not (0 <= f <= 100 and 0 <= n <= 100):
                raise ValueError
        except ValueError:
            messagebox.showerror("Filter", "Use percentages between 0 and 100.", parent=self.window)
            return
        self.cancel()
        self.list.delete(*self.list.get_children())
        self.view.configure(image="", text="No matching files")
        self.info.configure(text="")
        self.reveal.configure(state="disabled")
        self.play.configure(state="disabled")
        indices = range(len(self.items))
        if self.order.get() != "Scan order":
            indices = sorted(indices, key=self.sort_key, reverse=not self.ascending.get())
        for i in indices:
            item = self.items[i]
            _, relative, _, category, _, detected, *extra = item
            if query.casefold() not in str(relative).casefold():
                continue
            if extra and (extra[0].falconsai * 100 < f or extra[0].nudenet * 100 < n):
                continue
            self.list.insert("", "end", iid=str(i), values=(str(relative), "Safe" if i in self.safe else category,
                                                           clock(detected) if detected is not None else "—"))
        visible = self.list.get_children()
        if visible:
            self.list.selection_set(visible[0])

    def mark(self, safe):
        if self.copying:
            return
        for key in self.list.selection():
            index = int(key)
            if safe:
                self.safe.add(index)
            else:
                self.safe.discard(index)
            if self.prefs:
                path, _, snapshot, *_ = self.items[index]
                change = self.prefs.safe.add if safe else self.prefs.safe.discard
                change(safe_key(path, snapshot))
            self.list.set(key, "result", "Safe" if safe else self.items[index][3])
        if self.prefs:
            self.prefs.save()

    def copy(self):
        selected = [self.items[int(key)] for key in self.list.selection() if int(key) not in self.safe]
        if not selected:
            messagebox.showinfo("Copy", "Select at least one file not marked safe.", parent=self.window)
            return
        destination = filedialog.askdirectory(parent=self.window, title="Copy selected files to")
        if not destination:
            return
        self.copying = True
        self.copy_button.configure(state="disabled", text="Copying…")
        done = queue.SimpleQueue()

        def work():
            try:
                done.put(self.copy_files(selected, destination))
            except Exception as error:
                done.put(error)

        def poll():
            if done.empty():
                self.window.after(100, poll)
                return
            self.copying = False
            self.copy_button.configure(state="normal", text="Copy selected")
            result = done.get()
            notify = messagebox.showerror if isinstance(result, Exception) else messagebox.showinfo
            notify("Copy", str(result), parent=self.window)

        threading.Thread(target=work, name="copy-selected").start()
        poll()

    @staticmethod
    def copy_files(selected, destination):
        copied = existing = errors = 0
        for path, relative, snapshot, category, *_ in selected:
            try:
                if signature(path) != snapshot:
                    raise OSError("File changed")
                result, _ = copy_media(path.parents[len(relative.parts)-1], Path(destination), relative,
                                       snapshot, classification=category)
                copied += result == "copied"
                existing += result == "already_present"
            except OSError:
                errors += 1
        return f"Copied {copied} · Already present {existing} · Errors {errors}"

    def cancel(self):
        self.stop.set()
        if self.pending is not None:
            self.window.after_cancel(self.pending)
            self.pending = None

    def close(self):
        if self.copying:
            return
        self.cancel()
        self.window.destroy()

    def select(self, event=None):
        self.cancel()
        self.stop = threading.Event()
        if not self.list.selection():
            return
        self.frames = queue.Queue(maxsize=3)
        path, relative, snapshot, category, reason, self.detected, *_ = self.items[int(self.list.selection()[0])]
        self.info.configure(text=f"{relative} · {category} · {REASONS[reason]}")
        self.hidden = True
        self.playing = False
        self.image = None
        self.view.configure(image="", text="Loading…")
        self.reveal.configure(text="Reveal", state="disabled")
        self.play.configure(text="Play muted", state="disabled")
        threading.Thread(target=decode, args=(path, snapshot, self.detected, self.stop, self.frames),
                         daemon=True).start()
        self.advance()

    def advance(self):
        self.pending = None
        try:
            frame = self.frames.get_nowait()
        except queue.Empty:
            self.pending = self.window.after(15, self.advance)
            return
        if not isinstance(frame, Image.Image):
            self.playing = False
            self.play.configure(state="disabled", text="Ended")
            if self.image is None or frame:
                self.view.configure(image="", text=frame or "Preview unavailable")
                self.reveal.configure(state="disabled")
            return
        self.image = frame
        self.reveal.configure(state="normal")
        self.draw()
        if self.playing:
            self.schedule()

    def schedule(self):
        # Pace playback by presentation timestamps, including variable frame rates.
        with self.frames.mutex:
            following = self.frames.queue[0] if self.frames.queue else None
        delay = 30
        if isinstance(following, Image.Image):
            delay = max(1, round(1000 * (following.info["seconds"] - self.image.info["seconds"])))
        self.pending = self.window.after(delay, self.advance)

    def draw(self):
        image = self.image.copy()
        image.thumbnail((560, 300))
        if self.hidden:
            image = image.filter(ImageFilter.GaussianBlur(max(4, max(image.size) / 18)))
        self.photo = ImageTk.PhotoImage(image)
        self.view.configure(image=self.photo, text="")

    def toggle(self):
        if self.playing:
            self.playback()
        self.hidden = not self.hidden
        self.reveal.configure(text="Reveal" if self.hidden else "Hide")
        if self.detected is not None and self.play.cget("text") != "Ended":
            self.play.configure(state="disabled" if self.hidden else "normal")
        self.draw()

    def playback(self):
        self.playing = not self.playing
        self.play.configure(text="Pause" if self.playing else "Play muted")
        if self.playing:
            self.schedule()
        elif self.pending is not None:
            self.window.after_cancel(self.pending)
            self.pending = None
