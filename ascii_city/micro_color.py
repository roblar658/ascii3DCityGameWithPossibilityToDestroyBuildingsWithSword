"""Kalibrert GDI ClearType 2px mikro-ASCII fargemotor for 3D Natt-ASCII Storby (100% svart-hvitt, null blinking).

Naar programmet gaar inn i GDI Mikro-Farge 2px modus ([C] eller --micro):
  1. Skriften zoomes ut til 2 px, mens ASCII-rutenettet skaleres opp (f.eks. 1005x200 i stedet for 504x150)
     slik at hele skjermen beholder eksakt samme fulle pikselstoerrelse og utsnitt uten aa krympe.
  2. Alle 95 synlige 7-bits ASCII-tegn (32..126) maales i ren #ffffff paa #000000 via Windows GDI
     (ca. 4 ms, kun standardbiblioteket; med forhaandskalibrert Consolas 2px-fallback paa andre OS).
  3. En kombinatorisk nullsum-opponent-loeser velger optimale 4-tegns, 2-tegns eller 1-tegns ASCII-sekvenser
     over 32 lysstyrkenivaaer for 8 maalfarger (0: Noytral S/H .. 7: Lilla), og oversetter hele lerretet i
     4 C-raske bytes.translate()-kall i et null-Moire 2x2 sjakkbrettmoenster (< 1 ms per oppdatering).
"""

import colorsys
import ctypes
from ctypes import wintypes
import math
import sys

try:
    import numpy as _np
except Exception:
    _np = None

from .math3d import clamp01

# 8 material-ID-er i 3D-storbyen (pakkes i 1 byte: (mat << 5) | q, der mat=7 klemmer q til 0..29)
MAT_SKY = 0       # Nattehimmel, maane, stjerner, morkt refleksjonsglass
MAT_STREET = 1    # Asfalt, fortau, veimerker, gulv/tak inne
MAT_BUILDING = 2  # Bygningsfasader, tak, gesimser, innvendige vegger og treverk
MAT_LIGHT = 3     # Opplyste vinduer, gatelykter, portlys, takklokke, taklamper, gnister
MAT_NATURE = 4    # Plantekasser, benker, trekasser, tepper og bokhyller
MAT_EMBER = 5     # Raserte 3D-ruiner, ulmende glor, flygende murstein, skadeblink
MAT_NPC = 6       # 120+ innbyggere i gatene og inne i bygningene
MAT_PLAYER = 7    # Spillerfiguren og det 10x kjempesverdet

MATERIAL_NAMES = (
    "Himmel/Glass",
    "Gate/Fortau",
    "Bygning/Mur",
    "Lys/Vindu",
    "Planter/Dekor",
    "Ruin/Gloer",
    "Innbyggere",
    "Spiller/Sverd",
)

COLOR_PRESET_NAMES = (
    "Noytral (S/H)",
    "Roed (Gloer)",
    "Oransje (Mur)",
    "Gul (Lys)",
    "Groenn (Park)",
    "Cyan (Neon)",
    "Blaa (Natt)",
    "Lilla (Folk)",
)

# Standard natt-storby fargeoppsett i GDI Mikro-Farge 2px modus (alle i 100% S/H ASCII)
DEFAULT_CITY_COLORS = (
    6,  # MAT_SKY      -> Blaa (dyp midnattsblaa stjernehimmel)
    0,  # MAT_STREET   -> Noytral S/H (skarp mork asfalt & fortau uten fargekollisjon)
    2,  # MAT_BUILDING -> Oransje (varm gatelykt-opplyst tegl/steinmur)
    3,  # MAT_LIGHT    -> Gul (gyllent lys i vinduer, gatelykter og gnister)
    4,  # MAT_NATURE   -> Groenn (plantekasser, tepper og dekor)
    1,  # MAT_EMBER    -> Roed (raserte ruiner, ulmende glor og skade)
    7,  # MAT_NPC      -> Lilla (tydelige innbyggere i gatene)
    5,  # MAT_PLAYER   -> Cyan (skarp spillerfigur og lysende 10x virvelsverd)
)

