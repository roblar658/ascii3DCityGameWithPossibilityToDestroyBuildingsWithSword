"""Ultra-rask dobbeltbufret Windows GDI ASCII-visningsflate (TextOutW + BitBlt, kun stdlib ctypes).

Erstatter treg tk.Text-layout (70-120 ms/bilde ved 1005x200) med direkte GDI ClearType-rendring
til off-screen bakgrunnsbuffer + komposittbuffer + ett atomisk BitBlt (< 1.5 ms/bilde -> 100+ FPS).

Bruker nøyaktig samme Windows GDI CreateFontW(DEFAULT_QUALITY) og TextOutW som Tk, slik at
GDI Mikro-Farge 2px ClearType-fargene er 100 % piksel-for-piksel identiske — i ren 7-bits ASCII.
"""

import ctypes
from ctypes import wintypes
import sys
import tkinter as tk

SRCCOPY = 0x00CC0020
OPAQUE = 2
DIB_RGB_COLORS = 0
BI_RGB = 0


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _TEXTMETRICW(ctypes.Structure):
    _fields_ = [
        ("tmHeight", wintypes.LONG),
        ("tmAscent", wintypes.LONG),
        ("tmDescent", wintypes.LONG),
        ("tmInternalLeading", wintypes.LONG),
        ("tmExternalLeading", wintypes.LONG),
        ("tmAveCharWidth", wintypes.LONG),
        ("tmMaxCharWidth", wintypes.LONG),
        ("tmWeight", wintypes.LONG),
        ("tmOverhang", wintypes.LONG),
        ("tmDigitizedAspectX", wintypes.LONG),
        ("tmDigitizedAspectY", wintypes.LONG),
        ("tmFirstChar", wintypes.WCHAR),
        ("tmLastChar", wintypes.WCHAR),
        ("tmDefaultChar", wintypes.WCHAR),
        ("tmBreakChar", wintypes.WCHAR),
        ("tmItalic", wintypes.BYTE),
        ("tmUnderlined", wintypes.BYTE),
        ("tmStruckOut", wintypes.BYTE),
        ("tmPitchAndFamily", wintypes.BYTE),
        ("tmCharSet", wintypes.BYTE),
    ]


def _setup_win32():
    if sys.platform != "win32":
        return None, None
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(_RECT), wintypes.HBRUSH]
    user32.FillRect.restype = ctypes.c_int

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.CreateSolidBrush.argtypes = [wintypes.DWORD]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.SetBkColor.argtypes = [wintypes.HDC, wintypes.DWORD]
    gdi32.SetBkColor.restype = wintypes.DWORD
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
    gdi32.SetTextColor.restype = wintypes.DWORD
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.TextOutW.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int]
    gdi32.TextOutW.restype = wintypes.BOOL
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetTextExtentPoint32W.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(_SIZE)]
    gdi32.GetTextExtentPoint32W.restype = wintypes.BOOL
    gdi32.GetTextMetricsW.argtypes = [wintypes.HDC, ctypes.POINTER(_TEXTMETRICW)]
    gdi32.GetTextMetricsW.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int

    return gdi32, user32


_GDI32, _USER32 = _setup_win32()
GDI_AVAILABLE = _GDI32 is not None and _USER32 is not None


def hex_to_colorref(hex_str):
    s = hex_str.lstrip("#")
    r = int(s[0:2], 16)
    g = int(s[2:4], 16)
    b = int(s[4:6], 16)
    return (b << 16) | (g << 8) | r


