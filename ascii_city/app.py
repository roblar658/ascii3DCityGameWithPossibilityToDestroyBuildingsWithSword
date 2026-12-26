"""Interaktivt morkt natt-Tkinter-vindu: 1 024 bygninger, 120+ folk, interioer, HP, sverd og 10x virvelangrep."""

from collections import OrderedDict
import math
import os
import textwrap
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

from .character import composite_actors_into_rows, project_point_to_grid
from .city_gen import CELL_SIZE, CITY_SIZE, GRID_N, SIDEWALK_Y, SPAWN_GX, SPAWN_GZ, CityGrid
from .exterior_scene import build_street_camera, pick_exterior_camera_zone
from .interior_scene import InteriorRoomScene, build_interior_camera
from .math3d import ascii_hp_bar
from .npcs import CitizenNPC, create_city_npcs, create_indoor_npcs
from .physics import PlayerPhysics
from .renderer import bake_camera_view, demolished_sig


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
    """Mork 3D ASCII-storby med 1 024 bygninger, 120 folk, interioer, HP, sverd og 10x virvelangrep."""

    BG_DARK = "#06090f"
    FG_LIGHT = "#e6edf7"
    BAR_BG = "#0f1520"
    ACCENT = "#ffd97d"
    HP_LOW = "#ff8a8a"

    def __init__(
        self,
        rows=150,
        font_px=3,
        city_seed=2026,
        use_cache=True,
        use_multiprocessing=True,
        img_aspect=1.68,
    ):
        self.rows = rows
        self.default_font_px = font_px
        self.font_px = font_px
        self.city_seed = city_seed
        self.use_multiprocessing = use_multiprocessing
        self.img_aspect = img_aspect

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.cache_dir = os.path.join(project_root, ".cache") if use_cache else None

        self.city = CityGrid(seed=city_seed)
        sx, sy, sz = self.city.get_spawn_position()
        self.player = PlayerPhysics(sx, sy, sz)
        self.outdoor_npcs = create_city_npcs(self.city, count=120, seed=city_seed)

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

        # LRU-minnecache (nokkel: (cam["key"], ruin_sig))
        self.frame_cache = OrderedDict()
        self.max_ram_frames = 28
        self.world = None
        self.grid_cols = 0

        # Asynkron baking (blokkerende ved foerste last + soemloes bakgrunns-rebake ved rasering!)
        self.loading = False
        self.load_token = 0
        self.load_progress = (0, rows, False)
        self.load_error = None
        self.pending_world = None
        self.load_t0 = 0.0

        self.rebake_token = 0
        self.pending_seamless_world = None
        self.rebaking_ruins = False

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

        # Tastatur og render
        self.prev_dirty_rows = set()
        self.keys_down = set()
        self.release_timers = {}
        self.last_frame_t = time.perf_counter()
        self.fps_ema = 30.0
        self.closed = False

        self._build_ui()
        self._bind_events()

    def _build_ui(self):
        self.root = tk.Tk()
        self.root.title("3D Natt-ASCII Storby (1 024 bygg, 120+ folk, HP, Sverd & 10x Virvelangrep)")
        self.root.configure(bg=self.BG_DARK)

        families = set(tkfont.families(self.root))
        chosen_family = "Courier"
        for cand in ("Consolas", "DejaVu Sans Mono", "Liberation Mono", "Menlo", "Courier New"):
            if cand in families:
                chosen_family = cand
                break

        self.mono_font = tkfont.Font(root=self.root, family=chosen_family, size=-self.font_px)
        self.ui_font = tkfont.Font(root=self.root, family=chosen_family, size=9)
        self.ascii_ui_font = tkfont.Font(root=self.root, family=chosen_family, size=8, weight="bold")
        self.map_font = tkfont.Font(root=self.root, family=chosen_family, size=7)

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

        self.frame = tk.Frame(self.root, bg=self.BG_DARK)
        self.frame.pack(fill="both", expand=True)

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
        self.frame.grid_rowconfigure(0, weight=1)
        self.frame.grid_columnconfigure(0, weight=1)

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

        self.bottom_bar = tk.Frame(self.root, bg=self.BAR_BG, padx=8, pady=3)
        self.bottom_bar.pack(fill="x")
        self.help_var = tk.StringVar(
            value=(
                "[WASD/Piler] Gaa  [Space] Hopp  [F/VKlikk] Sverd  [X/V/HKlikk] SUPER 10x VIRVEL (Raserer bygg!)  "
                "[E] Snakk  [G] Inn/Ut/Trapp  [Q] Snu  [M] Kart  [R] Nullstill  [Esc] Avslutt"
            )
        )
        self.help_lbl = tk.Label(
            self.bottom_bar,
            textvariable=self.help_var,
            font=self.ui_font,
            bg=self.BAR_BG,
            fg="#b8c4d9",
            anchor="w",
        )
        self.help_lbl.pack(side="left", fill="x", expand=True)

    def _measure_grid(self):
        char_w = max(1.0, self.mono_font.measure("M" * 120) / 120.0)
        line_h = max(1.0, float(self.mono_font.metrics("linespace")))
        char_aspect = max(1.3, min(2.6, line_h / char_w))
        cols = max(120, round(self.rows * self.img_aspect * char_aspect))
        return cols, char_w, line_h

    def _resize_window(self, cols, char_w, line_h):
        req_w = int(cols * char_w) + 20
        req_h = int(self.rows * line_h) + 66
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

    def _bind_events(self):
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<KeyPress>", self._on_key_press)
        self.root.bind("<KeyRelease>", self._on_key_release)
        self.root.bind("<FocusOut>", self._on_focus_out)
        self.text.bind("<Button-1>", lambda _e: self.player.request_sword_swing())
        self.text.bind("<Button-3>", lambda _e: self._trigger_super_whirlwind())

    @staticmethod
    def _norm_key(keysym):
        k = keysym.lower()
        if k in ("shift_l", "shift_r"):
            return "shift"
        if k in ("return", "kp_enter"):
            return "return"
        return k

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
            if k == "q" and not self.in_interior:
                self.zone_flip = not self.zone_flip
                cam = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
                self._activate_camera(cam, announce=True)
            elif k == "m":
                self.show_minimap = not self.show_minimap
                if not self.show_minimap:
                    self.minimap_lbl.place_forget()
            elif k == "r":
                self._reset_to_city_center()
            elif k in ("plus", "equal", "kp_add"):
                self._set_zoom(1)
            elif k in ("minus", "kp_subtract"):
                self._set_zoom(-1)
            elif k == "0":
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
        if delta == 0:
            self.font_px = self.default_font_px
        else:
            self.font_px = max(2, min(12, self.font_px + delta))
        self.mono_font.configure(size=-self.font_px)
        if self.world is not None:
            char_w = max(1.0, self.mono_font.measure("M" * 120) / 120.0)
            line_h = max(1.0, float(self.mono_font.metrics("linespace")))
            self._resize_window(self.world.cols, char_w, line_h)

    def _trigger_super_whirlwind(self):
        """Utloser 10x Super Sverd-virvelangrep (fungerer baade ute og ved aa sprenge seg ut innenfra!)."""
        if not self.player.alive or self.player.whirl_cd > 0.0 or self.player.whirl_timer > 0.0:
            return

        if self.in_interior and self.cur_building is not None:
            # Raserer hele bygningen innenfra og kaster spilleren ut paa gaten i et flammehav av ASCII!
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

        # Start soemloes bakgrunns-oppdatering av gjeldende kameravisning (uten frys!)
        if self.world is not None and not self.in_interior:
            self._start_seamless_rebake(self.world.cam)

    def _start_seamless_rebake(self, cam):
        """Re-raytracer naavaerende utendors-kamera med de nye ruinene i bakgrunnen og bytter inn soemloest."""
        if self.grid_cols <= 0:
            return
        self.rebake_token += 1
        token = self.rebake_token
        self.rebaking_ruins = True
        self.pending_seamless_world = None

        rows = self.rows
        cols = self.grid_cols
        img_aspect = self.img_aspect
        seed = self.city_seed
        dem_coords = self.city.visible_demolished_tuple(cam["origin"])
        cache_dir = self.cache_dir
        use_mp = self.use_multiprocessing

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
                )
                if not self.closed and token == self.rebake_token:
                    self.pending_seamless_world = fb
            except Exception:
                if token == self.rebake_token:
                    self.rebaking_ruins = False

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

    def _put_ram_cache(self, fb):
        k = fb.key
        self.frame_cache[k] = fb
        self.frame_cache.move_to_end(k)
        while len(self.frame_cache) > self.max_ram_frames:
            self.frame_cache.popitem(last=False)

    def _dem_coords_for_cam(self, cam):
        if cam["mode"] == "interior":
            return ()
        return self.city.visible_demolished_tuple(cam["origin"])

    def _prebake_cameras(self, cams):
        if self.grid_cols <= 0:
            return
        to_do = []
        with self.prebake_lock:
            for c in cams:
                dem = self._dem_coords_for_cam(c)
                k = (c["key"], demolished_sig(dem))
                if k not in self.frame_cache and k not in self.prebaking_keys:
                    self.prebaking_keys.add(k)
                    to_do.append((c, dem, k))
        if not to_do:
            return

        rows = self.rows
        cols = self.grid_cols
        img_aspect = self.img_aspect
        seed = self.city_seed
        cache_dir = self.cache_dir
        use_mp = self.use_multiprocessing
        cpu_cnt = os.cpu_count() or 1
        bg_workers = max(1, min(4, cpu_cnt - 1))

        def bg_worker():
            for cam, dem, k in to_do:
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
                        self._put_ram_cache(fb)
                except Exception:
                    pass
                finally:
                    with self.prebake_lock:
                        self.prebaking_keys.discard(k)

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
        key = (cam["key"], demolished_sig(dem))
        fb = self.frame_cache.get(key)
        if fb is not None:
            self.frame_cache.move_to_end(key)
            self.loading = False
            self.rebaking_ruins = False
            self.pending_seamless_world = None
            self.world = fb
            self._write_full_world()
            if not self.in_interior:
                self._schedule_exterior_neighbors()
            return

        self._start_bake(cam, dem)

    def _start_bake(self, cam, dem_coords):
        self.load_token += 1
        token = self.load_token
        self.loading = True
        self.pending_world = None
        self.pending_seamless_world = None
        self.rebaking_ruins = False
        self.load_error = None
        self.load_t0 = time.perf_counter()

        if self.grid_cols <= 0:
            cols, char_w, line_h = self._measure_grid()
            self.grid_cols = cols
            self._resize_window(cols, char_w, line_h)
        else:
            cols = self.grid_cols

        self.load_progress = (0, self.rows, False)
        self.prompt_lbl.place_forget()
        self.bubble_lbl.place_forget()
        self.text.configure(state="normal", width=cols, height=self.rows)
        self.text.delete("1.0", "end")
        self.status_var.set(f"Raytracer {cam['name']} ({cols}x{self.rows} ASCII)... 0%")
        self.text.configure(state="disabled")

        rows = self.rows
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
                    self.pending_world = fb
            except Exception as exc:
                if token == self.load_token:
                    self.load_error = str(exc)

        threading.Thread(target=worker, daemon=True).start()

    def _write_full_world(self):
        if self.world is None:
            return
        self.text.configure(state="normal", width=self.world.cols, height=self.world.rows)
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(self.world.base_lines))
        self.text.configure(state="disabled")
        self.prev_dirty_rows = set()

    def _actor_head_pixel(self, actor, y_offset=2.32):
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
        c_i = max(0, min(self.world.cols - 1, int(round(col_f))))
        r_i = max(0, min(self.world.rows - 1, int(round(row_f))))
        bbox = self.text.bbox(f"{r_i + 1}.{c_i}")
        if bbox is None:
            return None
        bx, by, bw, _ = bbox
        return bx + bw * 0.5, by

    def _place_above(self, widget, anchor_x, anchor_y, margin_y=8):
        widget.update_idletasks()
        w = widget.winfo_reqwidth()
        h = widget.winfo_reqheight()
        tw = max(w + 16, self.text.winfo_width())
        th = max(h + 16, self.text.winfo_height())
        px = int(anchor_x - w * 0.5)
        py = int(anchor_y - h - margin_y)
        px = max(8, min(tw - w - 8, px))
        py = max(8, min(th - h - 8, py))
        widget.place(x=px, y=py)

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

    def _update_overlays(self, dt, active_npcs):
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

        if speaker is not None:
            pos = self._actor_head_pixel(speaker, y_offset=(1.15 if not speaker.alive else 2.38))
            if pos is not None:
                hp_bar = ascii_hp_bar(speaker.hp, speaker.max_hp, 10)
                dmg_s = f" {speaker.last_damage_text}" if speaker.damage_text_timer > 0.0 else ""
                wrapped = textwrap.wrap(f'"{speaker.speech_text}"', width=34)
                b_lines = [f"{speaker.name} {hp_bar} {speaker.hp}/{speaker.max_hp}{dmg_s}"] + wrapped
                if speaker is best_npc and speaker.alive:
                    b_lines.append("[E] Ny setning  [F] Sverd  [X] 10x")
                txt = _ascii_box(b_lines, pointer=True)
                if self.bubble_lbl.cget("text") != txt:
                    self.bubble_lbl.configure(text=txt)
                self._place_above(self.bubble_lbl, pos[0], pos[1], margin_y=6)
            else:
                self.bubble_lbl.place_forget()
        else:
            self.bubble_lbl.place_forget()

        # Interaksjonsmelding (NPC, intakt inngangsdor, rasert ruin eller trapp)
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

        if prompt_lines is not None and prompt_anchor is not None:
            p_txt = _ascii_box(prompt_lines, pointer=True)
            if self.prompt_lbl.cget("text") != p_txt:
                self.prompt_lbl.configure(text=p_txt)
            self._place_above(self.prompt_lbl, prompt_anchor[0], prompt_anchor[1], margin_y=6)
        else:
            self.prompt_lbl.place_forget()

        if self.banner_timer > 0.0:
            self.banner_timer = max(0.0, self.banner_timer - dt)
        banner_lines = []
        if self.banner_timer > 0.0 and self.banner_text:
            banner_lines.append(self.banner_text)
        if self.player.combat_msg_timer > 0.0 and self.player.last_combat_msg:
            banner_lines.append(self.player.last_combat_msg)
        if self.rebaking_ruins:
            banner_lines.append("Oppdaterer 3D-ruiner i bakgrunnen...")
        if banner_lines:
            b_txt = _ascii_box(banner_lines, pointer=False)
            if self.banner_lbl.cget("text") != b_txt:
                self.banner_lbl.configure(text=b_txt)
            self.banner_lbl.place(x=10, y=10)
        else:
            self.banner_lbl.place_forget()

        if self.show_minimap:
            self.minimap_tick = (self.minimap_tick + 1) % 8
            if self.minimap_tick == 1 or not self.minimap_lbl.cget("text"):
                m_txt = self._render_ascii_minimap()
                self.minimap_lbl.configure(text=m_txt)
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
        dt = now - self.last_frame_t
        self.last_frame_t = now
        if dt > 1e-4:
            inst_fps = min(60.0, 1.0 / dt)
            self.fps_ema = self.fps_ema * 0.85 + inst_fps * 0.15

        if self.loading:
            if self.load_error is not None:
                self.loading = False
                self.status_var.set(f"Feil ved rendring: {self.load_error}")
            elif self.pending_world is not None:
                fb = self.pending_world
                self.pending_world = None
                self._put_ram_cache(fb)
                self.world = fb
                self._write_full_world()
                self.loading = False
                elapsed = now - self.load_t0
                _, _, from_cache = self.load_progress
                src = "cache" if from_cache else f"{elapsed:.1f}s"
                self.status_var.set(f"Klar ({src}) — [F] Sverd | [X] 10x Virvelangrep (raserer bygg!) | [G] Inn i bygg")
                if not self.in_interior:
                    self._schedule_exterior_neighbors()
            else:
                done, total, _ = self.load_progress
                pct = int(100 * done / max(1, total))
                elapsed = now - self.load_t0
                self.status_var.set(
                    f"Raytracer 3D-nattscene: {pct}% ({elapsed:.1f}s) — lagres i .cache for lynrask neste start"
                )
            self.root.after(26, self._tick)
            return

        # Sjekk om soemloes bakgrunns-oppdatering av ny-raserte 3D-ruiner er ferdig!
        if self.pending_seamless_world is not None and not self.in_interior:
            fb_new = self.pending_seamless_world
            self.pending_seamless_world = None
            self.rebaking_ruins = False
            self._put_ram_cache(fb_new)
            if self.world is not None and fb_new.cam["key"] == self.world.cam["key"]:
                self.world = fb_new
                self._write_full_world()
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
                    self.root.after(24, self._tick)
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

                # Utloes rasering av alle bygninger rundt naar 10x-virvelsverdet treffer!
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

                # Automatisk kamerabytte ved skjermkanten / ny gate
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
                        self.root.after(24, self._tick)
                        return

                lamps_fn = lambda lx, lz: self.city.get_nearby_lamps(lx, lz, radius=20.0)
                active_npcs = nearby_npcs
                visible_actors = [self.player] + nearby_npcs

            dirty_map = composite_actors_into_rows(
                actors=visible_actors,
                cam=self.world.cam,
                rows=self.world.rows,
                cols=self.world.cols,
                img_aspect=self.world.img_aspect,
                world_lum=self.world.lum,
                world_z=self.world.zbuf,
                base_lines=self.world.base_lines,
                ramp=self.world.ramp,
                lamps_provider=lamps_fn,
                is_interior=self.in_interior,
            )

            cur_dirty = set(dirty_map.keys())
            to_update = cur_dirty | self.prev_dirty_rows
            if to_update:
                self.text.configure(state="normal")
                for u0, u1 in _merge_row_indices(to_update):
                    lines_block = [
                        dirty_map[r] if r in dirty_map else self.world.base_lines[r]
                        for r in range(u0, u1 + 1)
                    ]
                    self.text.delete(f"{u0 + 1}.0", f"{u1 + 1}.end")
                    self.text.insert(f"{u0 + 1}.0", "\n".join(lines_block))
                self.text.configure(state="disabled")
            self.prev_dirty_rows = cur_dirty

            self._update_overlays(dt, active_npcs)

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
            self.status_lbl.configure(fg=(self.HP_LOW if self.player.hp <= 30 else self.FG_LIGHT))
            self.status_var.set(
                f"HP {hp_bar} {self.player.hp:3d}/{self.player.max_hp} | Super(X):[{super_txt}] | "
                f"Rasert:{self.city.demolished_count}/1024 | {loc_txt} | {self.fps_ema:.0f} FPS"
            )

        self.root.after(24, self._tick)

    def _on_close(self):
        self.closed = True
        for tid in list(self.release_timers.values()):
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass
        self.release_timers.clear()
        self.root.destroy()

    def run(self):
        cam0 = build_street_camera(self.city, self.zone_gx, self.zone_gz, self.zone_axis, self.zone_flip)
        self.root.after(15, lambda: self._activate_camera(cam0, announce=True))
        self.root.after(40, self._tick)
        self.root.mainloop()