# Materialspesifikk tonekurve for natt-storbyen: (scale, gamma, bias)
# Tilpasset mork nattbelysning saa bygninger, gater, himmel og glod blir tydelige paa rent #000000
CITY_MICRO_MAT_TONE = (
    (1.00, 0.66, 0.08),  # MAT_SKY: synlig midnattsblaa nattehimmel med skyer og stjerner
    (1.00, 0.72, 0.05),  # MAT_STREET: klar mork asfalt, fotgjengerfelt og fortau
    (1.00, 0.68, 0.09),  # MAT_BUILDING: varm opplyst stein-/teglfasade med dybde
    (1.00, 0.78, 0.14),  # MAT_LIGHT: lyssterke gyldne vinduer, lykter og gnister
    (1.00, 0.66, 0.12),  # MAT_NATURE: tydelig smaragdgroenne planter og tepper
    (1.00, 0.70, 0.14),  # MAT_EMBER: dramatiske roede ruiner og ulmende glor
    (1.00, 0.68, 0.14),  # MAT_NPC: lett synlige innbyggere i hele gaten
    (1.00, 0.70, 0.16),  # MAT_PLAYER: skarp cyan spiller og straalende 10x kjempesverd
)

# 5 valgbare sekvensstrategier i GDI Mikro-Farge modus (sykles med [B]/[N])
MICRO_SEQUENCE_STYLES = (
    ("Balansert 4-sjakk",  "balanced4"),
    ("Maks Farge 4-sjakk", "vivid4"),
    ("Dyp Kontrast",       "contrast4"),
    ("2-tegn Par",         "pair2"),
    ("Enkelttegn 1-glyf",  "single1"),
)

# Pakkede spesialkoder i 1-byte buffer:
#   0..223   : mat in 0..6, q in 0..31 -> (mat << 5) | q
#   224..253 : mat == 7,    q in 0..29 -> (7 << 5) | min(29, q)
#   254      : GAP_CODE (' ')
#   255      : NEWLINE_CODE ('\n')
GAP_CODE = 254
NEWLINE_CODE = 255


def pack_mat_lum_byte(mat_id, lum_byte):
    """Pakker (mat_id in 0..7, lum_byte in 0..255) inn i én sikker byte 0..253."""
    q = lum_byte >> 3
    if mat_id == 7 and q > 29:
        q = 29
    return (mat_id << 5) | q


# Maalfarge-spesifikasjon for ClearType nullsum-opponent-loeseren:
#   color_idx -> (target_hue_deg or None, cap_lum, chroma_weight, max_orth_ratio)
_COLOR_SOLVER_SPECS = {
    0: (None,  72.0, 0.00, 0.00),  # Noytral (S/H) - strengt null fargestikk (R == G == B)
    1: (0.0,   66.0, 1.35, 0.28),  # Roed
    2: (32.0,  74.0, 1.25, 0.30),  # Oransje
    3: (60.0,  74.0, 1.25, 0.26),  # Gul
    4: (120.0, 74.0, 1.40, 0.25),  # Groenn
    5: (180.0, 74.0, 1.05, 0.25),  # Cyan
    6: (224.0, 58.0, 1.45, 0.26),  # Blaa (ren kobolt/midnattsblaa uten lilla drift)
    7: (294.0, 62.0, 1.35, 0.28),  # Lilla
}

# Forhaandskalibrert Consolas 2px ClearType RGB-profil (fallback dersom GDI/ClearType ikke er tilgjengelig)
CONSOLAS_2PX_FALLBACK_PROFILE = {
    32: (0.0, 0.0, 0.0),
    33: (19.3, 19.3, 38.7),
    34: (0.0, 19.3, 19.3),
    35: (48.0, 48.0, 34.0),
    36: (67.3, 67.3, 53.3),
    37: (67.3, 67.3, 67.3),
    38: (67.3, 67.3, 67.3),
    39: (0.0, 0.0, 19.3),
    40: (19.3, 19.3, 19.3),
    42: (19.3, 38.7, 38.7),
    43: (48.0, 34.0, 48.0),
    44: (19.3, 19.3, 0.0),
    45: (19.3, 19.3, 19.3),
    46: (0.0, 0.0, 19.3),
    48: (48.0, 48.0, 48.0),
    50: (34.0, 34.0, 19.3),
    51: (34.0, 34.0, 34.0),
    56: (34.0, 48.0, 48.0),
    58: (0.0, 0.0, 19.3),
    59: (38.7, 38.7, 19.3),
    63: (38.7, 38.7, 38.7),
    64: (99.3, 111.7, 99.3),
    65: (60.7, 48.0, 48.0),
    77: (48.0, 48.0, 48.0),
    80: (48.0, 34.0, 34.0),
    81: (53.3, 53.3, 53.3),
    88: (48.0, 34.0, 34.0),
    90: (19.3, 34.0, 19.3),
    91: (58.0, 58.0, 58.0),
    99: (19.3, 34.0, 34.0),
    105: (19.3, 34.0, 19.3),
    123: (19.3, 58.0, 58.0),
    124: (19.3, 38.7, 38.7),
    125: (72.7, 58.0, 38.7),
}


