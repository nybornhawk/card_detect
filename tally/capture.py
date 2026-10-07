"""Windows capture of the game window.

Two ideas mean the game and this window never have to be kept apart:

1. We capture the *game window by handle* (PrintWindow with
   PW_RENDERFULLCONTENT), so other windows on top of it don't matter. If a
   renderer returns black frames that way we fall back to copying its
   rectangle from the screen.
2. Our own window marks itself WDA_EXCLUDEFROMCAPTURE, so even screen copies
   never see it. It can float right on top of the game.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from dataclasses import dataclass
from typing import Optional

import numpy as np

IS_WINDOWS = sys.platform == "win32"

DEFAULT_TITLES = ("大掼蛋", "掼蛋")

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")

    user32.GetWindowDC.restype = wt.HDC
    user32.GetDC.restype = wt.HDC
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
    gdi32.SelectObject.restype = wt.HGDIOBJ
    user32.GetWindowDC.argtypes = [wt.HWND]
    user32.GetDC.argtypes = [wt.HWND]
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
    gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]
    user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
    user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
PW_RENDERFULLCONTENT = 0x2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


def set_dpi_aware() -> None:
    """Physical-pixel coordinates (Qt already does this for the GUI process)."""
    if not IS_WINDOWS:
        return
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def exclude_from_capture(hwnd: int, enabled: bool = True) -> bool:
    """Hide a window from screenshots/recordings (Windows 10 2004+)."""
    if not IS_WINDOWS:
        return False
    return bool(user32.SetWindowDisplayAffinity(wt.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE))


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    rect: tuple[int, int, int, int]   # visible bounds on screen (physical px)


def _title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _visible_rect(hwnd) -> tuple[int, int, int, int]:
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def find_window(titles=DEFAULT_TITLES, exclude: tuple[int, ...] = ()) -> Optional[WindowInfo]:
    if not IS_WINDOWS:
        return None
    found: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or int(hwnd) in exclude:
            return True
        t = _title(hwnd)
        if t and any(k in t for k in titles):
            rect = _visible_rect(hwnd)
            if rect[2] - rect[0] > 300 and rect[3] - rect[1] > 200:
                found.append(WindowInfo(int(hwnd), t, rect))
        return True

    user32.EnumWindows(cb, 0)
    if not found:
        return None
    return max(found, key=lambda w: (w.rect[2] - w.rect[0]) * (w.rect[3] - w.rect[1]))


def _bitmap_to_array(hdc, hbmp, w: int, h: int) -> np.ndarray:
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth, bmi.biHeight = w, -h  # top-down
    bmi.biPlanes, bmi.biBitCount = 1, 32
    buf = np.empty((h, w, 4), np.uint8)
    gdi32.GetDIBits(hdc, hbmp, 0, h, buf.ctypes.data, ctypes.byref(bmi), 0)
    return buf[..., :3].copy()  # BGRA → BGR


def grab_screen_rect(rect: tuple[int, int, int, int]) -> Optional[np.ndarray]:
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return None
    src = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(src)
    bmp = gdi32.CreateCompatibleBitmap(src, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        gdi32.BitBlt(mem, 0, 0, w, h, src, x0, y0, SRCCOPY | CAPTUREBLT)
        return _bitmap_to_array(mem, bmp, w, h)
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, src)


def grab_window(hwnd: int) -> Optional[np.ndarray]:
    """PrintWindow → image of the visible frame bounds, even if covered."""
    wr = wt.RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(wr))
    w, h = wr.right - wr.left, wr.bottom - wr.top
    if w <= 0 or h <= 0:
        return None
    src = user32.GetWindowDC(wt.HWND(hwnd))
    mem = gdi32.CreateCompatibleDC(src)
    bmp = gdi32.CreateCompatibleBitmap(src, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        if not user32.PrintWindow(wt.HWND(hwnd), mem, PW_RENDERFULLCONTENT):
            return None
        img = _bitmap_to_array(mem, bmp, w, h)
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(wt.HWND(hwnd), src)
    vx0, vy0, vx1, vy1 = _visible_rect(hwnd)  # strip invisible resize borders
    ox, oy = vx0 - wr.left, vy0 - wr.top
    return img[max(0, oy) : max(0, oy) + (vy1 - vy0), max(0, ox) : max(0, ox) + (vx1 - vx0)]


def _looks_blank(img: Optional[np.ndarray]) -> bool:
    return img is None or img.size == 0 or float(img[::8, ::8].std()) < 3.0


class GameCapture:
    """Finds the game window and returns frames; picks the capture method that works."""

    def __init__(self, titles=DEFAULT_TITLES, method: str = "auto", exclude: tuple[int, ...] = ()) -> None:
        self.titles = titles
        self.method = method          # auto | window | screen
        self.exclude = exclude
        self.window: Optional[WindowInfo] = None
        self._blank_window = 0
        self.active_method = "window" if method in ("auto", "window") else "screen"

    def grab(self) -> tuple[Optional[np.ndarray], Optional[WindowInfo]]:
        self.window = find_window(self.titles, self.exclude)
        if self.window is None:
            return None, None
        img = None
        if self.active_method == "window":
            img = grab_window(self.window.hwnd)
            if _looks_blank(img):
                self._blank_window += 1
                if self.method == "auto" and self._blank_window >= 3:
                    self.active_method = "screen"
                img = None
            else:
                self._blank_window = 0
        if img is None and self.active_method == "screen":
            img = grab_screen_rect(self.window.rect)
        return img, self.window
