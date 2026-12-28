"""Local, opt-in preview for flagged files. No thumbnails are written to disk."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageFilter, ImageTk

from models_runtime import read_image
from scanner_engine import signature
from video_runtime import preview_frames

from config import REASONS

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
    def __init__(self, parent, items):
        self.items = items
        self.window = tk.Toplevel(parent)
        self.window.title("DirtyBytes · Flagged files")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.stop = threading.Event()
        self.pending = None
        self.list = ttk.Treeview(self.window, columns=("file", "result", "time"), show="headings",
                                 selectmode="browse", height=6)
        for key, title, width in [("file", "File", 355), ("result", "Result", 90), ("time", "Detected at", 120)]:
            self.list.heading(key, text=title)
            self.list.column(key, width=width)
        scroll = ttk.Scrollbar(self.window, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.window.columnconfigure(0, weight=1)
        for i, (_, relative, _, category, _, detected) in enumerate(items):
            self.list.insert("", "end", iid=str(i), values=(relative, category,
                                                           clock(detected) if detected is not None else "—"))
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
        self.list.selection_set("0")

    def cancel(self):
        self.stop.set()
        if self.pending is not None:
            self.window.after_cancel(self.pending)
            self.pending = None

    def close(self):
        self.cancel()
        self.window.destroy()

    def select(self, event=None):
        self.cancel()
        self.stop = threading.Event()
        self.frames = queue.Queue(maxsize=3)
        path, relative, snapshot, category, reason, self.detected = self.items[int(self.list.selection()[0])]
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