def measure_cleartype_profile(font_family, font_px=2):
    """Maaler faktisk ClearType RGB-respons for alle 7-bits ASCII-tegn (32..126) via Windows GDI."""
    if sys.platform != "win32":
        return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False

    try:
        gdi32 = ctypes.windll.gdi32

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

        class _BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        w_px = 80
        h_px = max(4, font_px + 2)
        hdc = gdi32.CreateCompatibleDC(0)
        if not hdc:
            return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False

        hbmp = 0
        hfont = 0
        old_bmp = 0
        old_font = 0
        try:
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w_px
            bmi.bmiHeader.biHeight = -h_px
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            bits = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), 0, 0)
            if not hbmp or not bits.value:
                return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False
            old_bmp = gdi32.SelectObject(hdc, hbmp)
            # quality=0 (DEFAULT_QUALITY) matcher eksakt Tk paa Windows
            hfont = gdi32.CreateFontW(-font_px, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0, font_family)
            if not hfont:
                return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False
            old_font = gdi32.SelectObject(hdc, hfont)
            gdi32.SetBkColor(hdc, 0x000000)
            gdi32.SetTextColor(hdc, 0xFFFFFF)
            gdi32.SetBkMode(hdc, 2)

            prof = {}
            max_chroma = 0.0
            row_count = font_px + 1
            x0, x1 = 8, 56
            sample_cnt = float(row_count * (x1 - x0))
            buf_size = w_px * h_px * 4

            for code in range(32, 127):
                s = chr(code) * 64
                gdi32.TextOutW(hdc, 0, 0, s, len(s))
                raw = ctypes.string_at(bits.value, buf_size)
                sr = sg = sb = 0
                for y in range(row_count):
                    base = y * w_px * 4
                    for x in range(x0, x1):
                        o = base + (x << 2)
                        sb += raw[o]
                        sg += raw[o + 1]
                        sr += raw[o + 2]
                r_m = sr / sample_cnt
                g_m = sg / sample_cnt
                b_m = sb / sample_cnt
                prof[code] = (r_m, g_m, b_m)
                ch = max(r_m, g_m, b_m) - min(r_m, g_m, b_m)
                if ch > max_chroma:
                    max_chroma = ch

            if max_chroma < 4.0:
                return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False
            return prof, True
        finally:
            if old_font:
                gdi32.SelectObject(hdc, old_font)
            if hfont:
                gdi32.DeleteObject(hfont)
            if old_bmp:
                gdi32.SelectObject(hdc, old_bmp)
            if hbmp:
                gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc)
    except Exception:
        return dict(CONSOLAS_2PX_FALLBACK_PROFILE), False


def _unit_chroma_dir(hdeg):
    tr, tg, tb = colorsys.hsv_to_rgb(hdeg / 360.0, 1.0, 1.0)
    tm = (tr + tg + tb) / 3.0
    dr, dg, db = tr - tm, tg - tm, tb - tm
    dl = math.sqrt(dr * dr + dg * dg + db * db) or 1.0
    return dr / dl, dg / dl, db / dl


