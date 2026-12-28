"""Local desktop preferences and aggregate history. Source and output paths are not stored."""
import json
import os
import time
from pathlib import Path
from tkinter import ttk, Toplevel, messagebox

STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DirtyBytes" / "preferences.json"


class Preferences:
    def __init__(self, path=STATE):
        self.path = path
        self.history = []
        self.dark = False
        self.settings = {}
        self.safe = set()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.history = [r for r in data["history"] if isinstance(r, list) and len(r) == 9][:30]
            self.dark = bool(data["dark"])
            if isinstance(data.get("settings"), dict):
                self.settings = data["settings"]
            self.safe = {k for k in data.get("safe", []) if isinstance(k, str) and len(k) == 64}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(dark=self.dark, history=self.history,
                                                 settings=self.settings, safe=sorted(self.safe))), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as error:
            messagebox.showwarning("Could not save preferences", str(error))

    def record(self, summary, duration):
        self.history.insert(0, [time.strftime("%Y-%m-%d %H:%M"), "Stopped" if summary.cancelled else "Complete",
                                duration, summary.processed, summary.counts["NSFW"], summary.counts["Review"],
                                summary.counts["Normal"], summary.counts["Error"], summary.duplicates])
        del self.history[30:]
        self.save()

    def show(self, parent):
        dialog = Toplevel(parent)
        dialog.title("Scan history · last 30 scans")
        headers = ["Date", "State", "Duration", "Files", "NSFW", "Review", "Normal", "Errors", "Duplicates"]
        table = ttk.Treeview(dialog, columns=headers, show="headings", height=12)
        for key in headers:
            table.heading(key, text=key)
            table.column(key, width=145 if key == "Date" else 85)
        for row in self.history:
            table.insert("", "end", values=row)
        table.pack(fill="both", expand=True)

        def clear():
            self.history.clear()
            self.save()
            table.delete(*table.get_children())

        ttk.Button(dialog, text="Clear history", command=clear).pack(pady=8)


def set_theme(window, dark):
    style = ttk.Style(window)
    style.theme_use("clam" if dark else "vista" if "vista" in style.theme_names() else "default")
    if dark:
        style.configure(".", background="#182238", foreground="#ecf1fa", fieldbackground="#101a2d",
                        bordercolor="#394962", lightcolor="#394962", darkcolor="#394962",
                        insertcolor="white", selectbackground="#365fa3", selectforeground="white")
        for key in ("TButton", "TCheckbutton", "Treeview.Heading"):
            style.map(key, background=[("active", "#32517c")], foreground=[("disabled", "#8796ac")])
        style.map("TCombobox", fieldbackground=[("readonly", "#101a2d")],
                  foreground=[("readonly", "white")])
        style.configure("Treeview", background="#101a2d", fieldbackground="#101a2d")
        style.configure("Horizontal.TProgressbar", background="#65d7af", troughcolor="#101a2d")
    window.configure(background=style.lookup(".", "background"))
