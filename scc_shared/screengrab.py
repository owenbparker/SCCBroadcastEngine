"""Grabbing a game's picture on Windows, for a HUD that reads the game's own
scoreboard off the screen (the Overwatch HUD; the R6 HUD has its own
capture.py, made for its 10-a-second reading).

grab(title, screen) -> (PIL image or None, a status line): the game's window
(its title contains title), read even while other windows cover it; else,
or with title "", a whole screen (0 = the main one).
"""

import ctypes
import sys
import unicodedata

PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2


def _norm(text):
    text = "".join(c for c in (text or "") if unicodedata.category(c) not in ("Cf", "Cc") and c != "®")
    return " ".join(text.split()).casefold()


def find_window(title):
    """The biggest visible window whose title contains title, or None."""
    if sys.platform != "win32" or not title:
        return None
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    want, found = _norm(title), []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if want in _norm(buf.value):
            w, h = _client_size(hwnd)
            found.append((w * h, hwnd))
        return True

    user32.EnumWindows(proc(each), 0)
    found = [f for f in found if f[0] > 0]
    return max(found)[1] if found else None


def _client_size(hwnd):
    from ctypes import wintypes
    rect = wintypes.RECT()
    ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect))
    return rect.right, rect.bottom


def _print_window(hwnd):
    """The window's client area (PIL RGB image), or None."""
    from ctypes import wintypes
    from PIL import Image
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    width, height = _client_size(hwnd)
    if width <= 0 or height <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    if not hdc:
        return None
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(mem, bmp)
    try:
        if not user32.PrintWindow(hwnd, mem, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            return None

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

        hdr = BITMAPINFOHEADER()
        hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        hdr.biWidth, hdr.biHeight = width, -height   # top-down
        hdr.biPlanes, hdr.biBitCount = 1, 32
        buf = (ctypes.c_ubyte * (width * height * 4))()
        if not gdi32.GetDIBits(mem, bmp, 0, height, buf, ctypes.byref(hdr), 0):
            return None
        img = Image.frombuffer("RGBA", (width, height), bytes(buf), "raw", "BGRA", 0, 1).convert("RGB")
        return img if img.getbbox() else None    # (all black: PrintWindow didn't get the game)
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(hwnd, hdc)


def monitors():
    """Each screen's (x, y, width, height), the main screen first."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def each(hmon, hdc, rect, data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        r = info.rcMonitor
        found.append((not info.dwFlags & 1, r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(each), 0)
    found.sort(key=lambda m: (m[0], m[1], m[2]))
    return [m[1:] for m in found]


def grab(title, screen=0):
    """(PIL image or None, status)."""
    if sys.platform != "win32":
        return None, "Reading the game needs Windows"
    from PIL import ImageGrab
    from scc_shared import dpi
    with dpi.real_pixels():
        hwnd = find_window(title) if title else None
        if hwnd:
            if ctypes.windll.user32.IsIconic(hwnd):
                return None, "The game window is minimised"
            img = _print_window(hwnd)
            if img is None:     # (the window as it shows on screen)
                from ctypes import wintypes
                w, h = _client_size(hwnd)
                pt = wintypes.POINT(0, 0)
                ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(pt))
                img = ImageGrab.grab((pt.x, pt.y, pt.x + w, pt.y + h), all_screens=True)
            return img, f"The {title} window ({img.width}x{img.height})"
        screens = monitors()
        if not screens:
            return None, "No screens found"
        i = min(max(int(screen or 0), 0), len(screens) - 1)
        x, y, w, h = screens[i]
        img = ImageGrab.grab((x, y, x + w, y + h), all_screens=True)
        return img, (f"No {title} window: screen {i + 1}" if title else f"Screen {i + 1}") + f" ({w}x{h})"
