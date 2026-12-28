"""Small, blurred contact sheets. Decode one original at a time off the UI thread."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

from PIL import ImageFilter, ImageTk
from models_runtime import read_image
from scanner_engine import signature
from video_runtime import preview_frames


def thumbnails(items, stop, output):
    for index, (path, _, snapshot, _, _, detected, *extra) in enumerate(items):
        if stop.is_set():
            return
        try:
            if signature(path) != snapshot:
                raise OSError("File changed")
            if detected is None:
                image = read_image(path)
            else:
                frames = preview_frames(path, stop, detected)
                try:
                    image = next(frames)
                finally:
                    frames.close()
            image.thumbnail((156, 100))
            image = image.filter(ImageFilter.GaussianBlur(10))
        except Exception:
            image = None
        output.put((index, image))


class Gallery:
    def __init__(self, review):
        self.review = review
        self.keys = review.list.get_children()
        self.window = tk.Toplevel(review.window)
        self.window.title("DirtyBytes · Blurred gallery")
        self.window.transient(review.window)
        self.window.grab_set()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.stop = threading.Event()
        self.grid = ttk.Frame(self.window, padding=10)
        self.grid.pack()
        nav = ttk.Frame(self.window, padding=8)
        nav.pack()
        self.offset = 0
        self.back = ttk.Button(nav, text="Previous", command=lambda: self.show(-12))
        self.back.pack(side="left")
        self.range = ttk.Label(nav)
        self.range.pack(side="left", padx=12)
        self.forward = ttk.Button(nav, text="Next", command=lambda: self.show(12))
        self.forward.pack(side="left")
        self.show(0)

    def close(self, key=None):
        self.stop.set()
        self.window.destroy()
        self.review.window.grab_set()
        if key is not None:
            self.review.list.selection_set(key)
            self.review.list.see(key)

    def show(self, delta):
        self.stop.set()
        self.stop = stop = threading.Event()
        self.offset += delta
        keys = self.keys[self.offset:self.offset+12]
        self.range.configure(text=f"{self.offset+1}–{self.offset+len(keys)} of {len(self.keys)}")
        self.back.configure(state="normal" if self.offset else "disabled")
        self.forward.configure(state="normal" if self.offset+12 < len(self.keys) else "disabled")
        for child in self.grid.winfo_children():
            child.destroy()
        buttons = []
        items = [self.review.items[int(k)] for k in keys]
        for i, key in enumerate(keys):
            name = items[i][0].name
            label = "Safe" if int(key) in self.review.safe else items[i][3]
            button = ttk.Button(self.grid, text=f"{label} · {name[:17]}", compound="top", width=26,
                                command=lambda k=key: self.close(k))
            button.grid(row=i//4, column=i%4, padx=4, pady=4, sticky="nsew")
            buttons.append(button)
        output = queue.SimpleQueue()
        threading.Thread(target=thumbnails, args=(items, stop, output), daemon=True).start()

        def poll(done=0):
            if stop.is_set():
                return
            while not output.empty():
                i, image = output.get_nowait()
                if image is not None:
                    buttons[i].photo = ImageTk.PhotoImage(image)
                    buttons[i].configure(image=buttons[i].photo)
                done += 1
            if done < len(keys):
                self.window.after(50, poll, done)
        poll()
