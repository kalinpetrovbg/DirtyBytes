"""Receive Explorer file drops on the Tk top-level via the Windows shell."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path


def enable_drop(root, receive):
    shell = c.WinDLL("shell32")
    controls = c.WinDLL("comctl32")
    result = c.c_ssize_t
    callback = c.WINFUNCTYPE(result, w.HWND, w.UINT, w.WPARAM, w.LPARAM, c.c_size_t, c.c_size_t)
    controls.SetWindowSubclass.argtypes = [w.HWND, callback, c.c_size_t, c.c_size_t]
    controls.SetWindowSubclass.restype = w.BOOL
    controls.DefSubclassProc.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    controls.DefSubclassProc.restype = result
    controls.RemoveWindowSubclass.argtypes = [w.HWND, callback, c.c_size_t]
    shell.DragAcceptFiles.argtypes = [w.HWND, w.BOOL]
    shell.DragAcceptFiles.restype = None
    shell.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
    shell.DragQueryFileW.restype = w.UINT
    shell.DragFinish.argtypes = [w.HANDLE]
    shell.DragFinish.restype = None
    user = c.WinDLL("user32")
    user.GetParent.argtypes = [w.HWND]
    user.GetParent.restype = w.HWND
    root.update_idletasks()
    hwnd = user.GetParent(root.winfo_id()) or root.winfo_id()

    @callback
    def dispatch(window, message, wp, lp, ident, data):
        if message == 0x0233:  # WM_DROPFILES
            paths = []
            try:
                for i in range(shell.DragQueryFileW(wp, 0xffffffff, None, 0)):
                    size = shell.DragQueryFileW(wp, i, None, 0) + 1
                    text = c.create_unicode_buffer(size)
                    if shell.DragQueryFileW(wp, i, text, size):
                        paths.append(Path(text.value))
            finally:
                shell.DragFinish(wp)
            if paths:
                root.after_idle(receive, paths)
            return 0
        if message == 0x0082:  # WM_NCDESTROY
            controls.RemoveWindowSubclass(window, dispatch, ident)
        return controls.DefSubclassProc(window, message, wp, lp)

    # Keep the Python callback alive until the native window is destroyed.
    root.drop_callback = dispatch
    if not controls.SetWindowSubclass(hwnd, dispatch, 1, 0):
        raise OSError("Unable to register Explorer file drops.")
    shell.DragAcceptFiles(hwnd, True)
