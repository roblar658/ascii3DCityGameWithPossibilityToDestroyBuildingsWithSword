"""Interaktivt morkt natt-Tkinter-vindu: 1 024 bygninger, 120+ folk, interioer, HP, sverd, 10x virvelangrep og GDI Mikro-Farge 2px."""

from collections import OrderedDict
import math
import os
import textwrap
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

from .character import composite_actors_into_rows, composite_actors_spans, project_point_to_grid
from .city_gen import CELL_SIZE, CITY_SIZE, GRID_N, SIDEWALK_Y, SPAWN_GX, SPAWN_GZ, CityGrid
from .exterior_scene import build_street_camera, pick_exterior_camera_zone
from .gdi_viewport import GDI_AVAILABLE, GdiAsciiViewport
from .interior_scene import InteriorRoomScene, build_interior_camera
from .math3d import ascii_hp_bar
from .micro_color import (
    COLOR_PRESET_NAMES,
    MATERIAL_NAMES,
    MICRO_SEQUENCE_STYLES,
    CityMicroColorEngine,
    CityMicroPalette,
)
from .npcs import CitizenNPC, create_city_npcs, create_indoor_npcs
from .physics import PlayerPhysics
from .renderer import bake_camera_view, demolished_sig, load_cached_frame, upscale_framebuffer


def _merge_row_indices(indices):
    if not indices:
        return []
    s = sorted(indices)
    spans = []
    a = b = s[0]
    for idx in s[1:]:
        if idx <= b + 2:
            b = idx
        else:
            spans.append((a, b))
            a = b = idx
    spans.append((a, b))
    return spans


def _ascii_box(lines, pointer=False):
    """Pakker tekstlinjer inn i en ren 7-bits ASCII-ramme (+---+ / |...|)."""
    safe_lines = ["".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in ln) for ln in lines]
    w = max((len(ln) for ln in safe_lines), default=4)
    top = "+" + ("-" * (w + 2)) + "+"
    body = [f"| {ln.ljust(w)} |" for ln in safe_lines]
    if pointer:
        mid = w // 2
        bot = "+" + ("-" * mid) + "v" + ("-" * (w + 1 - mid)) + "+"
    else:
        bot = top
    return "\n".join([top] + body + [bot])