def _deduplicate_glyphs(prof):
    preferred_order = list(
        " .,:;'\"`!|{}*+#$@%[]()_-=~<>0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz/\\?&^"
    )
    pref_rank = {ord(ch): i for i, ch in enumerate(preferred_order)}
    by_rgb = {}
    for code, (r, g, b) in prof.items():
        if code < 32 or code > 126:
            continue
        key = (round(r, 1), round(g, 1), round(b, 1))
        prev = by_rgb.get(key)
        if prev is None or pref_rank.get(code, 999) < pref_rank.get(prev, 999):
            by_rgb[key] = code

    unique = [(code, prof[code]) for code in by_rgb.values()]
    unique.sort(key=lambda u: (0.299 * u[1][0] + 0.587 * u[1][1] + 0.114 * u[1][2], pref_rank.get(u[0], 999)))
    return unique


def _solve_ramp_for_color(combos, gray_combos, cid, style_key):
    hdeg, cap_l, base_cw, max_orth_ratio = _COLOR_SOLVER_SPECS[cid]

    if hdeg is None:
        pool = gray_combos
        max_l = max(cb[0] for cb in pool)
        eff_cap = min(max_l, cap_l)
        gamma_s = 1.18 if style_key == "contrast4" else 1.0
        ramp = []
        for q in range(32):
            if q == 0:
                ramp.append((32, 32, 32, 32))
                continue
            tl = ((q / 31.0) ** gamma_s) * eff_cap
            best = min(pool, key=lambda cb: abs(cb[0] - tl) + cb[8] * 0.04)
            ramp.append(best[9])
        return tuple(ramp)

    tr, tg, tb = _unit_chroma_dir(hdeg)

    if style_key == "vivid4":
        cw = base_cw * 1.45
        lum_w = 1.25
        eff_cap_mult = 0.92
        gamma_s = 1.00
    elif style_key == "contrast4":
        cw = base_cw * 1.20
        lum_w = 1.45
        eff_cap_mult = 1.00
        gamma_s = 1.22
    else:
        cw = base_cw * 0.92
        lum_w = 1.65
        eff_cap_mult = 1.02
        gamma_s = 1.00

    good = []
    for cb in combos:
        lum, r, g, b, cr, cg, cbv, c_norm, spread, seq = cb
        proj = cr * tr + cg * tg + cbv * tb
        orth_sq = max(0.0, c_norm * c_norm - proj * proj)
        orth = math.sqrt(orth_sq)
        if lum < 0.1 or (proj > 0.35 and orth <= proj * max_orth_ratio + 0.9):
            good.append((lum, proj, orth, spread, seq))

    if len(good) < 4:
        good = []
        for cb in combos:
            lum, r, g, b, cr, cg, cbv, c_norm, spread, seq = cb
            proj = cr * tr + cg * tg + cbv * tb
            orth = math.sqrt(max(0.0, c_norm * c_norm - proj * proj))
            if lum < 0.1 or proj >= -0.5:
                good.append((lum, proj, orth, spread, seq))

    max_l = max(item[0] for item in good)
    eff_cap = min(max_l, cap_l * eff_cap_mult)
    ramp = []
    for q in range(32):
        if q == 0:
            ramp.append((32, 32, 32, 32))
            continue
        t = q / 31.0
        tl = (t ** gamma_s) * eff_cap
        if style_key == "balanced4" and t > 0.75:
            local_cw = cw * (1.0 - 0.55 * ((t - 0.75) / 0.25))
            local_lw = lum_w * 1.25
        else:
            local_cw = cw
            local_lw = lum_w
        best = min(
            good,
            key=lambda item: abs(item[0] - tl) * local_lw + item[2] * 5.2 - item[1] * local_cw + item[3] * 0.045,
        )
        ramp.append(best[4])
    return tuple(ramp)


class CityMaterialStyle:
    """Konfigurasjon av maalfarge og sekvensstrategi for ett av de 8 storbymaterialene."""

    __slots__ = ("mat_id", "color_idx", "style_idx", "col_phase", "row_skip")

    def __init__(self, mat_id, color_idx):
        self.mat_id = mat_id
        self.color_idx = color_idx % 8
        self.style_idx = 0
        self.col_phase = 0
        self.row_skip = 1


