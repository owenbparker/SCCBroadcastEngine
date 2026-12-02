"""The eyedropper: a colour from anywhere on the screen.

The app window is WebView2, where the browser's own eyedropper (the pipette in
the colour popup, window.EyeDropper) doesn't pick anything. So the page asks
the app (window.pywebview.api.win_eyedrop, sccbe/winframe.py) and this does it
with Windows itself: the next left click anywhere on any monitor is taken
(it doesn't reach the window under it) and the colour of the pixel under the
cursor is read off the screen. Right-click, Esc or 60 s without a click
cancels. While it waits, peek() gives the colour under the cursor so the page
can show it.

Only one pick at a time. Off Windows nothing here does anything (None).
"""

import sys
import threading
import time

WIN = sys.platform == "win32"

WH_MOUSE_LL = 14
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x0204, 0x0205
VK_LBUTTON, VK_RBUTTON, VK_ESCAPE = 0x01, 0x02, 0x1B
PM_REMOVE = 0x1
CLR_INVALID = 0xFFFFFFFF
DPI_PER_MONITOR_V2 = -4
TIMEOUT = 60.0

if WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _kernel32 = ctypes.windll.kernel32

    class _MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    _HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    _user32.SetWindowsHookExW.restype = wintypes.HHOOK
    _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _user32.CallNextHookEx.restype = ctypes.c_ssize_t
    _user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetDC.restype = wintypes.HDC
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _gdi32.GetPixel.restype = wintypes.DWORD
    _gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    try:
        _user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        _user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    except AttributeError:   # (before Windows 10 1607)
        pass


def colorref_hex(ref):
    """Windows' COLORREF (0x00BBGGRR) -> '#rrggbb'; None for CLR_INVALID."""
    if ref is None:
        return None
    ref = int(ref) & 0xFFFFFFFF
    if ref == CLR_INVALID:
        return None
    r, g, b = ref & 0xFF, (ref >> 8) & 0xFF, (ref >> 16) & 0xFF
    return "#%02x%02x%02x" % (r, g, b)


def _pixel(x, y):
    dc = _user32.GetDC(None)
    if not dc:
        return None
    try:
        return colorref_hex(_gdi32.GetPixel(dc, int(x), int(y)))
    finally:
        _user32.ReleaseDC(None, dc)


def _cursor():
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _physical_coords():
    """Screen pixels, not scaled ones, on this thread (display scaling > 100 %
    and monitors with different scaling would otherwise read the wrong pixel)."""
    try:
        _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(DPI_PER_MONITOR_V2))
    except Exception:
        pass


class Eyedropper:
    def __init__(self):
        self._lock = threading.Lock()
        self._busy = False
        self._live = None       # {"color", "x", "y"} under the cursor while picking
        self._cancel = False

    def available(self):
        return WIN

    def peek(self):
        """The colour under the cursor while a pick waits (None otherwise)."""
        return self._live

    def cancel(self):
        self._cancel = True

    def pick(self, timeout=TIMEOUT):
        """Blocks until the next click: {"color": "#rrggbb", "x", "y"}, or
        None (cancelled, timed out, another pick running, not Windows)."""
        if not WIN:
            return None
        with self._lock:
            if self._busy:
                return None
            self._busy = True
        self._cancel = False
        try:
            _physical_coords()
            return self._pick(timeout)
        except Exception:
            return None
        finally:
            self._live = None
            self._busy = False

    def _pick(self, timeout):
        state = {"down": None, "cancel": False, "up_pending": False}

        def hook(code, wp, lp):
            try:
                if code >= 0:
                    if wp == WM_LBUTTONDOWN and state["down"] is None and not state["cancel"]:
                        info = ctypes.cast(lp, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                        state["down"] = (info.pt.x, info.pt.y)
                        state["up_pending"] = True
                        return 1   # the click is ours: it doesn't reach the window under it
                    if wp == WM_RBUTTONDOWN:
                        state["cancel"] = True
                        state["up_pending"] = True
                        return 1
                    if wp in (WM_LBUTTONUP, WM_RBUTTONUP) and state["up_pending"]:
                        state["up_pending"] = False
                        return 1
            except Exception:
                pass
            return _user32.CallNextHookEx(None, code, wp, lp)

        proc = _HOOKPROC(hook)
        hk = _user32.SetWindowsHookExW(WH_MOUSE_LL, proc, _kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        # Without the hook (blocked by policy): watch the mouse button instead.
        was_down = bool(_user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        end = time.monotonic() + timeout
        try:
            while time.monotonic() < end:
                # A low-level hook runs on the thread that set it, while that thread reads messages.
                while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    pass
                if self._cancel or state["cancel"] or (_user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000):
                    return None
                x, y = _cursor()
                c = _pixel(x, y)
                if c:
                    self._live = {"color": c, "x": x, "y": y}
                if not hk:
                    down = bool(_user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
                    if down and not was_down:
                        state["down"] = (x, y)
                    if _user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000:
                        return None
                    was_down = down
                if state["down"] is not None:
                    px, py = state["down"]
                    c = _pixel(px, py)
                    # (let the button come back up while still hooked, so it's eaten too)
                    t = time.monotonic() + 0.4
                    while hk and state["up_pending"] and time.monotonic() < t:
                        while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                            pass
                        time.sleep(0.01)
                    return {"color": c, "x": px, "y": py} if c else None
                time.sleep(0.015)
            return None
        finally:
            if hk:
                _user32.UnhookWindowsHookEx(hk)
            del proc