class AsciiMetropolisApp:
    """Mork 3D ASCII-storby med normal nattmodus og egen GDI ClearType Mikro-Farge 2px modus ([C])."""

    BG_DARK = "#06090f"
    FG_LIGHT = "#e6edf7"
    BAR_BG = "#0f1520"
    ACCENT = "#ffd97d"
    HP_LOW = "#ff8a8a"

    PURE_BG = "#000000"
    PURE_FG = "#ffffff"
    MICRO_FONT_PX = 2

    def __init__(
        self,
        rows=150,
        font_px=3,
        city_seed=2026,
        use_cache=True,
        use_multiprocessing=True,
        img_aspect=1.68,
        start_micro=False,
    ):
        self.normal_rows = rows
        self.rows = rows
        self.default_font_px = font_px
        self.font_px = font_px
        self.saved_normal_font_px = font_px
        self.city_seed = city_seed
        self.use_multiprocessing = use_multiprocessing
        self.img_aspect = img_aspect
        self.start_micro = start_micro

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.cache_dir = os.path.join(project_root, ".cache") if use_cache else None

        self.city = CityGrid(seed=city_seed)
        sx, sy, sz = self.city.get_spawn_position()
        self.player = PlayerPhysics(sx, sy, sz)
        self.outdoor_npcs = create_city_npcs(self.city, count=120, seed=city_seed)

        # GDI ClearType Mikro-Farge 2px modus (100% ren #000000/#ffffff 7-bits ASCII, null blinking)
        self.micro_mode = False
        self.micro_engine = None
        self.micro_palette = CityMicroPalette()
        self.micro_phase_luts = None
        self.micro_luts_ver = -1
        self.selected_mat = 2  # Starter paa "Bygning/Mur"
        self.show_micro_legend = False
        self.need_full_redraw = False
        self.status_hint = ""
        self.status_hint_until = 0.0

        # Utendors vs innendors
        self.in_interior = False
        self.cur_building = None
        self.cur_floor = 1
        self.interior_scene = None
        self.indoor_npcs_cache = {}
        self.outdoor_return_pos = (sx, sy, sz)

        # Aktiv utendors kamerasone
        self.zone_gx = SPAWN_GX
        self.zone_gz = SPAWN_GZ
        self.zone_axis = "ew"
        self.zone_flip = False

        # Separate LRU-minnecacher for normal (504x150) og mikro-2px (1005x200)
        self.frame_cache_normal = OrderedDict()
        self.frame_cache_micro = OrderedDict()
        self.max_ram_frames = 24
        self.world = None
        self.normal_cols = 0
        self.micro_rows = 0
        self.micro_cols = 0
        self.grid_cols = 0

        # Asynkron baking (blokkerende ved foerste last + soemloes bakgrunns-rebake ved rasering / HD-oppgradering)
        self.loading = False
        self.load_token = 0
        self.load_progress = (0, rows, False)
        self.load_error = None
        self.pending_world = None
        self.load_t0 = 0.0

        self.rebake_token = 0
        self.pending_seamless_world = None
        self.rebaking_ruins = False
        self.rebake_label = ""
        self.rebake_progress = None  # (done, total)

        self.prebake_lock = threading.Lock()
        self.prebaking_keys = set()

        # Varsler og kart
        self.banner_timer = 0.0
        self.banner_text = ""
        self.show_minimap = True
        self.minimap_tick = 0

        # Retningslaas ved automatisk kamerabytte
        self.latched_cam_basis = None
        self.latched_move_vec = None

        # Interaksjon
        self.nearest_npc = None
        self.active_speaker = None
        self.nearby_door_building = None
        self.nearby_ruin_building = None
        self.interior_trigger = (None, None)

        # Tastatur og render (dobbeltbufret GDI paa Windows for 100+ FPS, tk.Text-fallback paa andre OS)
        self.use_gdi = bool(GDI_AVAILABLE)
        self.viewport = None
        self.text = None
        self.prompt_lbl = None
        self.bubble_lbl = None
        self.minimap_lbl = None
        self.banner_lbl = None
        self._minimap_cache_key = None
        self._minimap_cache_txt = ""
        self._last_status_text = ""
        self._last_status_fg = None
        self._last_status_t = 0.0
        self._last_cell_metrics = (2.0, 4.0)
        self._last_win_cfg = None
        self.prev_dirty_rows = set()
        self.keys_down = set()
        self.release_timers = {}
        self.last_frame_t = time.perf_counter()
        self.fps_ema = 60.0
        self.closed = False

        self._build_ui()
        self._bind_events()

    def _build_ui(self):
        self.root = tk.Tk()
        self.root.title("3D Natt-ASCII Storby (1 024 bygg, 120+ folk, HP, Sverd, 10x Virvel & GDI Mikro-Farge)")
        self.root.configure(bg=self.BG_DARK)

        families = set(tkfont.families(self.root))
        chosen_family = "Courier"
        for cand in ("Consolas", "DejaVu Sans Mono", "Liberation Mono", "Menlo", "Courier New"):
            if cand in families:
                chosen_family = cand
                break
        self.chosen_family = chosen_family

        self.mono_font = tkfont.Font(root=self.root, family=chosen_family, size=-self.font_px)
        self.micro_legend_font = tkfont.Font(root=self.root, family=chosen_family, size=-self.MICRO_FONT_PX)
        self.ui_font = tkfont.Font(root=self.root, family=chosen_family, size=9)
        self.micro_ui_font = tkfont.Font(root=self.root, family=chosen_family, size=8)
        self.ascii_ui_font = tkfont.Font(root=self.root, family=chosen_family, size=8, weight="bold")
        self.map_font = tkfont.Font(root=self.root, family=chosen_family, size=7)

        # 1. Topplinje med status + direkte knapp for GDI Mikro-Farge 2px modus
        self.top_bar = tk.Frame(self.root, bg=self.BAR_BG, padx=8, pady=4)
        self.top_bar.pack(fill="x")

        self.status_var = tk.StringVar(value="Starter 3D ASCII Storby (1 024 bygninger, 120 folk)...")
        self.status_lbl = tk.Label(
            self.top_bar,
            textvariable=self.status_var,
            font=self.ui_font,
            bg=self.BAR_BG,
            fg=self.FG_LIGHT,
            anchor="w",
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)

        self.mode_btn = tk.Button(
            self.top_bar,
            text="[C] GDI Mikro-2px: AV",
            command=self._toggle_micro_mode,
            font=self.micro_ui_font,
            bg=self.BG_DARK,
            fg=self.FG_LIGHT,
            activebackground=self.PURE_FG,
            activeforeground=self.PURE_BG,
            relief="solid",
            bd=1,
            padx=5,
            pady=0,
            cursor="hand2",
            takefocus=0,
        )
        self.mode_btn.pack(side="right", padx=2)

        # 2. Dedikert kontrollrad for GDI Mikro-Farge 2px modus (vises kun naar modus er aktiv!)
        self.micro_bar = tk.Frame(self.root, bg=self.PURE_BG, padx=6, pady=2)
        self.micro_buttons = []

        def add_micro_btn(label, cmd):
            b = tk.Button(
                self.micro_bar,
                text=label,
                command=cmd,
                font=self.micro_ui_font,
                bg=self.PURE_BG,
                fg=self.PURE_FG,
                activebackground=self.PURE_FG,
                activeforeground=self.PURE_BG,
                highlightbackground=self.PURE_FG,
                relief="solid",
                bd=1,
                padx=4,
                pady=0,
                cursor="hand2",
                takefocus=0,
            )
            b.pack(side="left", padx=2)
            self.micro_buttons.append(b)
            return b

        self.m_mat_btn = add_micro_btn("[Tab] Mat: Bygning/Mur", self._cycle_material)
        self.m_col_btn = add_micro_btn("[0-7] Farge: Oransje", lambda: self._step_color(1))
        self.m_seq_btn = add_micro_btn("[B/N] Sekv: Balansert 4-sjakk", lambda: self._cycle_micro_style(1))
        self.m_str_btn = add_micro_btn("[U/I] Styrke: 100%", lambda: self._adjust_micro_strength(-0.20))
        self.m_row_btn = add_micro_btn("[L] Rad:1", self._toggle_micro_row_skip)
        add_micro_btn("[T] Oversikt", self._toggle_micro_legend)
        add_micro_btn("[P] Standard", self._reset_micro_palette)

        # 3. Hovedlerret i ren 7-bits ASCII (dobbeltbufret Windows GDI for 100+ FPS, tk.Text-fallback ellers)
        self.frame = tk.Frame(self.root, bg=self.BG_DARK)
        self.frame.pack(fill="both", expand=True)
        self.frame.grid_rowconfigure(0, weight=1)
        self.frame.grid_columnconfigure(0, weight=1)

        if self.use_gdi:
            self.viewport = GdiAsciiViewport(
                self.frame,
                font_family=chosen_family,
                font_px=self.font_px,
                bg_hex=self.BG_DARK,
                fg_hex=self.FG_LIGHT,
            )
            self.vscroll = tk.Scrollbar(self.frame, orient="vertical", command=self.viewport.yview)
            self.hscroll = tk.Scrollbar(self.frame, orient="horizontal", command=self.viewport.xview)
            self.viewport.set_scroll_commands(self.hscroll.set, self.vscroll.set)
            self.viewport.widget.grid(row=0, column=0, sticky="nsew")
        else:
            self.text = tk.Text(
                self.frame,
                font=self.mono_font,
                bg=self.BG_DARK,
                fg=self.FG_LIGHT,
                insertbackground=self.FG_LIGHT,
                wrap="none",
                padx=4,
                pady=4,
                spacing1=0,
                spacing2=0,
                spacing3=0,
                borderwidth=0,
                highlightthickness=0,
                cursor="arrow",
            )
            self.vscroll = tk.Scrollbar(self.frame, orient="vertical", command=self.text.yview)
            self.hscroll = tk.Scrollbar(self.frame, orient="horizontal", command=self.text.xview)
            self.text.configure(yscrollcommand=self.vscroll.set, xscrollcommand=self.hscroll.set)
            self.text.grid(row=0, column=0, sticky="nsew")

            self.prompt_lbl = tk.Label(
                self.text,
                text="",
                font=self.ascii_ui_font,
                bg="#0e1624",
                fg=self.ACCENT,
                justify="left",
                padx=2,
                pady=1,
                bd=0,
            )

            self.bubble_lbl = tk.Label(
                self.text,
                text="",
                font=self.ascii_ui_font,
                bg="#0c121d",
                fg="#f2f6ff",
                justify="left",
                padx=2,
                pady=1,
                bd=0,
            )

            self.minimap_lbl = tk.Label(
                self.text,
                text="",
                font=self.map_font,
                bg="#090e18",
                fg="#b9d1f2",
                justify="left",
                padx=3,
                pady=2,
                bd=0,
            )

            self.banner_lbl = tk.Label(
                self.text,
                text="",
                font=self.ascii_ui_font,
                bg="#101827",
                fg="#ffd97d",
                justify="left",
                padx=3,
                pady=2,
                bd=0,
            )

        # 4. Valgfri 2px GDI kalibrert fargeoversikt (toggles med [T] i GDI Mikro-Farge modus)
        self.legend_frame = tk.Frame(self.root, bg=self.PURE_BG, relief="solid", bd=1, padx=4, pady=2)
        self.legend_hdr = tk.Label(
            self.legend_frame,
            text="  0:Noytral    1:Roed     2:Oransje     3:Gul     4:Groenn     5:Cyan      6:Blaa      7:Lilla  ",
            font=self.ascii_ui_font,
            bg=self.PURE_BG,
            fg=self.PURE_FG,
            justify="left",
            anchor="center",
        )
        self.legend_hdr.pack(fill="x")
        self.legend_lbl = tk.Label(
            self.legend_frame,
            text="",
            font=self.micro_legend_font,
            bg=self.PURE_BG,
            fg=self.PURE_FG,
            justify="left",
            anchor="center",
        )
        self.legend_lbl.pack(fill="x")

        # 5. Bunnlinje med hurtigtaster
        self.bottom_bar = tk.Frame(self.root, bg=self.BAR_BG, padx=8, pady=3)
        self.bottom_bar.pack(fill="x")
        self.help_var = tk.StringVar(value="")
        self.help_lbl = tk.Label(
            self.bottom_bar,
            textvariable=self.help_var,
            font=self.ui_font,
            bg=self.BAR_BG,
            fg="#b8c4d9",
            anchor="w",
        )
        self.help_lbl.pack(side="left", fill="x", expand=True)

        self._init_grid_dimensions()
        self._refresh_mode_chrome()

    def _init_grid_dimensions(self):
        """Beregner eksakte rutenett for normal modus og GDI Mikro-Farge 2px modus med lik skjermstoerrelse."""
        ref_px = self.default_font_px if not self.start_micro else max(3, self.default_font_px)
        ref_font = tkfont.Font(root=self.root, family=self.chosen_family, size=-ref_px)
        norm_cw = max(1.0, ref_font.measure("M" * 120) / 120.0)
        norm_lh = max(1.0, float(ref_font.metrics("linespace")))
        char_aspect = max(1.3, min(2.6, norm_lh / norm_cw))
        self.normal_cols = max(120, round(self.normal_rows * self.img_aspect * char_aspect))
        self.grid_cols = self.normal_cols

        target_w = self.normal_cols * norm_cw
        target_h = self.normal_rows * norm_lh
        micro_cw = max(1.0, self.micro_legend_font.measure("M" * 120) / 120.0)
        micro_lh = max(1.0, float(self.micro_legend_font.metrics("linespace")))

        self.micro_rows = max(90, min(280, round(target_h / micro_lh)))
        raw_micro_cols = max(240, round(target_w / micro_cw))
        # Juster til micro_cols % 4 == 1 -> stride % 4 == 2 -> perfekt 2x2 sjakkbrett!
        self.micro_cols = raw_micro_cols - ((raw_micro_cols - 1) % 4)

    def _active_cache(self):
        return self.frame_cache_micro if self.micro_mode else self.frame_cache_normal

    def _active_dims(self):
        if self.micro_mode:
            return self.micro_rows, self.micro_cols
        return self.normal_rows, self.normal_cols

    def _ensure_micro_engine(self):
        if self.micro_engine is None:
            self.micro_engine = CityMicroColorEngine(self.chosen_family, self.MICRO_FONT_PX)
            self.micro_luts_ver = -1

    def _get_micro_phase_luts(self):
        self._ensure_micro_engine()
        if self.micro_phase_luts is None or self.micro_luts_ver != self.micro_palette.version:
            self.micro_phase_luts = self.micro_engine.build_phase_luts(self.micro_palette)
            self.micro_luts_ver = self.micro_palette.version
        return self.micro_phase_luts

    def _get_world_lines(self, fb):
        if self.micro_mode:
            luts = self._get_micro_phase_luts()
            return fb.ensure_micro_lines(self.micro_palette, self.micro_engine, luts)
        return fb.ensure_base_lines()

    def _set_hint(self, text, duration=2.8):
        self.status_hint = text
        self.status_hint_until = time.perf_counter() + duration

    def _refresh_micro_controls(self):
        if self.selected_mat is None:
            st = self.micro_palette.styles[0]
            mat_name = "ALLE"
        else:
            st = self.micro_palette.styles[self.selected_mat]
            mat_name = MATERIAL_NAMES[self.selected_mat]
        col_name = COLOR_PRESET_NAMES[st.color_idx].split(" ")[0]
        seq_name = MICRO_SEQUENCE_STYLES[st.style_idx % len(MICRO_SEQUENCE_STYLES)][0]

        self.m_mat_btn.configure(text=f"[Tab] Mat: {mat_name}")
        self.m_col_btn.configure(text=f"[0-7] Farge: {col_name}")
        self.m_seq_btn.configure(text=f"[B/N] Sekv: {seq_name}")
        self.m_str_btn.configure(text=f"[U/I] Styrke: {int(self.micro_palette.strength * 100)}%")
        self.m_row_btn.configure(text=f"[L] Rad:{st.row_skip}")
        if self.micro_mode and self.show_micro_legend:
            self._ensure_micro_engine()
            self.legend_lbl.configure(
                text=self.micro_engine.render_micro_legend(self.micro_cols, st.style_idx)
            )

    def _refresh_mode_chrome(self):
        """Oppdaterer farger og kontrollinjer: 100% ren #000000/#ffffff i GDI Mikro-Farge modus."""
        self._last_status_fg = None
        if self.micro_mode:
            bg, fg = self.PURE_BG, self.PURE_FG
            self.root.configure(bg=bg)
            self.top_bar.configure(bg=bg)
            self.status_lbl.configure(bg=bg, fg=fg)
            self.mode_btn.configure(text="[C] GDI Mikro-2px: PA", bg=fg, fg=bg)
            self.frame.configure(bg=bg)
            if self.use_gdi:
                self.viewport.set_colors(bg, fg)
            else:
                self.text.configure(bg=bg, fg=fg, insertbackground=fg, selectbackground=fg, selectforeground=bg)
                self.prompt_lbl.configure(bg=bg, fg=fg)
                self.bubble_lbl.configure(bg=bg, fg=fg)
                self.minimap_lbl.configure(bg=bg, fg=fg)
                self.banner_lbl.configure(bg=bg, fg=fg)
            self.bottom_bar.configure(bg=bg)
            self.help_lbl.configure(bg=bg, fg=fg)
            self.help_var.set(
                "[C] GDI Mikro-2px: PA (100% S/H ASCII) | [Tab] Mat [0-7] Farge [B/N] Sekv [U/I] Styrke [T] Oversikt [P] Std | "
                "[WASD] Gaa [F] Sverd [X/V] 10x Virvel [G] Inn/Ut [E] Snakk [M] Kart [R] Nullstill"
            )
            if not self.micro_bar.winfo_ismapped():
                self.micro_bar.pack(fill="x", before=self.frame)
            if self.show_micro_legend and not self.legend_frame.winfo_ismapped():
                self.legend_frame.pack(fill="x", before=self.bottom_bar, padx=6, pady=2)
            self._refresh_micro_controls()
        else:
            self.root.configure(bg=self.BG_DARK)
            self.top_bar.configure(bg=self.BAR_BG)
            self.status_lbl.configure(bg=self.BAR_BG, fg=self.FG_LIGHT)
            self.mode_btn.configure(text="[C] GDI Mikro-2px: AV", bg=self.BG_DARK, fg=self.FG_LIGHT)
            self.frame.configure(bg=self.BG_DARK)
            if self.use_gdi:
                self.viewport.set_colors(self.BG_DARK, self.FG_LIGHT)
            else:
                self.text.configure(bg=self.BG_DARK, fg=self.FG_LIGHT, insertbackground=self.FG_LIGHT)
                self.prompt_lbl.configure(bg="#0e1624", fg=self.ACCENT)
                self.bubble_lbl.configure(bg="#0c121d", fg="#f2f6ff")
                self.minimap_lbl.configure(bg="#090e18", fg="#b9d1f2")
                self.banner_lbl.configure(bg="#101827", fg="#ffd97d")
            self.bottom_bar.configure(bg=self.BAR_BG)
            self.help_lbl.configure(bg=self.BAR_BG, fg="#b8c4d9")
            self.help_var.set(
                "[C] GDI Mikro-Farge 2px | [WASD/Piler] Gaa [Space] Hopp [F/VKlikk] Sverd [X/V/HKlikk] 10x VIRVEL | "
                "[E] Snakk [G] Inn/Ut/Trapp [Q] Snu [M] Kart [+/-] Zoom [R] Nullstill"
            )
            if self.micro_bar.winfo_ismapped():
                self.micro_bar.pack_forget()
            if self.legend_frame.winfo_ismapped():
                self.legend_frame.pack_forget()

    def _measure_current_cell(self):
        char_w = max(1.0, self.mono_font.measure("M" * 120) / 120.0)
        line_h = max(1.0, float(self.mono_font.metrics("linespace")))
        self._last_cell_metrics = (char_w, line_h)
        return char_w, line_h

    def _resize_window(self, cols, rows, char_w, line_h):
        if self.use_gdi:
            bg_hex, fg_hex = (self.PURE_BG, self.PURE_FG) if self.micro_mode else (self.BG_DARK, self.FG_LIGHT)
            self.viewport.configure_grid(cols, rows, self.font_px, char_w, line_h, bg_hex, fg_hex)
        extra_h = 68 + (28 if self.micro_mode else 0) + (48 if (self.micro_mode and self.show_micro_legend) else 0)
        req_w = int(cols * char_w) + 20
        req_h = int(rows * line_h) + extra_h
        max_w = int(self.root.winfo_screenwidth() * 0.95)
        max_h = int(self.root.winfo_screenheight() * 0.91)
        if req_h > max_h:
            self.vscroll.grid(row=0, column=1, sticky="ns")
        else:
            self.vscroll.grid_forget()
        if req_w > max_w:
            self.hscroll.grid(row=1, column=0, sticky="ew")
        else:
            self.hscroll.grid_forget()
        self.root.geometry(f"{min(req_w, max_w)}x{min(req_h, max_h)}")
        self._last_win_cfg = (cols, rows, self.font_px, self.micro_mode, self.show_micro_legend)

    def _bind_events(self):
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<KeyPress>", self._on_key_press)
        self.root.bind("<KeyRelease>", self._on_key_release)
        self.root.bind("<FocusOut>", self._on_focus_out)
        target = self.viewport.widget if self.use_gdi else self.text
        target.bind("<Button-1>", lambda _e: self.player.request_sword_swing())
        target.bind("<Button-3>", lambda _e: self._trigger_super_whirlwind())

    @staticmethod
    def _norm_key(keysym):
        k = keysym.lower()
        if k in ("shift_l", "shift_r"):
            return "shift"
        if k in ("return", "kp_enter"):
            return "return"
        return k

    def _toggle_micro_mode(self):
        self._apply_mode(not self.micro_mode)

    def _apply_mode(self, enable_micro):
        """Bytter mellom Normal nattmodus og GDI ClearType Mikro-Farge 2px modus med lik skjermstoerrelse."""
        enable_micro = bool(enable_micro)
        cur_cam = self.world.cam if self.world is not None else (
            build_interior_camera(self.cur_building, self.cur_floor)
            if self.in_interior and self.cur_building is not None
            else build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
        )

        if enable_micro:
            if not self.micro_mode:
                self.saved_normal_font_px = self.font_px
            self._ensure_micro_engine()
            self.micro_mode = True
            self.font_px = self.MICRO_FONT_PX
            self.rows = self.micro_rows
            self.grid_cols = self.micro_cols
        else:
            self.micro_mode = False
            self.font_px = self.saved_normal_font_px
            self.rows = self.normal_rows
            self.grid_cols = self.normal_cols

        self.mono_font.configure(size=-self.font_px)
        self._refresh_mode_chrome()
        if self.text is not None:
            self.text.configure(width=self.grid_cols, height=self.rows)
        char_w, line_h = self._measure_current_cell()
        self._resize_window(self.grid_cols, self.rows, char_w, line_h)

        # Avbryt eventuelle utdaterte bakgrunnsjobber fra forrige modus
        self.load_token += 1
        self.rebake_token += 1
        self.loading = False
        self.pending_world = None
        self.pending_seamless_world = None
        self.rebaking_ruins = False
        self.rebake_progress = None
        self.load_error = None

        self._activate_camera(cur_cam, announce=False)

    def _cycle_material(self):
        if self.selected_mat is None:
            self.selected_mat = 0
        elif self.selected_mat >= 7:
            self.selected_mat = None
        else:
            self.selected_mat += 1
        self._refresh_micro_controls()

    def _set_target_color(self, color_idx):
        self.micro_palette.set_material_color(self.selected_mat, color_idx)
        self.need_full_redraw = True
        self._refresh_micro_controls()

    def _step_color(self, delta):
        ref = 0 if self.selected_mat is None else self.selected_mat
        nxt = (self.micro_palette.styles[ref].color_idx + delta) % 8
        self._set_target_color(nxt)

    def _cycle_micro_style(self, delta):
        self.micro_palette.cycle_style(self.selected_mat, delta)
        self.need_full_redraw = True
        self._refresh_micro_controls()

    def _adjust_micro_strength(self, delta):
        nxt = self.micro_palette.strength + delta
        if delta < 0 and self.micro_palette.strength <= 0.01:
            self.micro_palette.strength = 1.0
            self.micro_palette.version += 1
        else:
            self.micro_palette.adjust_strength(delta)
        self.need_full_redraw = True
        self._refresh_micro_controls()

    def _toggle_micro_row_skip(self):
        self.micro_palette.toggle_row_skip(self.selected_mat)
        self.need_full_redraw = True
        self._refresh_micro_controls()

    def _toggle_micro_legend(self):
        if not self.micro_mode:
            return
        self.show_micro_legend = not self.show_micro_legend
        if self.show_micro_legend:
            self._refresh_micro_controls()
            self.legend_frame.pack(fill="x", before=self.bottom_bar, padx=6, pady=2)
        else:
            self.legend_frame.pack_forget()
        if self.world is not None:
            char_w, line_h = self._measure_current_cell()
            self._resize_window(self.world.cols, self.world.rows, char_w, line_h)

    def _reset_micro_palette(self):
        self.micro_palette.reset_defaults()
        self.need_full_redraw = True
        self._refresh_micro_controls()

    def _on_key_press(self, event):
        k = self._norm_key(event.keysym)
        pending = self.release_timers.pop(k, None)
        if pending is not None:
            try:
                self.root.after_cancel(pending)
            except Exception:
                pass

        is_fresh = k not in self.keys_down
        self.keys_down.add(k)

        if k == "space" and is_fresh:
            self.player.request_jump()
        elif k in ("f", "j") and is_fresh:
            self.player.request_sword_swing()
        elif k in ("x", "v") and is_fresh:
            self._trigger_super_whirlwind()
        elif k == "g" and is_fresh:
            self._handle_portal_action()
        elif k in ("e", "return") and is_fresh:
            if self.nearest_npc is not None:
                self._interact_with_nearest_npc()
            else:
                self._handle_portal_action()
        elif k == "escape":
            self._on_close()
        elif is_fresh:
            if k == "c":
                self._toggle_micro_mode()
            elif k == "tab" and self.micro_mode:
                self._cycle_material()
                return "break"
            elif self.micro_mode and k in ("0", "1", "2", "3", "4", "5", "6", "7"):
                self._set_target_color(int(k))
            elif self.micro_mode and k == "b":
                self._cycle_micro_style(-1)
            elif self.micro_mode and k == "n":
                self._cycle_micro_style(1)
            elif self.micro_mode and k == "u":
                self.micro_palette.adjust_strength(0.10)
                self.need_full_redraw = True
                self._refresh_micro_controls()
            elif self.micro_mode and k == "i":
                self.micro_palette.adjust_strength(-0.10)
                self.need_full_redraw = True
                self._refresh_micro_controls()
            elif self.micro_mode and k == "l":
                self._toggle_micro_row_skip()
            elif self.micro_mode and k == "comma":
                self.micro_palette.adjust_phase(self.selected_mat, -1)
                self.need_full_redraw = True
            elif self.micro_mode and k == "period":
                self.micro_palette.adjust_phase(self.selected_mat, 1)
                self.need_full_redraw = True
            elif self.micro_mode and k == "t":
                self._toggle_micro_legend()
            elif self.micro_mode and k == "p":
                self._reset_micro_palette()
            elif k == "q" and not self.in_interior:
                self.zone_flip = not self.zone_flip
                cam = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
                self._activate_camera(cam, announce=True)
            elif k == "m":
                self.show_minimap = not self.show_minimap
                if not self.show_minimap and self.minimap_lbl is not None:
                    self.minimap_lbl.place_forget()
            elif k == "r":
                self._reset_to_city_center()
            elif k in ("plus", "equal", "kp_add"):
                self._set_zoom(1)
            elif k in ("minus", "kp_subtract"):
                self._set_zoom(-1)
            elif k == "0" and not self.micro_mode:
                self._set_zoom(0)

    def _on_key_release(self, event):
        k = self._norm_key(event.keysym)
        old = self.release_timers.pop(k, None)
        if old is not None:
            try:
                self.root.after_cancel(old)
            except Exception:
                pass

        def _finish_release(key=k):
            self.release_timers.pop(key, None)
            self.keys_down.discard(key)

        self.release_timers[k] = self.root.after(28, _finish_release)

    def _on_focus_out(self, _event):
        for tid in list(self.release_timers.values()):
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self.release_timers.clear()
        self.keys_down.clear()

    def _set_zoom(self, delta):
        if self.micro_mode:
            self._set_hint("GDI Mikro-Farge er laast til 2px (trykk [C] for fri zoom 2-12px)")
            return
        if delta == 0:
            self.font_px = self.default_font_px
        else:
            self.font_px = max(2, min(12, self.font_px + delta))
        self.saved_normal_font_px = self.font_px
        self.mono_font.configure(size=-self.font_px)
        if self.world is not None:
            char_w, line_h = self._measure_current_cell()
            self._resize_window(self.world.cols, self.world.rows, char_w, line_h)
            if self.use_gdi:
                self._write_full_world()

    def _trigger_super_whirlwind(self):
        """Utloser 10x Super Sverd-virvelangrep (fungerer baade ute og ved aa sprenge seg ut innenfra!)."""
        if not self.player.alive or self.player.whirl_cd > 0.0 or self.player.whirl_timer > 0.0:
            return

        if self.in_interior and self.cur_building is not None:
            b = self.cur_building
            self.in_interior = False
            self.cur_building = None
            self.interior_scene = None
            self.active_speaker = None
            self.latched_cam_basis = None
            self.latched_move_vec = None

            rx, ry, rz = self.outdoor_return_pos
            self.player.teleport(rx, ry, rz, facing_x=0.0, facing_z=-1.0)
            self.city.demolish_building(b.gx, b.gz)
            extra = self.city.demolish_buildings_in_radius(rx, rz, radius=self.player.WHIRL_DEMOLISH_RADIUS)
            demolished_list = [b] + extra
            self.player.request_whirlwind()
            self.player.whirl_demolish_done = True
            self.player.pending_demolish_event = False
            self.player.spawn_demolition_burst(demolished_list)
            self.banner_text = f"RASERT INNENFRA! {b.address} (+{len(extra)} naboer) er naa ruiner!"
            self.banner_timer = 4.5
            self.minimap_tick = 0

            self.zone_gx = b.gx
            self.zone_gz = b.gz
            self.zone_axis = "ew"
            cam = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
            self._activate_camera(cam, announce=False)
            return

        self.player.request_whirlwind()

    def _handle_demolition_impact(self):
        """Kalles midt i 10x-virvelangrepet: raserer alle bygninger rundt og re-rendrer 3D-ruinene soemloest!"""
        demolished = self.city.demolish_buildings_in_radius(
            self.player.x, self.player.z, radius=self.player.WHIRL_DEMOLISH_RADIUS,
        )
        if not demolished:
            return

        self.player.spawn_demolition_burst(demolished)
        names = ", ".join(b.address.split(" (")[0] for b in demolished[:3])
        if len(demolished) > 3:
            names += f" +{len(demolished) - 3} til"
        self.banner_text = (
            f"10x SVERD RASERTE {len(demolished)} BYGNINGER! ({names}) "
            f"[Totalt rasert: {self.city.demolished_count}/1024]"
        )
        self.banner_timer = 4.6
        self.minimap_tick = 0

        if self.world is not None and not self.in_interior:
            self._start_seamless_rebake(self.world.cam, label="Oppdaterer 3D-ruiner i bakgrunnen...")

    def _start_seamless_rebake(self, cam, label="Oppdaterer HD 2px i bakgrunnen..."):
        """Re-raytracer gjeldende kamera (for ruiner eller skarp HD 2px) i bakgrunn og bytter soemloest inn."""
        rows, cols = self._active_dims()
        if cols <= 0:
            return
        self.rebake_token += 1
        token = self.rebake_token
        rebake_micro = self.micro_mode
        self.rebaking_ruins = True
        self.rebake_label = label
        self.rebake_progress = (0, rows)
        self.pending_seamless_world = None

        img_aspect = self.img_aspect
        seed = self.city_seed
        dem_coords = self._dem_coords_for_cam(cam)
        cache_dir = self.cache_dir
        use_mp = self.use_multiprocessing

        def progress_cb(done, total, from_cache=False):
            if token == self.rebake_token:
                self.rebake_progress = (done, total)

        def worker():
            try:
                cpu_cnt = os.cpu_count() or 2
                bg_workers = max(1, min(4, cpu_cnt - 2))
                fb = bake_camera_view(
                    city_seed=seed,
                    rows=rows,
                    cols=cols,
                    img_aspect=img_aspect,
                    cam=cam,
                    demolished_coords=dem_coords,
                    cache_dir=cache_dir,
                    use_multiprocessing=use_mp,
                    max_workers=bg_workers,
                    progress_cb=progress_cb,
                )
                if not self.closed and token == self.rebake_token:
                    self.pending_seamless_world = (rebake_micro, fb)
            except Exception:
                if token == self.rebake_token:
                    self.rebaking_ruins = False
                    self.rebake_progress = None

        threading.Thread(target=worker, daemon=True).start()

    def _reset_to_city_center(self):
        self.in_interior = False
        self.cur_building = None
        self.interior_scene = None
        self.city.reset_demolitions()
        self.indoor_npcs_cache.clear()
        self.player.reset()
        self.latched_cam_basis = None
        self.latched_move_vec = None
        self.zone_gx = SPAWN_GX
        self.zone_gz = SPAWN_GZ
        self.zone_axis = "ew"
        self.zone_flip = False
        self.minimap_tick = 0
        cam = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
        self._activate_camera(cam, announce=True)
        self.banner_text = "Storbyen og alle 1 024 bygninger er gjenoppbygd! Full HP."
        self.banner_timer = 3.2

    def _get_active_npcs(self):
        if self.in_interior:
            key = (self.cur_building.gx, self.cur_building.gz, self.cur_floor)
            lst = self.indoor_npcs_cache.get(key)
            if lst is None:
                lst = create_indoor_npcs(self.cur_building, self.cur_floor)
                self.indoor_npcs_cache[key] = lst
            return lst
        return self.outdoor_npcs

    def _interact_with_nearest_npc(self):
        if self.nearest_npc is None:
            return
        npc = self.nearest_npc
        for other in self._get_active_npcs():
            if other is not npc:
                other.speech_timer = 0.0
                other.speech_text = ""
        npc.stopped_for_player = True
        npc.speak_random()
        self.active_speaker = npc

    def _handle_portal_action(self):
        """Gaar inn i en INTAKT bygning, opp/ned i etasjer, eller ut paa gaten. Nekter inngang i ruiner!"""
        if not self.in_interior:
            b = self.nearby_door_building
            if b is not None and not b.demolished:
                self.outdoor_return_pos = (b.door_x, SIDEWALK_Y, b.door_z - 2.0)
                self._enter_building_floor(b, 1, from_action="enter")
                return
            if self.nearby_ruin_building is not None:
                rb = self.nearby_ruin_building
                self.banner_text = f"UMULIG AA GAA INN: {rb.address} er rasert til ruiner!"
                self.banner_timer = 3.0
        else:
            action, _ = self.interior_trigger
            if action == "up" and self.cur_floor < self.cur_building.floors:
                self._enter_building_floor(self.cur_building, self.cur_floor + 1, from_action="up")
            elif action == "down" and self.cur_floor > 1:
                self._enter_building_floor(self.cur_building, self.cur_floor - 1, from_action="down")
            elif action == "exit":
                self._exit_to_street()

    def _enter_building_floor(self, building, floor_num, from_action="enter"):
        if building.demolished:
            self.banner_text = f"UMULIG AA GAA INN: {building.address} er rasert til ruiner!"
            self.banner_timer = 3.0
            return
        self.in_interior = True
        self.cur_building = building
        self.cur_floor = floor_num
        self.interior_scene = InteriorRoomScene(building, floor_num)
        self.active_speaker = None
        self.latched_cam_basis = None
        self.latched_move_vec = None

        sx, sy, sz = self.interior_scene.get_spawn_position(from_action)
        self.player.teleport(sx, sy, sz, facing_x=0.0, facing_z=1.0)
        cam = build_interior_camera(building, floor_num)
        self._activate_camera(cam, announce=True)

        if self.grid_cols > 0:
            next_cams = []
            if floor_num < building.floors:
                next_cams.append(build_interior_camera(building, floor_num + 1))
            if floor_num > 1:
                next_cams.append(build_interior_camera(building, floor_num - 1))
            self._prebake_cameras(next_cams)

    def _exit_to_street(self):
        b = self.cur_building
        self.in_interior = False
        self.cur_building = None
        self.interior_scene = None
        self.active_speaker = None
        self.latched_cam_basis = None
        self.latched_move_vec = None

        rx, ry, rz = self.outdoor_return_pos
        self.player.teleport(rx, ry, rz, facing_x=0.0, facing_z=-1.0)
        self.zone_gx = b.gx
        self.zone_gz = b.gz
        self.zone_axis = "ew"
        cam = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
        self._activate_camera(cam, announce=True)

    def _put_ram_cache(self, fb, micro=None):
        is_micro = self.micro_mode if micro is None else micro
        cache = self.frame_cache_micro if is_micro else self.frame_cache_normal
        k = fb.key
        cache[k] = fb
        cache.move_to_end(k)
        while len(cache) > self.max_ram_frames:
            cache.popitem(last=False)

    def _dem_coords_for_cam(self, cam):
        if cam["mode"] == "interior":
            return ()
        return self.city.visible_demolished_tuple(cam["origin"])

    def _prebake_cameras(self, cams):
        rows, cols = self._active_dims()
        if cols <= 0:
            return
        bake_micro = self.micro_mode
        cache = self.frame_cache_micro if bake_micro else self.frame_cache_normal
        to_do = []
        with self.prebake_lock:
            for c in cams:
                dem = self._dem_coords_for_cam(c)
                base_k = (c["key"], demolished_sig(dem))
                pk = (bake_micro, base_k)
                existing = cache.get(base_k)
                if (existing is None or existing.is_preview) and pk not in self.prebaking_keys:
                    self.prebaking_keys.add(pk)
                    to_do.append((c, dem, pk))
        if not to_do:
            return

        img_aspect = self.img_aspect
        seed = self.city_seed
        cache_dir = self.cache_dir
        use_mp = self.use_multiprocessing
        # Bruk 2 egne bakgrunnsprosesser (null GIL-laasing av hovedtraaden, lav CPU-last)
        cpu_cnt = os.cpu_count() or 2
        bg_workers = 2 if cpu_cnt >= 4 else 1

        def bg_worker():
            # Kort pause slik at kamerabytte + foerste bilde kjorer helt uforstyrret
            time.sleep(0.35)
            for cam, dem, pk in to_do:
                if self.closed:
                    return
                try:
                    fb = bake_camera_view(
                        city_seed=seed,
                        rows=rows,
                        cols=cols,
                        img_aspect=img_aspect,
                        cam=cam,
                        demolished_coords=dem,
                        cache_dir=cache_dir,
                        use_multiprocessing=use_mp,
                        max_workers=bg_workers,
                    )
                    if not self.closed:
                        self._put_ram_cache(fb, micro=bake_micro)
                except Exception:
                    pass
                finally:
                    with self.prebake_lock:
                        self.prebaking_keys.discard(pk)

        threading.Thread(target=bg_worker, daemon=True).start()

    def _schedule_exterior_neighbors(self):
        if self.in_interior:
            return
        gx, gz, ax, fl = self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip
        cams = []
        if ax == "ew":
            for nx in (gx - 1, gx + 1):
                if 0 <= nx < GRID_N:
                    cams.append(build_street_camera(self.city, nx, gz, "ew", fl))
            cams.append(build_street_camera(self.city, gx, gz, "ns", fl))
            if gx + 1 < GRID_N:
                cams.append(build_street_camera(self.city, gx + 1, gz, "ns", fl))
        else:
            for nz in (gz - 1, gz + 1):
                if 0 <= nz < GRID_N:
                    cams.append(build_street_camera(self.city, gx, nz, "ns", fl))
            cams.append(build_street_camera(self.city, gx, gz, "ew", fl))
            if gz + 1 < GRID_N:
                cams.append(build_street_camera(self.city, gx, gz + 1, "ew", fl))
        self._prebake_cameras(cams)

    def _activate_camera(self, cam, announce=True):
        if self.world is not None and not self.in_interior:
            self.latched_cam_basis = (self.world.cam["right"], self.world.cam["fwd"])

        if announce:
            self.banner_text = cam["name"]
            self.banner_timer = 2.8

        dem = self._dem_coords_for_cam(cam)
        rsig = demolished_sig(dem)
        key = (cam["key"], rsig)
        cache = self._active_cache()
        rows, cols = self._active_dims()
        self.rows = rows
        self.grid_cols = cols

        fb = cache.get(key)
        if fb is not None:
            cache.move_to_end(key)
            self.loading = False
            self.rebaking_ruins = False
            self.pending_seamless_world = None
            self.world = fb
            self._write_full_world()
            if self.micro_mode and fb.is_preview:
                self._start_seamless_rebake(cam, label="Oppgraderer til HD 2px i bakgrunnen...")
            elif not self.in_interior:
                self._schedule_exterior_neighbors()
            return

        # Sjekk disk-cache direkte for oeyeblikkelig lasting (~15-25 ms)
        disk_fb = load_cached_frame(self.cache_dir, self.city_seed, rows, cols, self.img_aspect, cam, ruin_sig=rsig)
        if disk_fb is not None:
            self._put_ram_cache(disk_fb, micro=self.micro_mode)
            self.loading = False
            self.rebaking_ruins = False
            self.pending_seamless_world = None
            self.world = disk_fb
            self._write_full_world()
            if not self.in_interior:
                self._schedule_exterior_neighbors()
            return

        # I GDI Mikro-Farge modus: vis oeyeblikkelig oppskalering fra normal-buffer mens ekte HD bakes i bakgrunn!
        if self.micro_mode:
            norm_fb = self.frame_cache_normal.get(key)
            if norm_fb is None:
                norm_fb = load_cached_frame(
                    self.cache_dir, self.city_seed, self.normal_rows, self.normal_cols, self.img_aspect, cam, ruin_sig=rsig
                )
            if norm_fb is not None:
                preview_fb = upscale_framebuffer(norm_fb, self.micro_rows, self.micro_cols)
                self._put_ram_cache(preview_fb, micro=True)
                self.loading = False
                self.world = preview_fb
                self._write_full_world()
                self._start_seamless_rebake(cam, label="Oppgraderer til HD 2px i bakgrunnen...")
                return

        self._start_bake(cam, dem)

    def _start_bake(self, cam, dem_coords):
        self.load_token += 1
        token = self.load_token
        self.rebake_token += 1
        bake_micro = self.micro_mode
        rows, cols = self._active_dims()
        self.rows = rows
        self.grid_cols = cols
        self.loading = True
        self.pending_world = None
        self.pending_seamless_world = None
        self.rebaking_ruins = False
        self.rebake_progress = None
        self.load_error = None
        self.load_t0 = time.perf_counter()

        char_w, line_h = self._measure_current_cell()
        self._resize_window(cols, rows, char_w, line_h)

        self.load_progress = (0, rows, False)
        mode_tag = "GDI MIKRO-2PX" if bake_micro else "3D-nattscene"
        msg = f"Raytracer {mode_tag}: {cam['name']} ({cols}x{rows} ASCII)... 0%"
        self.status_var.set(msg)
        self._last_status_text = msg
        if self.use_gdi:
            self.viewport.set_loading_message(msg)
        else:
            self.prompt_lbl.place_forget()
            self.bubble_lbl.place_forget()
            self.text.configure(state="normal", width=cols, height=rows)
            self.text.delete("1.0", "end")
            self.text.configure(state="disabled")

        img_aspect = self.img_aspect
        seed = self.city_seed
        cache_dir = self.cache_dir
        use_mp = self.use_multiprocessing

        def progress_cb(done, total, from_cache=False):
            if token == self.load_token:
                self.load_progress = (done, total, from_cache)

        def worker():
            try:
                fb = bake_camera_view(
                    city_seed=seed,
                    rows=rows,
                    cols=cols,
                    img_aspect=img_aspect,
                    cam=cam,
                    demolished_coords=dem_coords,
                    cache_dir=cache_dir,
                    use_multiprocessing=use_mp,
                    progress_cb=progress_cb,
                )
                if token == self.load_token:
                    self.pending_world = (bake_micro, fb)
            except Exception as exc:
                if token == self.load_token:
                    self.load_error = str(exc)

        threading.Thread(target=worker, daemon=True).start()

    def _write_full_world(self):
        if self.world is None:
            return
        win_cfg = (self.world.cols, self.world.rows, self.font_px, self.micro_mode, self.show_micro_legend)
        if win_cfg != self._last_win_cfg:
            char_w, line_h = self._measure_current_cell()
            self._resize_window(self.world.cols, self.world.rows, char_w, line_h)
        lines = self._get_world_lines(self.world)
        if self.use_gdi:
            self.viewport.set_background_lines(lines)
        else:
            self.text.configure(state="normal", width=self.world.cols, height=self.world.rows)
            self.text.delete("1.0", "end")
            self.text.insert("1.0", "\n".join(lines))
            self.text.configure(state="disabled")
        self.prev_dirty_rows = set()
        self.need_full_redraw = False

    def get_current_ascii_lines(self):
        """Returnerer gjeldende hele 7-bits ASCII-ramme som liste av strenger (uavhengig av GDI/Tk-backend)."""
        if self.use_gdi:
            return self.viewport.get_frame_lines()
        if self.text is not None:
            return self.text.get("1.0", "end-1c").split("\n")
        return []

    def _actor_head_pixel(self, actor, y_offset=2.32):
        """Analytisk pikselposisjon for figurhode (0.002 ms — erstatter treg self.text.bbox()-layout)."""
        if self.world is None:
            return None
        pr = project_point_to_grid(
            actor.x,
            actor.y + y_offset,
            actor.z,
            self.world.cam,
            self.world.rows,
            self.world.cols,
            self.world.img_aspect,
        )
        if pr is None:
            return None
        col_f, row_f, _ = pr
        if not (0.0 <= col_f < self.world.cols and 0.0 <= row_f < self.world.rows):
            return None
        if self.use_gdi:
            return self.viewport.cell_to_pixel(col_f, row_f)
        cw, lh = self._last_cell_metrics
        return 4.0 + col_f * cw, 4.0 + row_f * lh

    def _place_above(self, widget, anchor_x, anchor_y, margin_y=8, text_changed=False):
        if text_changed:
            widget.update_idletasks()
        w = max(24, widget.winfo_reqwidth())
        h = max(16, widget.winfo_reqheight())
        tw = max(w + 16, self.text.winfo_width())
        th = max(h + 16, self.text.winfo_height())
        px = int(anchor_x - w * 0.5)
        py = int(anchor_y - h - margin_y)
        px = max(8, min(tw - w - 8, px))
        py = max(8, min(th - h - 8, py))
        widget.place(x=px, y=py)

    def _get_cached_minimap(self):
        if self.in_interior:
            b = self.cur_building
            key = ("in", b.gx, b.gz, self.cur_floor, self.city.demolished_count)
            if key != self._minimap_cache_key or not self._minimap_cache_txt:
                self._minimap_cache_txt = self._render_ascii_minimap()
                self._minimap_cache_key = key
            return self._minimap_cache_txt
        pgx, pgz = self.city.cell_of(self.player.x, self.player.z)
        key = ("out", pgx, pgz, self.city.demolished_count)
        self.minimap_tick = (self.minimap_tick + 1) % 14
        if self.minimap_tick == 1 or key != self._minimap_cache_key or not self._minimap_cache_txt:
            self._minimap_cache_txt = self._render_ascii_minimap()
            self._minimap_cache_key = key
        return self._minimap_cache_txt

    def _render_ascii_minimap(self):
        if self.in_interior:
            b = self.cur_building
            lines = [
                f"INNE: {b.address[:22]}",
                f"Etasje: {self.cur_floor}/{b.floors} | Rasert:{self.city.demolished_count}",
            ]
            for fl in range(b.floors, 0, -1):
                mark = "<-- DU (@)" if fl == self.cur_floor else ""
                lines.append(f"  [Etg {fl}] {mark}")
            lines.append("Venstre: Utgang/Ned | Hoyre: Opp")
            return _ascii_box(lines, pointer=False)

        pgx, pgz = self.city.cell_of(self.player.x, self.player.z)
        rad_x, rad_z = 5, 4
        npc_cells = set()
        for n in self.outdoor_npcs:
            if n.alive:
                npc_cells.add(self.city.cell_of(n.x, n.z))
        dem_set = self.city.demolished_coords

        rows_txt = [f"STORBY 32x32 K:({pgx+1},{pgz+1}) Rasert:{len(dem_set)}"]
        for dz in range(rad_z, -rad_z - 1, -1):
            row_s = []
            gz = pgz + dz
            for dx in range(-rad_x, rad_x + 1):
                gx = pgx + dx
                if gx < 0 or gx >= GRID_N or gz < 0 or gz >= GRID_N:
                    row_s.append("  ")
                elif gx == pgx and gz == pgz:
                    row_s.append("@@")
                elif (gx, gz) in dem_set:
                    row_s.append(".o" if (gx, gz) in npc_cells else "..")
                elif (gx, gz) in npc_cells:
                    row_s.append("#o")
                else:
                    row_s.append("##")
            rows_txt.append("".join(row_s))
        alive_cnt = sum(1 for n in self.outdoor_npcs if n.alive)
        rows_txt.append(f"@@=Du ##=Bygg ..=Ruin o=Folk({alive_cnt})")
        return _ascii_box(rows_txt, pointer=False)

    def _compute_overlay_boxes(self, dt, active_npcs):
        """Beregner ren 7-bits ASCII-tekst og ankerpunkter for alle overlegg (brukes av baade GDI og Tk)."""
        best_npc = None
        best_d = CitizenNPC.TALK_DIST
        for npc in active_npcs:
            d = math.hypot(npc.x - self.player.x, npc.z - self.player.z)
            if d < best_d:
                best_d = d
                best_npc = npc
        self.nearest_npc = best_npc

        speaker = None
        if self.active_speaker is not None and self.active_speaker.speech_timer > 0.0 and self.active_speaker.speech_text:
            speaker = self.active_speaker
        else:
            self.active_speaker = None
            for npc in active_npcs:
                if npc.speech_timer > 0.0 and npc.speech_text:
                    speaker = npc
                    self.active_speaker = npc
                    break

        bubble_spec = None
        if speaker is not None:
            pos = self._actor_head_pixel(speaker, y_offset=(1.15 if not speaker.alive else 2.38))
            if pos is not None:
                hp_bar = ascii_hp_bar(speaker.hp, speaker.max_hp, 10)
                dmg_s = f" {speaker.last_damage_text}" if speaker.damage_text_timer > 0.0 else ""
                wrapped = textwrap.wrap(f'"{speaker.speech_text}"', width=34)
                b_lines = [f"{speaker.name} {hp_bar} {speaker.hp}/{speaker.max_hp}{dmg_s}"] + wrapped
                if speaker is best_npc and speaker.alive:
                    b_lines.append("[E] Ny setning  [F] Sverd  [X] 10x")
                bubble_spec = (_ascii_box(b_lines, pointer=True), pos[0], pos[1])

        prompt_lines = None
        prompt_anchor = None
        if best_npc is not None and best_npc is not speaker:
            pos = self._actor_head_pixel(best_npc, y_offset=(1.15 if not best_npc.alive else 2.32))
            if pos is not None:
                hp_bar = ascii_hp_bar(best_npc.hp, best_npc.max_hp, 10)
                st_txt = "SLAAATT UT" if not best_npc.alive else "[E] Snakk  [F] Sverd  [X] 10x Virvel"
                prompt_lines = [f"{best_npc.name} {hp_bar} {best_npc.hp}/{best_npc.max_hp}", st_txt]
                prompt_anchor = pos
        elif not self.in_interior and self.nearby_door_building is not None:
            b = self.nearby_door_building
            pos = self._actor_head_pixel(self.player, y_offset=2.45)
            if pos is not None:
                prompt_lines = [f"[G]/[E] Gaa inn i {b.address}", f"({b.floors} etasjer - alt i 3D ASCII)"]
                prompt_anchor = pos
        elif not self.in_interior and self.nearby_ruin_building is not None:
            rb = self.nearby_ruin_building
            pos = self._actor_head_pixel(self.player, y_offset=2.45)
            if pos is not None:
                prompt_lines = [f"RUIN: {rb.address}", "Bygningen er rasert - kan ikke gaa inn"]
                prompt_anchor = pos
        elif self.in_interior and self.interior_trigger[0] is not None:
            pos = self._actor_head_pixel(self.player, y_offset=2.45)
            if pos is not None:
                prompt_lines = [self.interior_trigger[1]]
                prompt_anchor = pos

        prompt_spec = (_ascii_box(prompt_lines, pointer=True), prompt_anchor[0], prompt_anchor[1]) if (prompt_lines and prompt_anchor) else None

        if self.banner_timer > 0.0:
            self.banner_timer = max(0.0, self.banner_timer - dt)
        banner_lines = []
        if self.banner_timer > 0.0 and self.banner_text:
            banner_lines.append(self.banner_text)
        if self.player.combat_msg_timer > 0.0 and self.player.last_combat_msg:
            banner_lines.append(self.player.last_combat_msg)
        if self.rebaking_ruins:
            pct_s = ""
            if self.rebake_progress is not None:
                d_r, t_r = self.rebake_progress
                pct_s = f" {int(100 * d_r / max(1, t_r))}%"
            banner_lines.append(f"{self.rebake_label}{pct_s}")
        banner_txt = _ascii_box(banner_lines, pointer=False) if banner_lines else None
        minimap_txt = self._get_cached_minimap() if self.show_minimap else None
        return bubble_spec, prompt_spec, banner_txt, minimap_txt

    def _collect_gdi_overlays(self, dt, active_npcs):
        """Bygger flimmerfrie GDI-overlegg uten ett eneste Tk-layout- eller bbox()-kall (< 0.05 ms)."""
        bubble_spec, prompt_spec, banner_txt, minimap_txt = self._compute_overlay_boxes(dt, active_npcs)
        overlays = []
        vw, vh = self.viewport.viewport_size()
        sx = self.viewport.scroll_x
        sy = self.viewport.scroll_y

        if self.micro_mode:
            c_map = (self.PURE_BG, self.PURE_FG)
            c_ban = (self.PURE_BG, self.PURE_FG)
            c_prm = (self.PURE_BG, self.PURE_FG)
            c_bub = (self.PURE_BG, self.PURE_FG)
        else:
            c_map = ("#090e18", "#b9d1f2")
            c_ban = ("#101827", "#ffd97d")
            c_prm = ("#0e1624", self.ACCENT)
            c_bub = ("#0c121d", "#f2f6ff")

        if minimap_txt:
            mw, _mh = self.viewport.measure_box(minimap_txt, use_map_font=True)
            mx = sx + max(8, vw - mw - 10)
            my = sy + 10
            overlays.append((minimap_txt, mx, my, c_map[0], c_map[1], True))

        if banner_txt:
            overlays.append((banner_txt, sx + 10, sy + 10, c_ban[0], c_ban[1], False))

        if prompt_spec is not None:
            p_txt, ax, ay = prompt_spec
            pw, ph = self.viewport.measure_box(p_txt, use_map_font=False)
            px = max(sx + 8, min(sx + vw - pw - 8, int(ax - pw * 0.5)))
            py = max(sy + 8, min(sy + vh - ph - 8, int(ay - ph - 6)))
            overlays.append((p_txt, px, py, c_prm[0], c_prm[1], False))

        if bubble_spec is not None:
            b_txt, ax, ay = bubble_spec
            bw, bh = self.viewport.measure_box(b_txt, use_map_font=False)
            bx = max(sx + 8, min(sx + vw - bw - 8, int(ax - bw * 0.5)))
            by = max(sy + 8, min(sy + vh - bh - 8, int(ay - bh - 6)))
            overlays.append((b_txt, bx, by, c_bub[0], c_bub[1], False))

        return overlays

    def _update_overlays(self, dt, active_npcs):
        """Fallback for ikke-Windows (tk.Text): bruker analytisk posisjonering uten bbox()-flush."""
        bubble_spec, prompt_spec, banner_txt, minimap_txt = self._compute_overlay_boxes(dt, active_npcs)

        if bubble_spec is not None:
            txt, ax, ay = bubble_spec
            changed = self.bubble_lbl.cget("text") != txt
            if changed:
                self.bubble_lbl.configure(text=txt)
            self._place_above(self.bubble_lbl, ax, ay, margin_y=6, text_changed=changed)
        else:
            self.bubble_lbl.place_forget()

        if prompt_spec is not None:
            p_txt, ax, ay = prompt_spec
            changed = self.prompt_lbl.cget("text") != p_txt
            if changed:
                self.prompt_lbl.configure(text=p_txt)
            self._place_above(self.prompt_lbl, ax, ay, margin_y=6, text_changed=changed)
        else:
            self.prompt_lbl.place_forget()

        if banner_txt:
            if self.banner_lbl.cget("text") != banner_txt:
                self.banner_lbl.configure(text=banner_txt)
            self.banner_lbl.place(x=10, y=10)
        else:
            self.banner_lbl.place_forget()

        if minimap_txt:
            if self.minimap_lbl.cget("text") != minimap_txt:
                self.minimap_lbl.configure(text=minimap_txt)
                self.minimap_lbl.update_idletasks()
            tw = max(240, self.text.winfo_width())
            mw = self.minimap_lbl.winfo_reqwidth()
            self.minimap_lbl.place(x=max(8, tw - mw - 10), y=10)
        else:
            self.minimap_lbl.place_forget()

    def _tick(self):
        if self.closed or not self.root.winfo_exists():
            return

        now = time.perf_counter()
        tick_t0 = now
        dt = now - self.last_frame_t
        self.last_frame_t = now
        if dt > 1e-4:
            inst_fps = min(240.0, 1.0 / dt)
            self.fps_ema = self.fps_ema * 0.85 + inst_fps * 0.15

        if self.loading:
            if self.load_error is not None:
                self.loading = False
                self.status_var.set(f"Feil ved rendring: {self.load_error}")
            elif self.pending_world is not None:
                bake_micro, fb = self.pending_world
                self.pending_world = None
                if bake_micro == self.micro_mode:
                    self._put_ram_cache(fb, micro=bake_micro)
                    self.world = fb
                    self._write_full_world()
                    self.loading = False
                    elapsed = now - self.load_t0
                    _, _, from_cache = self.load_progress
                    src = "cache" if from_cache else f"{elapsed:.1f}s"
                    self.status_var.set(f"Klar ({src}) — [C] GDI Mikro-Farge 2px | [F] Sverd | [X] 10x Virvel")
                    if not self.in_interior:
                        self._schedule_exterior_neighbors()
            else:
                done, total, _ = self.load_progress
                pct = int(100 * done / max(1, total))
                elapsed = now - self.load_t0
                tag = "GDI Mikro-2px" if self.micro_mode else "3D-nattscene"
                self.status_var.set(
                    f"Raytracer {tag}: {pct}% ({elapsed:.1f}s) — lagres i .cache for lynrask neste start"
                )
            self.root.after(26, self._tick)
            return

        # Sjekk om soemloes bakgrunns-oppdatering (ruiner eller skarp HD 2px) er ferdig!
        if self.pending_seamless_world is not None:
            rebake_micro, fb_new = self.pending_seamless_world
            self.pending_seamless_world = None
            self.rebaking_ruins = False
            self.rebake_progress = None
            if rebake_micro == self.micro_mode:
                self._put_ram_cache(fb_new, micro=rebake_micro)
                if self.world is not None and fb_new.cam["key"] == self.world.cam["key"]:
                    self.world = fb_new
                    self._write_full_world()
                    if not self.in_interior:
                        self._schedule_exterior_neighbors()

        if self.world is not None:
            move_right = (1.0 if ("d" in self.keys_down or "right" in self.keys_down) else 0.0) - (
                1.0 if ("a" in self.keys_down or "left" in self.keys_down) else 0.0
            )
            move_fwd = (1.0 if ("w" in self.keys_down or "up" in self.keys_down) else 0.0) - (
                1.0 if ("s" in self.keys_down or "down" in self.keys_down) else 0.0
            )
            sprint = "shift" in self.keys_down
            jump_held = "space" in self.keys_down

            cur_vec = (move_right, move_fwd)
            if self.latched_cam_basis is not None:
                if cur_vec == (0.0, 0.0) or (self.latched_move_vec is not None and cur_vec != self.latched_move_vec):
                    self.latched_cam_basis = None
                    self.latched_move_vec = None
                elif self.latched_move_vec is None:
                    self.latched_move_vec = cur_vec

            if self.latched_cam_basis is not None:
                cam_right, cam_fwd = self.latched_cam_basis
            else:
                cam_right, cam_fwd = self.world.cam["right"], self.world.cam["fwd"]

            if self.in_interior:
                colliders = self.interior_scene.get_colliders()
                bounds = (
                    -self.interior_scene.ROOM_HX + 0.35,
                    self.interior_scene.ROOM_HX - 0.35,
                    -self.interior_scene.ROOM_HZ + 0.35,
                    self.interior_scene.ROOM_HZ - 0.35,
                )
                active_npcs = self._get_active_npcs()
                nearby_npcs = active_npcs
                self.player.step(dt, move_right, move_fwd, sprint, jump_held, cam_right, cam_fwd, colliders, bounds, nearby_npcs)
                for npc in active_npcs:
                    npc.step_near(dt, self.player, active_npcs, colliders, bounds)
                self.nearby_door_building = None
                self.nearby_ruin_building = None
                self.interior_trigger = self.interior_scene.check_portal_trigger(self.player.x, self.player.y, self.player.z)

                if self.interior_scene.has_up and self.player.x > 5.0 and self.player.z > 4.25 and self.player.y >= 1.55:
                    self._enter_building_floor(self.cur_building, self.cur_floor + 1, from_action="up")
                    self.root.after(1, self._tick)
                    return

                lamps_fn = lambda _x, _z: [(lx, ly, lz, lp, 3.2) for lx, ly, lz, lp in self.interior_scene.lights]
                visible_actors = [self.player] + active_npcs
            else:
                colliders = self.city.get_local_colliders(self.player.x, self.player.z)
                bounds = (1.5, CITY_SIZE - 1.5, 1.5, CITY_SIZE - 1.5)
                px, pz = self.player.x, self.player.z
                nearby_npcs = []
                for npc in self.outdoor_npcs:
                    if abs(npc.x - px) < 46.0 and abs(npc.z - pz) < 46.0:
                        nearby_npcs.append(npc)
                    else:
                        npc.step_far(dt)

                self.player.step(dt, move_right, move_fwd, sprint, jump_held, cam_right, cam_fwd, colliders, bounds, nearby_npcs)

                if self.player.pending_demolish_event:
                    self.player.pending_demolish_event = False
                    self._handle_demolition_impact()
                    colliders = self.city.get_local_colliders(self.player.x, self.player.z)

                for npc in nearby_npcs:
                    n_col = self.city.get_local_colliders(npc.x, npc.z) if (abs(npc.x - px) > 20.0 or abs(npc.z - pz) > 20.0) else colliders
                    npc.step_near(dt, self.player, nearby_npcs, n_col, bounds)

                self.nearby_door_building = self.city.find_nearby_door(self.player.x, self.player.y, self.player.z)
                self.nearby_ruin_building = (
                    None if self.nearby_door_building is not None
                    else self.city.find_nearby_ruin(self.player.x, self.player.y, self.player.z)
                )
                self.interior_trigger = (None, None)

                pr_p = project_point_to_grid(
                    self.player.x, self.player.y + 1.1, self.player.z,
                    self.world.cam, self.world.rows, self.world.cols, self.world.img_aspect,
                )
                pcol = pr_p[0] if pr_p is not None else None
                prow = pr_p[1] if pr_p is not None else None
                ngx, ngz, nax = pick_exterior_camera_zone(
                    self.zone_gx, self.zone_gz, self.zone_axis,
                    self.player.x, self.player.z,
                    pcol, prow, self.world.cols, self.world.rows,
                )
                if (ngx, ngz, nax) != (self.zone_gx, self.zone_gz, self.zone_axis):
                    self.zone_gx, self.zone_gz, self.zone_axis = ngx, ngz, nax
                    cam = build_street_camera(self.city, ngx, ngz, nax, self.zone_flip)
                    self._activate_camera(cam, announce=True)
                    if self.loading:
                        self.root.after(12, self._tick)
                        return

                lamps_fn = lambda lx, lz: self.city.get_nearby_lamps(lx, lz, radius=20.0)
                active_npcs = nearby_npcs
                visible_actors = [self.player] + nearby_npcs

            if self.need_full_redraw:
                self._write_full_world()

            base_lines = self._get_world_lines(self.world)
            phase_luts = self._get_micro_phase_luts() if self.micro_mode else None

            if self.use_gdi:
                dirty_spans = composite_actors_spans(
                    actors=visible_actors,
                    cam=self.world.cam,
                    rows=self.world.rows,
                    cols=self.world.cols,
                    img_aspect=self.world.img_aspect,
                    world_lum=self.world.lum,
                    world_z=self.world.zbuf,
                    base_lines=base_lines,
                    ramp=self.world.ramp,
                    lamps_provider=lamps_fn,
                    is_interior=self.in_interior,
                    world_mat=self.world.mat,
                    phase_luts=phase_luts,
                )
                overlays = self._collect_gdi_overlays(dt, active_npcs)
                self.viewport.render_frame(dirty_spans, overlays)
            else:
                dirty_map = composite_actors_into_rows(
                    actors=visible_actors,
                    cam=self.world.cam,
                    rows=self.world.rows,
                    cols=self.world.cols,
                    img_aspect=self.world.img_aspect,
                    world_lum=self.world.lum,
                    world_z=self.world.zbuf,
                    base_lines=base_lines,
                    ramp=self.world.ramp,
                    lamps_provider=lamps_fn,
                    is_interior=self.in_interior,
                    world_mat=self.world.mat,
                    phase_luts=phase_luts,
                )

                cur_dirty = set(dirty_map.keys())
                to_update = cur_dirty | self.prev_dirty_rows
                if to_update:
                    self.text.configure(state="normal")
                    for u0, u1 in _merge_row_indices(to_update):
                        lines_block = [
                            dirty_map[r] if r in dirty_map else base_lines[r]
                            for r in range(u0, u1 + 1)
                        ]
                        self.text.delete(f"{u0 + 1}.0", f"{u1 + 1}.end")
                        self.text.insert(f"{u0 + 1}.0", "\n".join(lines_block))
                    self.text.configure(state="disabled")
                self.prev_dirty_rows = cur_dirty
                self._update_overlays(dt, active_npcs)

            # Oppdater topplinjen maks ~12 Hz (eller umiddelbart ved hint) for aa unngaa unnoodig Tcl-tegning
            urgent_hint = (now < self.status_hint_until and bool(self.status_hint))
            if urgent_hint or (now - self._last_status_t) >= 0.08:
                hp_bar = ascii_hp_bar(self.player.hp, self.player.max_hp, 12)
                if self.player.whirl_timer > 0.0:
                    super_txt = "VIRVEL 10x!"
                elif self.player.whirl_cd > 0.0:
                    super_txt = f"{self.player.whirl_cd:.1f}s"
                else:
                    super_txt = "KLAR"

                loc_txt = (
                    f"INNE {self.cur_building.address} Etg {self.cur_floor}/{self.cur_building.floors}"
                    if self.in_interior
                    else f"{self.world.cam['name']}"
                )
                if urgent_hint:
                    new_fg = self.PURE_FG if self.micro_mode else self.FG_LIGHT
                    new_txt = self.status_hint
                elif self.micro_mode:
                    cal_tag = "GDI-Kalibrert" if self.micro_engine.is_live_calibrated else "Consolas-2px"
                    st = self.micro_palette.styles[0 if self.selected_mat is None else self.selected_mat]
                    seq_txt = self.micro_engine.sample_sequence_text(st)
                    hd_s = " [Preview]" if self.world.is_preview else ""
                    new_fg = self.PURE_FG
                    new_txt = (
                        f"GDI MIKRO-2PX ({cal_tag}) | {self.world.cols}x{self.world.rows}{hd_s} | "
                        f"HP {hp_bar} {self.player.hp:3d} | Super(X):[{super_txt}] | Rasert:{self.city.demolished_count} | "
                        f"Sekv:'{seq_txt}' | {self.fps_ema:.0f} FPS"
                    )
                else:
                    new_fg = self.HP_LOW if self.player.hp <= 30 else self.FG_LIGHT
                    new_txt = (
                        f"HP {hp_bar} {self.player.hp:3d}/{self.player.max_hp} | Super(X):[{super_txt}] | "
                        f"Rasert:{self.city.demolished_count}/1024 | {loc_txt} | {self.fps_ema:.0f} FPS"
                    )
                if new_fg != self._last_status_fg:
                    self.status_lbl.configure(fg=new_fg)
                    self._last_status_fg = new_fg
                if new_txt != self._last_status_text:
                    self.status_var.set(new_txt)
                    self._last_status_text = new_txt
                self._last_status_t = now

        # Adaptiv 120 FPS-takt (fjerner den gamle faste after(24)-ventingen!)
        work_ms = (time.perf_counter() - tick_t0) * 1000.0
        delay_ms = max(1, int(8.33 - work_ms))
        self.root.after(delay_ms, self._tick)

    def _on_close(self):
        self.closed = True
        for tid in list(self.release_timers.values()):
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self.release_timers.clear()
        if self.viewport is not None:
            self.viewport.destroy_gdi()
        self.root.destroy()

    def run(self):
        cam0 = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
        if self.start_micro:
            self.root.after(15, lambda: self._apply_mode(True))
        else:
            self.root.after(15, lambda: self._activate_camera(cam0, announce=True))
        self.root.after(40, self._tick)
        self.root.mainloop()