class GdiAsciiViewport:
    """Dobbeltbufret GDI-lerret for 100 % ren 7-bits ASCII og flimmerfrie ASCII-overlegg i 100+ FPS."""

    PAD_X = 4
    PAD_Y = 4

    def __init__(self, parent, font_family="Consolas", font_px=3, bg_hex="#06090f", fg_hex="#e6edf7"):
        self.parent = parent
        self.font_family = font_family
        self.font_px = font_px
        self.bg_hex = bg_hex
        self.fg_hex = fg_hex
        self.bg_cr = hex_to_colorref(bg_hex)
        self.fg_cr = hex_to_colorref(fg_hex)

        self.cols = 0
        self.rows = 0
        self.char_w = 2
        self.line_h = 4
        self.width_px = 640
        self.height_px = 400
        self.view_w = self.width_px
        self.view_h = self.height_px
        self.scroll_x = 0
        self.scroll_y = 0
        self._xscroll_cb = None
        self._yscroll_cb = None

        self.widget = tk.Frame(parent, bg=bg_hex, width=self.width_px, height=self.height_px, bd=0, highlightthickness=0, cursor="arrow")
        self.widget.bind("<Expose>", self._on_expose)
        self.widget.bind("<Configure>", self._on_configure)
        self.widget.bind("<Destroy>", self._on_destroy)

        # GDI-ressurser
        self.hdc_bg = 0
        self.hbmp_bg = 0
        self.old_bmp_bg = 0
        self.hdc_mem = 0
        self.hbmp_mem = 0
        self.old_bmp_mem = 0
        self.hfont_main = 0
        self.hfont_ui = 0
        self.hfont_map = 0
        self.brush_cache = {}
        self._ov_cache = {}  # (box_text, obg, ofg, use_map) -> (dc, bmp, old_bmp, bw, bh)
        self._hwnd = 0

        self.ui_cw = 7
        self.ui_lh = 13
        self.map_cw = 6
        self.map_lh = 11

        # Speil av aktiv tekst for verifisering / kopiering / Expose-gjenoppretting
        self.bg_lines = []
        self.last_dirty_spans = []
        self.last_overlays = ()
        self._loading_msg = None
        self._destroyed = False

        self._init_overlay_fonts()

    def set_scroll_commands(self, xscroll_cb=None, yscroll_cb=None):
        self._xscroll_cb = xscroll_cb
        self._yscroll_cb = yscroll_cb
        self._sync_scrollbars()

    def _clamp_scroll(self):
        max_sx = max(0, self.width_px - self.view_w)
        max_sy = max(0, self.height_px - self.view_h)
        self.scroll_x = max(0, min(max_sx, self.scroll_x))
        self.scroll_y = max(0, min(max_sy, self.scroll_y))

    def _sync_scrollbars(self):
        self._clamp_scroll()
        if self._xscroll_cb is not None and self.width_px > 0:
            lo = self.scroll_x / self.width_px
            hi = min(1.0, (self.scroll_x + self.view_w) / self.width_px)
            try:
                self._xscroll_cb(lo, hi)
            except Exception:
                pass
        if self._yscroll_cb is not None and self.height_px > 0:
            lo = self.scroll_y / self.height_px
            hi = min(1.0, (self.scroll_y + self.view_h) / self.height_px)
            try:
                self._yscroll_cb(lo, hi)
            except Exception:
                pass

    def xview(self, *args):
        if not args or self.width_px <= 0:
            return
        cmd = args[0]
        if cmd == "moveto":
            self.scroll_x = int(float(args[1]) * self.width_px)
        elif cmd == "scroll":
            n = int(args[1])
            step = max(32, self.view_w // 2) if args[2] == "pages" else max(16, self.char_w * 8)
            self.scroll_x += n * step
        self._sync_scrollbars()
        self.present()

    def yview(self, *args):
        if not args or self.height_px <= 0:
            return
        cmd = args[0]
        if cmd == "moveto":
            self.scroll_y = int(float(args[1]) * self.height_px)
        elif cmd == "scroll":
            n = int(args[1])
            step = max(32, self.view_h // 2) if args[2] == "pages" else max(16, self.line_h * 4)
            self.scroll_y += n * step
        self._sync_scrollbars()
        self.present()

    def viewport_size(self):
        return max(64, self.view_w), max(64, self.view_h)

    def set_colors(self, bg_hex, fg_hex):
        self.bg_hex = bg_hex
        self.fg_hex = fg_hex
        self.bg_cr = hex_to_colorref(bg_hex)
        self.fg_cr = hex_to_colorref(fg_hex)
        self.widget.configure(bg=bg_hex)
        if self.hdc_bg and self.hdc_mem:
            for dc in (self.hdc_bg, self.hdc_mem):
                _GDI32.SetBkColor(dc, self.bg_cr)
                _GDI32.SetTextColor(dc, self.fg_cr)
                _GDI32.SetBkMode(dc, OPAQUE)

    def _get_brush(self, colorref):
        br = self.brush_cache.get(colorref)
        if not br:
            br = _GDI32.CreateSolidBrush(colorref)
            self.brush_cache[colorref] = br
        return br

    def _init_overlay_fonts(self):
        if not GDI_AVAILABLE:
            return
        self.hfont_ui = _GDI32.CreateFontW(-11, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, self.font_family)
        self.hfont_map = _GDI32.CreateFontW(-10, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0, self.font_family)
        tmp_dc = _GDI32.CreateCompatibleDC(0)
        if tmp_dc:
            sz = _SIZE()
            tm = _TEXTMETRICW()
            old_f = _GDI32.SelectObject(tmp_dc, self.hfont_ui)
            if _GDI32.GetTextExtentPoint32W(tmp_dc, "M" * 40, 40, ctypes.byref(sz)):
                self.ui_cw = max(4.0, sz.cx / 40.0)
            if _GDI32.GetTextMetricsW(tmp_dc, ctypes.byref(tm)):
                self.ui_lh = max(9, int(tm.tmHeight))
            _GDI32.SelectObject(tmp_dc, self.hfont_map)
            if _GDI32.GetTextExtentPoint32W(tmp_dc, "M" * 40, 40, ctypes.byref(sz)):
                self.map_cw = max(4.0, sz.cx / 40.0)
            if _GDI32.GetTextMetricsW(tmp_dc, ctypes.byref(tm)):
                self.map_lh = max(8, int(tm.tmHeight))
            _GDI32.SelectObject(tmp_dc, old_f)
            _GDI32.DeleteDC(tmp_dc)

    def _free_ov_cache(self):
        for dc, bmp, old_bmp, _bw, _bh in self._ov_cache.values():
            if dc:
                if old_bmp:
                    _GDI32.SelectObject(dc, old_bmp)
                if bmp:
                    _GDI32.DeleteObject(bmp)
                _GDI32.DeleteDC(dc)
        self._ov_cache.clear()

    def _get_overlay_bitmap(self, box_text, obg, ofg, use_map):
        key = (box_text, obg, ofg, use_map)
        entry = self._ov_cache.get(key)
        if entry is not None:
            return entry
        if len(self._ov_cache) >= 8:
            self._free_ov_cache()
        bw, bh = self.measure_box(box_text, use_map)
        dc = _GDI32.CreateCompatibleDC(self.hdc_mem)
        bmp = _GDI32.CreateCompatibleBitmap(self.hdc_mem, bw, bh)
        old_bmp = _GDI32.SelectObject(dc, bmp)
        rect = _RECT(0, 0, bw, bh)
        _USER32.FillRect(dc, ctypes.byref(rect), self._get_brush(obg))
        hfont = self.hfont_map if use_map else self.hfont_ui
        lh = self.map_lh if use_map else self.ui_lh
        _GDI32.SelectObject(dc, hfont)
        _GDI32.SetBkColor(dc, obg)
        _GDI32.SetTextColor(dc, ofg)
        _GDI32.SetBkMode(dc, OPAQUE)
        text_out = _GDI32.TextOutW
        ty = 3
        for ln in box_text.split("\n"):
            text_out(dc, 5, ty, ln, len(ln))
            ty += lh
        entry = (dc, bmp, old_bmp, bw, bh)
        self._ov_cache[key] = entry
        return entry

    def _free_bitmaps(self):
        self._free_ov_cache()
        if self.hdc_bg:
            if self.old_bmp_bg:
                _GDI32.SelectObject(self.hdc_bg, self.old_bmp_bg)
                self.old_bmp_bg = 0
            if self.hbmp_bg:
                _GDI32.DeleteObject(self.hbmp_bg)
                self.hbmp_bg = 0
            _GDI32.DeleteDC(self.hdc_bg)
            self.hdc_bg = 0
        if self.hdc_mem:
            if self.old_bmp_mem:
                _GDI32.SelectObject(self.hdc_mem, self.old_bmp_mem)
                self.old_bmp_mem = 0
            if self.hbmp_mem:
                _GDI32.DeleteObject(self.hbmp_mem)
                self.hbmp_mem = 0
            _GDI32.DeleteDC(self.hdc_mem)
            self.hdc_mem = 0

    def _ensure_surfaces(self):
        if self._destroyed or not GDI_AVAILABLE:
            return False
        if self.hdc_bg and self.hdc_mem and self._hwnd:
            return True
        hwnd = self._hwnd or self.widget.winfo_id()
        if not hwnd:
            return False
        self._hwnd = hwnd
        if self.hdc_bg and self.hdc_mem:
            return True
        hdc_win = _USER32.GetDC(hwnd)
        if not hdc_win:
            return False
        try:
            self.hdc_bg = _GDI32.CreateCompatibleDC(hdc_win)
            self.hbmp_bg = _GDI32.CreateCompatibleBitmap(hdc_win, self.width_px, self.height_px)
            self.old_bmp_bg = _GDI32.SelectObject(self.hdc_bg, self.hbmp_bg)

            self.hdc_mem = _GDI32.CreateCompatibleDC(hdc_win)
            self.hbmp_mem = _GDI32.CreateCompatibleBitmap(hdc_win, self.width_px, self.height_px)
            self.old_bmp_mem = _GDI32.SelectObject(self.hdc_mem, self.hbmp_mem)

            if self.hfont_main:
                _GDI32.SelectObject(self.hdc_bg, self.hfont_main)
                _GDI32.SelectObject(self.hdc_mem, self.hfont_main)
            for dc in (self.hdc_bg, self.hdc_mem):
                _GDI32.SetBkMode(dc, OPAQUE)
                _GDI32.SetBkColor(dc, self.bg_cr)
                _GDI32.SetTextColor(dc, self.fg_cr)
            self._fill_dc(self.hdc_bg, self.bg_cr)
            self._fill_dc(self.hdc_mem, self.bg_cr)
            return True
        finally:
            _USER32.ReleaseDC(hwnd, hdc_win)

    def _fill_dc(self, dc, colorref):
        rect = _RECT(0, 0, self.width_px, self.height_px)
        _USER32.FillRect(dc, ctypes.byref(rect), self._get_brush(colorref))

    def configure_grid(self, cols, rows, font_px, char_w, line_h, bg_hex, fg_hex):
        new_cw = max(1, int(round(char_w)))
        new_lh = max(1, int(round(line_h)))
        new_w = max(64, cols * new_cw + self.PAD_X * 2)
        new_h = max(64, rows * new_lh + self.PAD_Y * 2)

        size_changed = (new_w != self.width_px or new_h != self.height_px)
        font_changed = (font_px != self.font_px or not self.hfont_main)

        self.cols = cols
        self.rows = rows
        self.char_w = new_cw
        self.line_h = new_lh
        self.font_px = font_px
        self.bg_hex = bg_hex
        self.fg_hex = fg_hex
        self.bg_cr = hex_to_colorref(bg_hex)
        self.fg_cr = hex_to_colorref(fg_hex)

        if size_changed:
            self.width_px = new_w
            self.height_px = new_h
            self._free_bitmaps()
        self.widget.configure(width=self.width_px, height=self.height_px, bg=bg_hex)
        self._sync_scrollbars()

        if font_changed and GDI_AVAILABLE:
            new_f = _GDI32.CreateFontW(-font_px, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0, self.font_family)
            if self.hdc_bg:
                _GDI32.SelectObject(self.hdc_bg, new_f)
            if self.hdc_mem:
                _GDI32.SelectObject(self.hdc_mem, new_f)
            if self.hfont_main:
                _GDI32.DeleteObject(self.hfont_main)
            self.hfont_main = new_f

        if self.hdc_bg and self.hdc_mem:
            for dc in (self.hdc_bg, self.hdc_mem):
                _GDI32.SetBkColor(dc, self.bg_cr)
                _GDI32.SetTextColor(dc, self.fg_cr)
                _GDI32.SetBkMode(dc, OPAQUE)

    def _paint_bg_surface(self):
        dc = self.hdc_bg
        _GDI32.SelectObject(dc, self.hfont_main)
        _GDI32.SetBkColor(dc, self.bg_cr)
        _GDI32.SetTextColor(dc, self.fg_cr)
        _GDI32.SetBkMode(dc, OPAQUE)
        self._fill_dc(dc, self.bg_cr)

        text_out = _GDI32.TextOutW
        px = self.PAD_X
        py = self.PAD_Y
        lh = self.line_h
        for r, ln in enumerate(self.bg_lines):
            text_out(dc, px, py + r * lh, ln, len(ln))

    def set_background_lines(self, lines):
        self.bg_lines = list(lines)
        self.last_dirty_spans = []
        self._loading_msg = None
        if not self._ensure_surfaces():
            return
        self._paint_bg_surface()
        _GDI32.BitBlt(self.hdc_mem, 0, 0, self.width_px, self.height_px, self.hdc_bg, 0, 0, SRCCOPY)
        self.present()

    def set_loading_message(self, message):
        self.bg_lines = []
        self.last_dirty_spans = []
        self.last_overlays = ()
        self._loading_msg = message
        if not self._ensure_surfaces():
            return
        self._fill_dc(self.hdc_bg, self.bg_cr)
        self._fill_dc(self.hdc_mem, self.bg_cr)
        if message and self.hfont_ui:
            dc = self.hdc_mem
            _GDI32.SelectObject(dc, self.hfont_ui)
            _GDI32.SetBkColor(dc, self.bg_cr)
            _GDI32.SetTextColor(dc, self.fg_cr)
            _GDI32.SetBkMode(dc, OPAQUE)
            _GDI32.TextOutW(dc, 18, 18, message, len(message))
            _GDI32.SelectObject(dc, self.hfont_main)
        self.present()

    def measure_box(self, box_text, use_map_font=False):
        lines = box_text.split("\n")
        max_len = max((len(ln) for ln in lines), default=1)
        cw = self.map_cw if use_map_font else self.ui_cw
        lh = self.map_lh if use_map_font else self.ui_lh
        return int(max_len * cw) + 10, len(lines) * lh + 6

    def cell_to_pixel(self, col_f, row_f):
        return self.PAD_X + col_f * self.char_w, self.PAD_Y + row_f * self.line_h

    def render_frame(self, dirty_spans, overlays=()):
        """Kompositterer kun endrede tekstspenn + ASCII-overlegg til hdc_mem og presenterer med ett BitBlt."""
        self.last_dirty_spans = dirty_spans
        self.last_overlays = overlays
        was_missing = not (self.hdc_bg and self.hdc_mem)
        if not self._ensure_surfaces():
            return
        if was_missing and self.bg_lines:
            self._paint_bg_surface()

        dc = self.hdc_mem
        _GDI32.BitBlt(dc, 0, 0, self.width_px, self.height_px, self.hdc_bg, 0, 0, SRCCOPY)

        if dirty_spans:
            _GDI32.SelectObject(dc, self.hfont_main)
            _GDI32.SetBkColor(dc, self.bg_cr)
            _GDI32.SetTextColor(dc, self.fg_cr)
            _GDI32.SetBkMode(dc, OPAQUE)
            text_out = _GDI32.TextOutW
            px = self.PAD_X
            py = self.PAD_Y
            cw = self.char_w
            lh = self.line_h
            for r, c0, seg in dirty_spans:
                text_out(dc, px + c0 * cw, py + r * lh, seg, len(seg))

        if overlays:
            bit_blt = _GDI32.BitBlt
            for box_text, ox, oy, obg_hex, ofg_hex, use_map in overlays:
                obg = hex_to_colorref(obg_hex)
                ofg = hex_to_colorref(ofg_hex)
                ov_dc, _ov_bmp, _ov_old, bw, bh = self._get_overlay_bitmap(box_text, obg, ofg, use_map)
                bit_blt(dc, ox, oy, bw, bh, ov_dc, 0, 0, SRCCOPY)

        self.present()

    def present(self):
        if self._destroyed or not self.hdc_mem:
            return
        hwnd = self._hwnd or self.widget.winfo_id()
        if not hwnd:
            return
        self._hwnd = hwnd
        hdc_win = _USER32.GetDC(hwnd)
        if not hdc_win:
            return
        try:
            vw = min(self.view_w, self.width_px - self.scroll_x)
            vh = min(self.view_h, self.height_px - self.scroll_y)
            if vw > 0 and vh > 0:
                _GDI32.BitBlt(hdc_win, 0, 0, vw, vh, self.hdc_mem, self.scroll_x, self.scroll_y, SRCCOPY)
            if self.view_w > vw:
                rect = _RECT(vw, 0, self.view_w, self.view_h)
                _USER32.FillRect(hdc_win, ctypes.byref(rect), self._get_brush(self.bg_cr))
            if self.view_h > vh:
                rect = _RECT(0, vh, self.view_w, self.view_h)
                _USER32.FillRect(hdc_win, ctypes.byref(rect), self._get_brush(self.bg_cr))
        finally:
            _USER32.ReleaseDC(hwnd, hdc_win)

    def capture_dib_rgb(self):
        """Leser ut ekte GDI ClearType RGB-piksler fra hdc_mem som (width, height, rgb_bytes) for inspeksjon."""
        if not GDI_AVAILABLE or not self.hdc_mem or not self.hbmp_mem:
            return None
        w, h = self.width_px, self.height_px
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB
        buf = (ctypes.c_ubyte * (w * h * 4))()
        got = _GDI32.GetDIBits(self.hdc_mem, self.hbmp_mem, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if not got:
            return None
        raw = bytes(buf)
        rgb = bytearray(w * h * 3)
        rgb[0::3] = raw[2::4]
        rgb[1::3] = raw[1::4]
        rgb[2::3] = raw[0::4]
        return w, h, bytes(rgb)

    def get_frame_lines(self):
        """Returnerer siste komplette 7-bits ASCII-bilde som liste av tekstlinjer (for test/verifisering)."""
        lines = list(self.bg_lines)
        if not lines or not self.last_dirty_spans:
            return lines
        edited = {}
        for r, c0, seg in self.last_dirty_spans:
            if 0 <= r < len(lines):
                buf = edited.get(r)
                if buf is None:
                    buf = list(lines[r])
                    edited[r] = buf
                end_c = min(len(buf), c0 + len(seg))
                buf[c0:end_c] = list(seg[: end_c - c0])
        for r, buf in edited.items():
            lines[r] = "".join(buf)
        return lines

    def _on_configure(self, event):
        self.view_w = max(1, int(event.width))
        self.view_h = max(1, int(event.height))
        self._sync_scrollbars()
        self.present()

    def _on_expose(self, _event=None):
        if self._destroyed:
            return
        if not self.hdc_mem:
            if self.bg_lines:
                if self._ensure_surfaces():
                    self._paint_bg_surface()
                    self.render_frame(self.last_dirty_spans, self.last_overlays)
                return
            if self._loading_msg is not None:
                self.set_loading_message(self._loading_msg)
                return
        self.present()

    def _on_destroy(self, _event=None):
        self.destroy_gdi()

    def destroy_gdi(self):
        if self._destroyed:
            return
        self._destroyed = True
        if not GDI_AVAILABLE:
            return
        self._free_bitmaps()
        for f in (self.hfont_main, self.hfont_ui, self.hfont_map):
            if f:
                _GDI32.DeleteObject(f)
        self.hfont_main = 0
        self.hfont_ui = 0
        self.hfont_map = 0
        for br in self.brush_cache.values():
            if br:
                _GDI32.DeleteObject(br)
        self.brush_cache.clear()
