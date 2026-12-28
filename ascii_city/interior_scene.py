"""3D-raytracet ASCII-interioer for enhver av de 1 024 bygningene og enhver etasje."""

import math
from .math3d import clamp01, hash_float, ray_box, ray_cyl_y, ray_sphere, smoothstep
from .micro_color import MAT_BUILDING, MAT_LIGHT, MAT_NATURE, MAT_SKY, MAT_STREET


def build_interior_camera(b, floor_num):
    """Bygger perspektivkamera inne i rommet til bygning b, etasje floor_num (1..b.floors)."""
    # Romdimensjoner: X in [-7.2, 7.2], Y in [0.0, 3.85], Z in [-5.8, 5.8]
    # Kameraet staar litt oppe i fremre (sor) vegg og ser innover rommet mot nordveggen,
    # store nattvinduer, moebler, trapp opp (hoyre) og utgang/trapp ned (venstre/front).
    ox, oy, oz = 0.0, 3.15, -10.8
    tx, ty, tz = 0.0, 1.55, 1.2

    fx, fy, fz = tx - ox, ty - oy, tz - oz
    fl = 1.0 / math.sqrt(fx * fx + fy * fy + fz * fz)
    fx, fy, fz = fx * fl, fy * fl, fz * fl

    rx, rz = fz, -fx
    rl = 1.0 / math.sqrt(rx * rx + rz * rz)
    rx, ry, rz = rx * rl, 0.0, rz * rl

    ux = fy * rz - fz * ry
    uy = fz * rx - fx * rz
    uz = fx * ry - fy * rx
    tan_y = math.tan(math.radians(23.5))

    return {
        "mode": "interior",
        "key": ("int", b.gx, b.gz, floor_num),
        "gx": b.gx,
        "gz": b.gz,
        "floor": floor_num,
        "name": f"{b.address} — Etasje {floor_num}/{b.floors}",
        "origin": (ox, oy, oz),
        "fwd": (fx, fy, fz),
        "right": (rx, ry, rz),
        "up": (ux, uy, uz),
        "tan_y": tan_y,
    }