class CityMicroPalette:
    """Holder 8 storbymaterialer, fargestyrke og versjonering for GDI Mikro-Farge 2px modus."""

    def __init__(self):
        self.styles = [CityMaterialStyle(m, DEFAULT_CITY_COLORS[m]) for m in range(8)]
        self.strength = 1.00  # 0.0 = ren graaskala, 1.0 = full kalibrert ClearType-farge
        self.version = 1
        self.pack_version = 1

    def set_material_color(self, mat_id, color_idx):
        targets = self.styles if mat_id is None else (self.styles[mat_id],)
        for st in targets:
            st.color_idx = color_idx % 8
        self.version += 1

    def cycle_style(self, mat_id, delta):
        n = len(MICRO_SEQUENCE_STYLES)
        targets = self.styles if mat_id is None else (self.styles[mat_id],)
        for st in targets:
            st.style_idx = (st.style_idx + delta) % n
        self.version += 1

    def adjust_phase(self, mat_id, delta):
        targets = self.styles if mat_id is None else (self.styles[mat_id],)
        for st in targets:
            st.col_phase = (st.col_phase + delta) % 4
        self.version += 1

    def toggle_row_skip(self, mat_id):
        targets = self.styles if mat_id is None else (self.styles[mat_id],)
        for st in targets:
            st.row_skip = 2 if st.row_skip == 1 else 1
        self.pack_version += 1
        self.version += 1

    def adjust_strength(self, delta):
        self.strength = max(0.0, min(1.0, round(self.strength + delta, 2)))
        self.version += 1

    def reset_defaults(self):
        for m in range(8):
            st = self.styles[m]
            st.color_idx = DEFAULT_CITY_COLORS[m]
            st.style_idx = 0
            st.col_phase = 0
            st.row_skip = 1
        self.strength = 1.00
        self.pack_version += 1
        self.version += 1

    def pack_buffer(self, lum_bytes, mat_bytes, rows, cols):
        """Pakker (mat, lum) inn i en flat bytebuffer med linjeskift (lengde (cols + 1) * rows)."""
        row_skips = [st.row_skip for st in self.styles]
        no_skip = all(rs == 1 for rs in row_skips)

        if _np is not None:
            lum_arr = _np.frombuffer(lum_bytes, dtype=_np.uint8).reshape(rows, cols)
            mat_arr = _np.frombuffer(mat_bytes, dtype=_np.uint8).reshape(rows, cols)
            q = lum_arr >> 3
            q = _np.where((mat_arr == 7) & (q > 29), _np.uint8(29), q)
            packed = ((mat_arr << 5) | q).astype(_np.uint8)
            if not no_skip:
                skip_lut = _np.array([rs > 1 for rs in row_skips], dtype=_np.bool_)
                packed[1::2] = _np.where(skip_lut[mat_arr[1::2]], _np.uint8(GAP_CODE), packed[1::2])
            out_arr = _np.empty((rows, cols + 1), dtype=_np.uint8)
            out_arr[:, :cols] = packed
            out_arr[:, cols] = NEWLINE_CODE
            return out_arr.tobytes()

        out = bytearray((cols + 1) * rows)
        dst = 0
        src = 0

        if no_skip:
            for _r in range(rows):
                for _c in range(cols):
                    m = mat_bytes[src]
                    q = lum_bytes[src] >> 3
                    if m == 7 and q > 29:
                        q = 29
                    out[dst] = (m << 5) | q
                    src += 1
                    dst += 1
                out[dst] = NEWLINE_CODE
                dst += 1
            return bytes(out)

        for r in range(rows):
            r_odd = r & 1
            for _c in range(cols):
                m = mat_bytes[src]
                if row_skips[m] > 1 and r_odd:
                    out[dst] = GAP_CODE
                else:
                    q = lum_bytes[src] >> 3
                    if m == 7 and q > 29:
                        q = 29
                    out[dst] = (m << 5) | q
                src += 1
                dst += 1
            out[dst] = NEWLINE_CODE
            dst += 1
        return bytes(out)


