import argparse
import signal
import sys
from pathlib import Path
from threading import Event

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / ".packages"), str(ROOT)]


def cli(args):
    from config import THRESHOLDS, VIDEO_INTERVALS
    from desktop import summary_text
    from scanner_engine import ScanOptions, run_scan

    parser = argparse.ArgumentParser(description="Scan local photos or videos.")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--media", choices=("photos", "videos"), default="photos")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--video-mode", choices=tuple(VIDEO_INTERVALS), default="balanced",
                        help="Quick 10s, balanced 3s (default), deep 1s")
    parser.add_argument("--exclude", action="append", default=[], help="Skip a folder name or relative path (repeatable)")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--threads", type=int, default=0, help="CPU inference threads (1-6, default automatic)")
    parser.add_argument("--device", choices=("auto", "cpu", "gpu"), default="auto")
    parser.add_argument("--high", type=float, default=THRESHOLDS["high"])
    parser.add_argument("--review", type=float, default=THRESHOLDS["review"])
    parser.add_argument("--nude", type=float, default=THRESHOLDS["nude"])
    options = ScanOptions(**vars(parser.parse_args(args)))
    stop = Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    summary = run_scan(options, stop, lambda stage, done, total: print(
        f"\r{done:,}/{total:,} {stage:<48}", end="", flush=True,
    ))
    print(f"\n{summary_text(summary)}\n{summary.report or summary.output}")
    if summary.cancelled:
        return 130
    if summary.counts["Error"] or summary.counts["FolderError"] or summary.copies["copy_error"]:
        return 2
    return 0


def main():
    if sys.argv[1:] == ["--check-gui"]:
        import tkinter
        from desktop import Desktop
        root = tkinter.Tk()
        Desktop(root)
        root.update()
        root.destroy()
        return 0
    if sys.argv[1:] == ["--setup"]:
        import av
        import tkinter

        from models_runtime import install_models

        if tkinter.TkVersion < 8.6:
            raise RuntimeError("Python needs Tcl/Tk 8.6 or newer.")
        if not av.library_versions:
            raise RuntimeError("FFmpeg libraries are unavailable.")
        install_models()
        (ROOT / ".ready").touch()
        return 0
    if sys.argv[1:2] == ["--cli"]:
        return cli(sys.argv[2:])
    if len(sys.argv) != 1:
        print("Use --cli --help for command-line options.", file=sys.stderr)
        return 1
    from config import THRESHOLDS, VIDEO_INTERVALS
    from desktop import launch

    launch()
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, ImportError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