class InteriorRoomScene:
    """Komplett 3D-rom med tregulv, panelvegger, nattvinduer, taklampe, trapper opp/ned og moebler."""

    ROOM_HX = 7.2
    ROOM_HZ = 5.4
    ROOM_H = 3.85

    def __init__(self, building, floor_num):
        self.building = building
        self.floor_num = floor_num
        self.has_up = floor_num < building.floors
        self.has_down = floor_num > 1

        # Deterministisk variasjon per bygning og etasje
        r1 = hash_float(building.gx, building.gz, floor_num * 31 + 1)
        r2 = hash_float(building.gx, building.gz, floor_num * 31 + 2)
        r3 = hash_float(building.gx, building.gz, floor_num * 31 + 3)

        self.wall_alb = 0.44 + r1 * 0.16
        self.floor_alb = 0.34 + r2 * 0.14
        self.rug_alb = 0.24 + r3 * 0.18

        # Varm taklampe i midten + vegglampe ved trappene
        self.lights = [
            (0.0, 3.22, 0.2, 22.0),
            (4.8, 2.75, 2.8, 10.0),
            (-4.8, 2.75, 2.2, 9.0),
        ]

        # 3D-trapp OPP langs hoyre bakvegg (hvis ikke oeverste etasje)
        self.stairs_up_steps = []
        self.stairs_up_trigger = None
        if self.has_up:
            # 6 brede trinn oppover langs +X/+Z
            for i in range(6):
                sx0 = 4.65
                sx1 = 6.95
                sz0 = -0.35 + i * 0.72
                sz1 = sz0 + 0.74
                sy1 = 0.24 + i * 0.24
                self.stairs_up_steps.append((sx0, 0.0, sz0, sx1, sy1, sz1))
            # Ovrest repos
            self.stairs_up_steps.append((4.65, 0.0, 3.95, 7.05, 1.68, 5.25))
            self.stairs_up_trigger = (5.8, 4.4)  # (x, z)

        # 3D-trapp NED langs venstre bakvegg (hvis etasje > 1)
        self.stairs_down_steps = []
        self.stairs_down_trigger = None
        if self.has_down:
            self.stairs_down_steps.append((-7.05, 0.0, 3.45, -4.65, 0.26, 5.25))
            self.stairs_down_steps.append((-6.95, 0.0, 2.35, -4.65, 0.14, 3.45))
            self.stairs_down_trigger = (-5.8, 4.2)

        # Utgangsdor (kun i 1. etasje) ved venstre vegg / fremre venstre side
        self.exit_door_pos = (-6.8, -1.6) if floor_num == 1 else None

        # Moebler (bord, bokhylle, trekasse/kommode — alle kan hoppes opp paa!)
        furniture = []
        # Bord i midten/bakre del
        tx_off = -0.8 + r1 * 1.6
        tz_off = 0.6 + r2 * 1.2
        furniture.append((tx_off - 1.25, 0.0, tz_off - 0.75, tx_off + 1.25, 0.78, tz_off + 0.75, "table"))
        # Bokhylle langs bakveggen til venstre for midtvinduet
        furniture.append((-3.6, 0.0, 4.55, -1.6, 2.35, 5.30, "bookshelf"))
        # Kommode / trekasser langs hoyre fremre side
        if r3 > 0.35:
            furniture.append((2.4, 0.0, -3.4, 3.8, 0.82, -2.0, "crate"))
            furniture.append((2.7, 0.82, -3.1, 3.6, 1.44, -2.2, "crate"))
        else:
            furniture.append((1.8, 0.0, 4.55, 3.6, 1.05, 5.30, "bookshelf"))
        # Liten benk ved venstre vegg
        furniture.append((-7.05, 0.0, 0.3, -6.15, 0.56, 2.1, "bench"))
        self.furniture = tuple(furniture)

    def get_spawn_position(self, from_action="enter"):
        """Plasserer spilleren naturlig ved utgangsdor eller trapp ved etasjeskift."""
        if from_action == "enter":
            return -5.0, 0.0, -1.6
        if from_action == "up":
            # Kom opp fra forrige etasje -> staar naer trapp ned
            return -4.1, 0.0, 3.6
        if from_action == "down":
            # Kom ned fra oevre etasje -> staar naer trapp opp
            return 3.9, 0.0, 0.8
        return 0.0, 0.0, -2.2

    def get_colliders(self):
        boxes = []
        # 4 yttervegger
        hx, hz, h = self.ROOM_HX, self.ROOM_HZ, self.ROOM_H
        boxes.append((-hx - 0.6, 0.0, -hz - 0.6, -hx, h, hz + 0.6))
        boxes.append((hx, 0.0, -hz - 0.6, hx + 0.6, h, hz + 0.6))
        boxes.append((-hx, 0.0, hz, hx, h, hz + 0.6))
        boxes.append((-hx, 0.0, -hz - 0.6, hx, h, -hz))
        # Trappetrinn (lav nok til aa gaa rett opp!)
        for st in self.stairs_up_steps:
            boxes.append(st)
        for st in self.stairs_down_steps:
            boxes.append(st)
        # Moebler
        for f in self.furniture:
            boxes.append(f[:6])
        return boxes

    def check_portal_trigger(self, px, py, pz):
        """Returnerer (action, label) hvis spilleren er ved utgang, trapp opp eller trapp ned."""
        if self.exit_door_pos is not None:
            ex, ez = self.exit_door_pos
            if math.hypot(px - ex, pz - ez) < 1.85 and py < 0.9:
                return "exit", f"[G] Gaa ut til {self.building.address}"
        if self.stairs_up_trigger is not None:
            ux, uz = self.stairs_up_trigger
            if math.hypot(px - ux, pz - uz) < 1.85 or (px > 4.6 and pz > 3.1 and py >= 1.15):
                return "up", f"[G] Gaa opp til etasje {self.floor_num + 1}/{self.building.floors}"
        if self.stairs_down_trigger is not None:
            dx_t, dz_t = self.stairs_down_trigger
            if math.hypot(px - dx_t, pz - dz_t) < 1.85:
                return "down", f"[G] Gaa ned til etasje {self.floor_num - 1}/{self.building.floors}"
        return None, None

    def lamp_light_boost(self, hx, hy, hz, nx, ny, nz):
        boost = 0.0
        for lx, ly, lz, lpow in self.lights:
            vx, vy, vz = lx - hx, ly - hy, lz - hz
            d2 = vx * vx + vy * vy + vz * vz
            if d2 < 220.0:
                d = math.sqrt(d2)
                ndl = (vx * nx + vy * ny + vz * nz) / d
                if ndl > 0.0:
                    boost += (lpow * ndl) / (d2 + 3.2)
        return boost

    def _window_night_view(self, dx, dy, dz):
        """Utsikt ut av vinduet mot nattbyen (stjerner og opplyste nabobygg i moerket)."""
        # Enkel natt-silhuett av nabobygg
        az = math.atan2(dx, max(0.05, dz))
        b_col = math.floor(az * 7.5 + self.building.bid * 0.37)
        b_h = 0.04 + 0.16 * (hash_float(int(b_col), self.floor_num, self.building.bid) ** 1.3)
        if dy < b_h:
            # Opplyste smaavinduer paa nabobygget i det fjerne
            u = (az * 7.5) - math.floor(az * 7.5)
            v = (dy + 0.25) * 14.0
            if 0.15 < u < 0.85 and abs((u * 4.0) - round(u * 4.0)) < 0.24 and abs(v - round(v)) < 0.26:
                if hash_float(int(b_col * 11 + u * 4), int(v), self.building.bid) < 0.45:
                    return 0.78
            return 0.06
        # Stjernehimmel
        base = 0.14 - 0.10 * clamp01(dy)
        if dy > 0.12 and hash_float(int(math.floor(az * 38.0)), int(math.floor(dy * 38.0)), 99) > 0.985:
            base += 0.55
        return clamp01(base)

    def trace_ray_with_depth(self, ox, oy, oz, dx, dy, dz):
        lum, depth, _mat = self.trace_ray_full(ox, oy, oz, dx, dy, dz)
        return lum, depth

    def trace_ray_full(self, ox, oy, oz, dx, dy, dz):
        """Raytracer 3D-rommet og returnerer (lum, depth, mat_id)."""
        hx, hz, h = self.ROOM_HX, self.ROOM_HZ, self.ROOM_H
        idx = 1.0 / dx if abs(dx) > 1e-12 else 1e30
        idy = 1.0 / dy if abs(dy) > 1e-12 else 1e30
        idz = 1.0 / dz if abs(dz) > 1e-12 else 1e30

        best_t = 60.0
        hit = None

        # 1. Rommets 5 innvendige flater (gulv, tak, nordvegg, vestvegg, ostvegg)
        # Gulv (y = 0)
        if dy < -1e-6:
            t = -oy / dy
            if 1e-4 < t < best_t:
                px = ox + t * dx
                pz = oz + t * dz
                if -hx <= px <= hx and -hz <= pz <= hz:
                    best_t = t
                    hit = ("floor", t, 0.0, 1.0, 0.0)
        # Tak (y = h)
        if dy > 1e-6:
            t = (h - oy) / dy
            if 1e-4 < t < best_t:
                px = ox + t * dx
                pz = oz + t * dz
                if -hx <= px <= hx and -hz <= pz <= hz:
                    best_t = t
                    hit = ("ceiling", t, 0.0, -1.0, 0.0)
        # Bakvegg / nordvegg (z = hz)
        if dz > 1e-6:
            t = (hz - oz) / dz
            if 1e-4 < t < best_t:
                px = ox + t * dx
                py = oy + t * dy
                if -hx <= px <= hx and 0.0 <= py <= h:
                    best_t = t
                    hit = ("wall_back", t, 0.0, 0.0, -1.0)
        # Venstre vegg (x = -hx)
        if dx < -1e-6:
            t = (-hx - ox) / dx
            if 1e-4 < t < best_t:
                py = oy + t * dy
                pz = oz + t * dz
                if 0.0 <= py <= h and -hz <= pz <= hz:
                    best_t = t
                    hit = ("wall_left", t, 1.0, 0.0, 0.0)
        # Hoyre vegg (x = hx)
        if dx > 1e-6:
            t = (hx - ox) / dx
            if 1e-4 < t < best_t:
                py = oy + t * dy
                pz = oz + t * dz
                if 0.0 <= py <= h and -hz <= pz <= hz:
                    best_t = t
                    hit = ("wall_right", t, -1.0, 0.0, 0.0)

        # 2. Hengende taklampe + ledning
        rl_cord = ray_cyl_y(ox, oy, oz, dx, dy, dz, 0.0, 0.2, 0.04, 3.30, h, best_t, False)
        if rl_cord is not None:
            best_t = rl_cord[0]
            hit = ("metal", best_t, rl_cord[1], rl_cord[2], rl_cord[3])
        rl_bulb = ray_sphere(ox, oy, oz, dx, dy, dz, 0.0, 3.22, 0.2, 0.24, best_t)
        if rl_bulb is not None:
            best_t = rl_bulb[0]
            hit = ("lamp_glow", best_t, rl_bulb[1], rl_bulb[2], rl_bulb[3])

        # 3. Takbjelker (3 stk. langs X)
        for bz in (-2.4, 0.6, 3.4):
            rb = ray_box(ox, oy, oz, idx, idy, idz, -hx, h - 0.22, bz - 0.14, hx, h, bz + 0.14, best_t)
            if rb is not None:
                best_t = rb[0]
                hit = ("wood_dark", best_t, rb[1], rb[2], rb[3])

        # 4. 3D-trapp opp (hoyre) + rekkverksstolper
        for st in self.stairs_up_steps:
            rs = ray_box(ox, oy, oz, idx, idy, idz, st[0], st[1], st[2], st[3], st[4], st[5], best_t)
            if rs is not None:
                best_t = rs[0]
                hit = ("stairs_up", best_t, rs[1], rs[2], rs[3])
        if self.has_up:
            # Trappe-stolper langs venstre kant av trappen
            for pz_p, py_top in ((-0.25, 1.35), (1.9, 2.05), (4.05, 2.68)):
                rp = ray_cyl_y(ox, oy, oz, dx, dy, dz, 4.72, pz_p, 0.07, 0.0, py_top, best_t, True)
                if rp is not None:
                    best_t = rp[0]
                    hit = ("wood_dark", best_t, rp[1], rp[2], rp[3])
            # Opplyst skilt/lykt over trappen opp
            ru_gl = ray_box(ox, oy, oz, idx, idy, idz, 5.4, 2.85, 5.15, 6.4, 3.25, 5.38, best_t)
            if ru_gl is not None:
                best_t = ru_gl[0]
                hit = ("sign_glow", best_t, ru_gl[1], ru_gl[2], ru_gl[3])

        # 5. 3D-trapp ned (venstre bak)
        for st in self.stairs_down_steps:
            rs = ray_box(ox, oy, oz, idx, idy, idz, st[0], st[1], st[2], st[3], st[4], st[5], best_t)
            if rs is not None:
                best_t = rs[0]
                hit = ("stairs_down", best_t, rs[1], rs[2], rs[3])
        if self.has_down:
            rd_gl = ray_box(ox, oy, oz, idx, idy, idz, -6.3, 2.45, 5.15, -5.3, 2.85, 5.38, best_t)
            if rd_gl is not None:
                best_t = rd_gl[0]
                hit = ("sign_glow", best_t, rd_gl[1], rd_gl[2], rd_gl[3])

        # 6. Moebler
        for x0, y0, z0, x1, y1, z1, fkind in self.furniture:
            rf = ray_box(ox, oy, oz, idx, idy, idz, x0, y0, z0, x1, y1, z1, best_t)
            if rf is not None:
                best_t = rf[0]
                hit = (fkind, best_t, rf[1], rf[2], rf[3])

        if hit is None:
            return 0.04, 60.0, MAT_SKY

        kind, t_hit, nx, ny, nz = hit
        px = ox + t_hit * dx
        py = oy + t_hit * dy
        pz = oz + t_hit * dz

        if kind == "lamp_glow":
            return 1.0, t_hit, MAT_LIGHT
        if kind == "sign_glow":
            return 0.90, t_hit, MAT_LIGHT

        # Materialer og detaljer
        spec_k = 0.06
        mat_id = MAT_BUILDING
        if kind == "floor":
            # Tregulv med planker + midtteppe
            plank = -0.06 if abs((px * 2.2) - round(px * 2.2)) < 0.06 else 0.0
            if abs(px) < 3.4 and -2.2 < pz < 2.6:
                border = 0.08 if (abs(px) > 3.05 or pz < -1.85 or pz > 2.25) else 0.0
                alb = clamp01(self.rug_alb + border)
                spec_k = 0.02
                mat_id = MAT_NATURE
            else:
                alb = clamp01(self.floor_alb + plank)
                spec_k = 0.14
                mat_id = MAT_STREET
        elif kind == "ceiling":
            alb = 0.42
            spec_k = 0.02
            mat_id = MAT_STREET
        elif kind == "wall_back":
            # To store nattvinduer paa bakveggen (ser ut over nattbyen!)
            in_win = (abs(px - 0.0) < 1.25 or abs(px - 3.05) < 0.95) and 1.10 <= py <= 3.15
            if in_win:
                wc = 0.0 if abs(px) < 1.5 else 3.05
                hw = 1.25 if wc == 0.0 else 0.95
                fu = (px - (wc - hw)) / (2.0 * hw)
                fv = (py - 1.10) / 2.05
                on_frame = (
                    fu < 0.07 or fu > 0.93 or fv < 0.06 or fv > 0.94
                    or abs(fu - 0.5) < 0.035 or abs(fv - 0.62) < 0.035
                )
                if on_frame:
                    alb = 0.74
                    mat_id = MAT_BUILDING
                else:
                    wlum = self._window_night_view(dx, dy, dz)
                    return wlum, t_hit, (MAT_LIGHT if wlum > 0.45 else MAT_SKY)
            else:
                # Brystpanel nederst, tapet/mur oeverst
                if py < 1.05:
                    panel = -0.06 if abs((px * 1.6) - round(px * 1.6)) < 0.07 else 0.0
                    alb = clamp01(0.32 + panel)
                else:
                    stripe = 0.025 * math.sin(px * 5.0)
                    alb = clamp01(self.wall_alb + stripe)
                mat_id = MAT_BUILDING
        elif kind == "wall_left":
            # Utgangsdor paa venstre vegg i 1. etasje
            if self.floor_num == 1 and abs(pz + 1.6) < 0.95 and py < 2.55:
                if abs(pz + 1.6) > 0.80 or py > 2.38:
                    alb = 0.78  # Lys dorkarm
                elif py > 2.02:
                    return 0.84, t_hit, MAT_LIGHT  # Opplyst overvindu over utgangsdoren!
                else:
                    alb = 0.22
            else:
                alb = 0.34 if py < 1.05 else self.wall_alb
            mat_id = MAT_BUILDING
        elif kind == "wall_right":
            alb = 0.34 if py < 1.05 else self.wall_alb
            mat_id = MAT_BUILDING
        elif kind in ("stairs_up", "stairs_down"):
            edge = 0.14 if ny > 0.5 else -0.04
            alb = clamp01(0.46 + edge)
            spec_k = 0.10
            mat_id = MAT_BUILDING
        elif kind == "wood_dark":
            alb = 0.22
            mat_id = MAT_BUILDING
        elif kind == "metal":
            alb = 0.28
            spec_k = 0.30
            mat_id = MAT_STREET
        elif kind == "table":
            alb = 0.42 if ny > 0.5 else 0.26
            spec_k = 0.14
            mat_id = MAT_NATURE
        elif kind == "bookshelf":
            if nz < -0.5:
                shelf = abs((py * 2.2) - round(py * 2.2)) < 0.10
                book = 0.12 * math.sin(px * 18.0 + math.floor(py * 2.2) * 7.0)
                alb = 0.26 if shelf else clamp01(0.46 + book)
            else:
                alb = 0.28
            mat_id = MAT_NATURE
        elif kind == "crate":
            plank = -0.06 if abs((py * 5.0) - round(py * 5.0)) < 0.10 else 0.0
            alb = clamp01(0.50 + plank)
            mat_id = MAT_NATURE
        else:
            alb = 0.36
            mat_id = MAT_NATURE

        # Innendors varm belysning fra lampene
        boost = self.lamp_light_boost(px, py, pz, nx, ny, nz)
        lum = alb * (0.14 + boost)

        if spec_k > 0.0:
            # Svak glans fra hovedlampen i taket
            vx, vy, vz = -px, 3.22 - py, 0.2 - pz
            vl = 1.0 / max(1e-4, math.sqrt(vx * vx + vy * vy + vz * vz))
            hx_v = vx * vl - dx
            hy_v = vy * vl - dy
            hz_v = vz * vl - dz
            hl = 1.0 / max(1e-4, math.sqrt(hx_v * hx_v + hy_v * hy_v + hz_v * hz_v))
            sp = max(0.0, (nx * hx_v + ny * hy_v + nz * hz_v) * hl)
            lum += spec_k * 0.45 * (sp ** 14)

        return clamp01(lum), t_hit, mat_id