class CityMicroColorEngine:
    """Kalibrert GDI ClearType-sekvensmotor med lat loesing per strategi for lynrask aktivering."""

    def __init__(self, font_family="Consolas", font_px=2):
        self.font_family = font_family
        self.font_px = font_px
        self.is_live_calibrated = False
        self.profile = {}
        self._pools = {}
        self._ramps_cache = {}  # style_idx -> tuple[8] av 32-elementers 4-tupler
        self.calibrate(font_family, font_px)

    def calibrate(self, font_family, font_px=2):
        self.font_family = font_family
        self.font_px = font_px
        self.profile, self.is_live_calibrated = measure_cleartype_profile(font_family, font_px)
        self._ramps_cache.clear()

        unique = _deduplicate_glyphs(self.profile)
        n = len(unique)
        codes = [u[0] for u in unique]
        rgbs = [u[1] for u in unique]
        lums = [0.299 * r + 0.587 * g + 0.114 * b for (r, g, b) in rgbs]
        is_pure_gray = [(max(r, g, b) - min(r, g, b)) < 0.5 for (r, g, b) in rgbs]

        combos1, gray1 = [], []
        for i in range(n):
            r, g, b = rgbs[i]
            m = (r + g + b) / 3.0
            cr, cg, cb = r - m, g - m, b - m
            cn = math.sqrt(cr * cr + cg * cg + cb * cb)
            ci = codes[i]
            e = (lums[i], r, g, b, cr, cg, cb, cn, 0.0, (ci, ci, ci, ci))
            combos1.append(e)
            if is_pure_gray[i]:
                gray1.append(e)

        combos2, gray2 = [], []
        for i in range(n):
            r0, g0, b0 = rgbs[i]
            l0 = lums[i]
            ci = codes[i]
            gi = is_pure_gray[i]
            for j in range(i, n):
                r = (r0 + rgbs[j][0]) * 0.5
                g = (g0 + rgbs[j][1]) * 0.5
                b = (b0 + rgbs[j][2]) * 0.5
                m = (r + g + b) / 3.0
                cr, cg, cb = r - m, g - m, b - m
                cn = math.sqrt(cr * cr + cg * cg + cb * cb)
                cj = codes[j]
                e = ((l0 + lums[j]) * 0.5, r, g, b, cr, cg, cb, cn, lums[j] - l0, (ci, cj, ci, cj))
                combos2.append(e)
                if gi and is_pure_gray[j]:
                    gray2.append(e)

        combos4, gray4 = [], []
        for i in range(n):
            r0, g0, b0 = rgbs[i]
            l0 = lums[i]
            c0 = codes[i]
            gi = is_pure_gray[i]
            for j in range(i, n):
                r1 = r0 + rgbs[j][0]
                g1 = g0 + rgbs[j][1]
                b1 = b0 + rgbs[j][2]
                c1 = codes[j]
                gij = gi and is_pure_gray[j]
                for k in range(j, n):
                    r2 = r1 + rgbs[k][0]
                    g2 = g1 + rgbs[k][1]
                    b2 = b1 + rgbs[k][2]
                    c2 = codes[k]
                    gijk = gij and is_pure_gray[k]
                    for l in range(k, n):
                        r = (r2 + rgbs[l][0]) * 0.25
                        g = (g2 + rgbs[l][1]) * 0.25
                        b = (b2 + rgbs[l][2]) * 0.25
                        lum = 0.299 * r + 0.587 * g + 0.114 * b
                        m = (r + g + b) / 3.0
                        cr, cg, cb = r - m, g - m, b - m
                        cn = math.sqrt(cr * cr + cg * cg + cb * cb)
                        e = (lum, r, g, b, cr, cg, cb, cn, lums[l] - l0, (c0, codes[l], c2, c1))
                        combos4.append(e)
                        if gijk and is_pure_gray[l]:
                            gray4.append(e)

        if not gray1:
            gray1 = combos1
        if not gray2:
            gray2 = combos2
        if not gray4:
            gray4 = combos4

        self._pools = {
            "balanced4": (combos4, gray4),
            "vivid4": (combos4, gray4),
            "contrast4": (combos4, gray4),
            "pair2": (combos2, gray2),
            "single1": (combos1, gray1),
        }
        # Forhaandsloes kun standard-strategien (balanced4) med en gang (~120 ms!)
        self._ensure_style(0)

    def _ensure_style(self, style_idx):
        s_idx = style_idx % len(MICRO_SEQUENCE_STYLES)
        cached = self._ramps_cache.get(s_idx)
        if cached is not None:
            return cached
        _lbl, skey = MICRO_SEQUENCE_STYLES[s_idx]
        pool, gpool = self._pools[skey]
        ramps = tuple(_solve_ramp_for_color(pool, gpool, cid, skey) for cid in range(8))
        self._ramps_cache[s_idx] = ramps
        return ramps

    def build_phase_luts(self, palette):
        """Bygger 4 stk. 256-bytes LUT-tabeller (fase 0..3) for 2x2 sjakkbrett-translate."""
        luts = [bytearray([32] * 256) for _ in range(4)]
        for k in range(4):
            luts[k][GAP_CODE] = 32
            luts[k][NEWLINE_CODE] = 10

        sat_blend = clamp01(palette.strength)
        for m in range(8):
            st = palette.styles[m]
            ramps = self._ensure_style(st.style_idx)
            color_ramp = ramps[st.color_idx]
            gray_ramp = ramps[0]
            sc, gm, bi = CITY_MICRO_MAT_TONE[m]
            ph = st.col_phase & 3
            base = m << 5
            max_q = 29 if m == 7 else 31
            inv_q = 1.0 / float(max_q)

            for q in range(max_q + 1):
                base_l = (q * inv_q) * sc
                if base_l <= 0.0:
                    qi = 0
                else:
                    val = clamp01((base_l ** gm) + bi)
                    qi = int(val * 31.0 + 0.5)

                c_seq = color_ramp[qi]
                if sat_blend >= 0.99 or st.color_idx == 0:
                    seq = c_seq
                elif sat_blend <= 0.01:
                    seq = gray_ramp[qi]
                else:
                    g_seq = gray_ramp[qi]
                    n_col = int(sat_blend * 4.0 + 0.5)
                    if n_col <= 0:
                        seq = g_seq
                    elif n_col == 1:
                        seq = (c_seq[0], g_seq[1], g_seq[2], g_seq[3])
                    elif n_col == 2:
                        seq = (c_seq[0], g_seq[1], c_seq[2], g_seq[3])
                    elif n_col == 3:
                        seq = (c_seq[0], c_seq[1], c_seq[2], g_seq[3])
                    else:
                        seq = c_seq

                slot = base | q
                luts[0][slot] = seq[ph & 3]
                luts[1][slot] = seq[(1 + ph) & 3]
                luts[2][slot] = seq[(2 + ph) & 3]
                luts[3][slot] = seq[(3 + ph) & 3]

        return tuple(bytes(t) for t in luts)

    @staticmethod
    def translate_frame(packed_bytes, phase_luts):
        """Oversetter hele skjermen i 4 C-raske translate()-kall (2x2 sjakkbrett naar stride % 4 == 2)."""
        out = bytearray(len(packed_bytes))
        t0 = packed_bytes.translate(phase_luts[0])
        t1 = packed_bytes.translate(phase_luts[1])
        t2 = packed_bytes.translate(phase_luts[2])
        t3 = packed_bytes.translate(phase_luts[3])
        out[0::4] = t0[0::4]
        out[1::4] = t1[1::4]
        out[2::4] = t2[2::4]
        out[3::4] = t3[3::4]
        return bytes(out)

    def sample_sequence_text(self, style, q=16):
        ramps = self._ensure_style(style.style_idx)
        seq = ramps[style.color_idx][max(0, min(31, q))]
        return "".join(chr(c) for c in seq)

    def render_micro_legend(self, width, style_idx=0):
        ramps = self._ensure_style(style_idx)
        w = max(240, min(width, 1005))
        n_cols = 8
        seg_w = max(24, w // n_cols)
        lines = []
        for r in range(6):
            r_shift = (r & 1) * 2
            row_chars = []
            for cid in range(n_cols):
                ramp = ramps[cid]
                inner = seg_w - 2
                for c in range(inner):
                    q = max(4, min(30, int(4 + 26 * (c / max(1, inner - 1)))))
                    seq = ramp[q]
                    row_chars.append(chr(seq[(c + r_shift) & 3]))
                row_chars.append("  ")
            lines.append("".join(row_chars))
        return "\n".join(lines)
