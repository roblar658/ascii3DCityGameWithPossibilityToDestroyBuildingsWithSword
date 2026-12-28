"""Ultra-rask 2D DDA 3D-raytracer for 1 024 bygninger i mork natt-ASCII."""

import math
from .city_gen import CELL_SIZE, CITY_SIZE, FLOOR_H, GRID_N, ROAD_HALF, SIDEWALK_Y
from .math3d import clamp01, hash2, norm3, ray_box, ray_cyl_y, smoothstep
from .micro_color import (
    MAT_BUILDING,
    MAT_EMBER,
    MAT_LIGHT,
    MAT_NATURE,
    MAT_SKY,
    MAT_STREET,
)

# Lavt maanelys oppe fra sor-ost for tydelige nattkonturer og skygger
MOON_DIR = norm3(0.52, 0.44, -0.73)


def build_street_camera(city, gx, gz, axis="ew", flip=False):
    """Bygger en 100% fri 3D-gatekamera-matrise i E-W-gaten eller N-S-avenyen ved (gx, gz)."""
    gx = max(0, min(GRID_N - 1, gx))
    gz = max(0, min(GRID_N - 1, gz))
    b = city.get_building(gx, gz)

    if axis == "ew":
        # Langs ost-vest-gaten rett foran sorfasaden/inngangsporten til bygning (gx, gz)
        st_z = gz * CELL_SIZE
        if not flip:
            ox = b.cx - 23.5
            oy = 10.6
            oz = st_z - 5.6
            tx = b.cx + 3.5
            ty = 5.4
            tz = st_z + 5.8
        else:
            ox = b.cx + 23.5
            oy = 10.6
            oz = st_z - 5.6
            tx = b.cx - 3.5
            ty = 5.4
            tz = st_z + 5.8
        zone_name = f"{b.address} | {b.district} (Gate)"
    else:
        # Langs nord-sor-avenyen ved x = gx * CELL_SIZE
        av_x = gx * CELL_SIZE
        if not flip:
            ox = av_x - 4.8
            oy = 10.6
            oz = b.cz - 24.5
            tx = av_x + 3.2
            ty = 5.4
            tz = b.cz + 4.0
        else:
            ox = av_x + 4.8
            oy = 10.6
            oz = b.cz + 24.5
            tx = av_x - 3.2
            ty = 5.4
            tz = b.cz - 4.0
        zone_name = f"Aveny ved {b.address} | {b.district}"

    fx, fy, fz = tx - ox, ty - oy, tz - oz
    fl = 1.0 / math.sqrt(fx * fx + fy * fy + fz * fz)
    fx, fy, fz = fx * fl, fy * fl, fz * fl

    # Right = world_up x fwd = (fz, 0, -fx)
    rx, rz = fz, -fx
    rl = 1.0 / math.sqrt(rx * rx + rz * rz)
    rx, ry, rz = rx * rl, 0.0, rz * rl

    # Up = fwd x right
    ux = fy * rz - fz * ry
    uy = fz * rx - fx * rz
    uz = fx * ry - fy * rx
    tan_y = math.tan(math.radians(21.5))

    return {
        "mode": "exterior",
        "key": ("ext", gx, gz, axis, 1 if flip else 0),
        "gx": gx,
        "gz": gz,
        "axis": axis,
        "flip": flip,
        "name": zone_name,
        "origin": (ox, oy, oz),
        "fwd": (fx, fy, fz),
        "right": (rx, ry, rz),
        "up": (ux, uy, uz),
        "tan_y": tan_y,
    }


def pick_exterior_camera_zone(cur_gx, cur_gz, cur_axis, px, pz, proj_col=None, proj_row=None, cols=None, rows=None):
    """Bestemmer neste kameraomrade automatisk naar spilleren gaar ut mot kanten eller skifter gate."""
    # Finn naermeste E-W gate (z = m * 32) og N-S aveny (x = k * 32)
    near_ew_gz = int(round(pz / CELL_SIZE))
    near_ns_gx = int(round(px / CELL_SIZE))
    dist_ew = abs(pz - near_ew_gz * CELL_SIZE)
    dist_ns = abs(px - near_ns_gx * CELL_SIZE)

    # Konverter til gyldige bygningsindekser
    ew_gz = max(0, min(GRID_N - 1, near_ew_gz))
    ew_gx = max(0, min(GRID_N - 1, int(math.floor(px / CELL_SIZE))))
    ns_gx = max(0, min(GRID_N - 1, near_ns_gx))
    ns_gz = max(0, min(GRID_N - 1, int(math.floor(pz / CELL_SIZE))))

    near_edge = False
    if proj_col is not None and proj_row is not None and cols and rows:
        if proj_col < cols * 0.06 or proj_col > cols * 0.94 or proj_row < rows * 0.14 or proj_row > rows * 0.93:
            near_edge = True

    if cur_axis == "ew":
        # Sjekk om spilleren har snudd dypt inn paa en nord-sor-aveny (mellom to E-W-gater)
        if dist_ew > 9.4 and dist_ns < 6.8:
            return ns_gx, ns_gz, "ns"
        # Sjekk om spilleren har krysset inn til neste kvartal langs ost-vest-gaten (med hysterese)
        cur_cx = (cur_gx + 0.5) * CELL_SIZE
        if abs(px - cur_cx) > 18.2 or (near_edge and ew_gx != cur_gx):
            return ew_gx, ew_gz, "ew"
        if near_edge and dist_ew > 7.8 and dist_ns < 7.2:
            return ns_gx, ns_gz, "ns"
        if ew_gz != cur_gz and dist_ew < 6.5:
            return ew_gx, ew_gz, "ew"
        return cur_gx, cur_gz, "ew"

    # cur_axis == "ns"
    if dist_ns > 8.2 and dist_ew < 7.8:
        return ew_gx, ew_gz, "ew"
    cur_cz = (cur_gz + 0.5) * CELL_SIZE
    if abs(pz - cur_cz) > 18.2 or (near_edge and ns_gz != cur_gz):
        return ns_gx, ns_gz, "ns"
    if near_edge and dist_ns > 6.8 and dist_ew < 8.4:
        return ew_gx, ew_gz, "ew"
    if ns_gx != cur_gx and dist_ns < 6.2:
        return ns_gx, ns_gz, "ns"
    return cur_gx, cur_gz, "ns"


class ExteriorCityRaytracer:
    """2D DDA-akselerert nattlig 3D-raytracer over alle 1 024 bygninger."""

    MAX_DIST = 148.0
    MAX_CITY_H = 26.5

    def __init__(self, city):
        self.city = city

    def sky_luminance(self, dx, dy, dz):
        elev = max(0.0, dy)
        base = 0.18 - 0.14 * math.pow(elev, 0.56)

        mdot = max(0.0, dx * MOON_DIR[0] + dy * MOON_DIR[1] + dz * MOON_DIR[2])
        glow = 0.20 * (mdot ** 7)
        if mdot > 0.9986:
            glow += 0.76

        if dy > 0.03:
            t_c = 1.0 / (dy + 0.08)
            cu = dx * t_c * 1.05
            cv = dz * t_c * 1.05
            w = (
                math.sin(cu * 1.1 + math.sin(cv * 0.7)) * 0.5
                + math.sin(cv * 1.85 - cu * 0.45) * 0.35
                + math.cos((cu + cv) * 0.6) * 0.25
            )
            cloud = smoothstep(0.18, 0.85, w) * smoothstep(0.03, 0.20, dy)
            base += 0.055 * cloud

        if dy > 0.13:
            az = math.atan2(dz, dx)
            el = math.asin(clamp01(dy))
            gx = math.floor(az * 42.0)
            gy = math.floor(el * 42.0)
            if hash2(gx, gy) > 0.991:
                fx = (az * 42.0) - gx - 0.5
                fy = (el * 42.0) - gy - 0.5
                if fx * fx + fy * fy < 0.055:
                    base += 0.60 * smoothstep(0.13, 0.30, dy)

        return clamp01(base + glow)

    def _shade_facade(self, b, hx, hy, hz, nx, ny, nz, dx, dy, dz):
        """Prosedyrell 3D-fasade: sokkel, gesimser, inntrukne vinduer med lys/gardiner og buet inngangsport."""
        # Takflate rett paa toppen av muren
        if ny > 0.5:
            return b.roof_alb, 0.08, 0.0, False

        is_front = nz < -0.5
        if abs(nz) > 0.5:
            u = hx - b.cx
            half_span = b.hx
            face_id = 1 if is_front else 2
        else:
            u = hz - b.cz
            half_span = b.hz
            face_id = 3 if nx < -0.5 else 4

        # 1. Inngangsport midt paa sorfasaden (synlig og gjenkjennelig paa ALLE 1 024 bygninger!)
        if is_front and abs(u) <= b.door_hw + 0.36 and hy <= b.door_h + 0.55:
            au = abs(u)
            v_rel = hy - SIDEWALK_Y
            rad = b.door_hw
            v_sp = b.door_h - rad
            in_open = au <= rad and 0.15 <= v_rel <= b.door_h
            if in_open and v_rel > v_sp:
                if u * u + (v_rel - v_sp) ** 2 > rad * rad:
                    in_open = False
            if in_open:
                # Overlys-bue over inngangsdoren lyser varmt saa man lett finner alle innganger
                if v_rel >= v_sp - 0.05:
                    if v_rel <= v_sp + 0.10:
                        return 0.58, 0.06, 0.12, False
                    ang = math.atan2(v_rel - v_sp, u)
                    if abs(math.sin(ang * 4.0)) < 0.10:
                        return 0.24, 0.05, 0.0, False
                    return 0.0, 0.0, 0.94, True
                # Dobbel paneldor med messinghandtak
                if au < 0.06:
                    return 0.20, 0.05, 0.0, False
                if 0.12 < au < 0.24 and 1.15 < v_rel < 1.50:
                    return 0.90, 0.40, 0.14, False
                pan = 0.08 if (0.28 < au < 1.05 and (0.45 < v_rel < 1.15 or 1.35 < v_rel < 1.95)) else 0.0
                return 0.18 + pan, 0.14, 0.05, False
            # Lysende steinramme rundt inngangen
            if v_rel <= b.door_h + 0.32:
                return clamp01(b.stone_alb + 0.12), 0.06, 0.08, False

        # 2. Granittsokkel nederst
        if hy < SIDEWALK_Y + 0.85:
            seam = -0.08 if abs(((hy - SIDEWALK_Y) * 2.5) - round((hy - SIDEWALK_Y) * 2.5)) < 0.10 else 0.0
            return clamp01(0.36 + seam), 0.04, 0.0, False

        # 3. Horisontale gesimsbånd mellom etasjer og under taket
        y_above = hy - (SIDEWALK_Y + 0.85)
        fl_idx = int(y_above / FLOOR_H)
        fl_y = y_above - fl_idx * FLOOR_H
        if hy > b.wall_h - 0.38 or (fl_idx == 1 and fl_y < 0.24):
            dentil = 0.08 if abs((u * 2.2) - round(u * 2.2)) < 0.26 else -0.06
            return clamp01(b.stone_alb + 0.10 + dentil), 0.06, 0.0, False

        # 4. Vindusrekker for alle etasjer (fl_idx = 0 .. b.floors - 1)
        if 0 <= fl_idx < b.floors:
            bay_step = 2.75
            max_bays = max(1, int((half_span - 1.35) / bay_step))
            bi = int(round(u / bay_step))
            if -max_bays <= bi <= max_bays:
                if not (is_front and fl_idx == 0 and bi == 0):
                    du_w = u - bi * bay_step
                    hw = 0.68
                    wy0 = 0.68
                    wy1 = 2.72
                    if abs(du_w) <= hw + 0.14 and wy0 - 0.14 <= fl_y <= wy1 + 0.16:
                        if abs(du_w) <= hw and wy0 <= fl_y <= wy1:
                            # Inne i vindusaapningen: karm, sprosser, opplyst rom/gardiner
                            fu = (du_w + hw) / (2.0 * hw)
                            fv = (fl_y - wy0) / (wy1 - wy0)
                            w_seed = (b.bid * 31 + face_id * 7 + fl_idx * 13 + (bi + 8)) * 1.13
                            lit = hash2(w_seed, 1.7) < b.lit_prob

                            # Vinduskarm og kors-sprosser
                            on_frame = (
                                fu < 0.09 or fu > 0.91 or fv < 0.07 or fv > 0.93
                                or abs(fu - 0.5) < 0.045
                                or abs(fv - 0.64) < 0.042
                                or abs(fv - 0.32) < 0.025
                            )
                            if on_frame:
                                return (0.22 if lit else 0.56), 0.08, (0.06 if lit else 0.0), False

                            if lit:
                                lamp_d = math.hypot((fu - 0.5) * 1.1, (fv - 0.68) * 1.3)
                                lum_w = 0.96 - 0.28 * clamp01(lamp_d)
                                style_r = hash2(w_seed, 3.1)
                                if style_r < 0.42:
                                    # Persienner
                                    b_lvl = 0.45 + 0.32 * hash2(w_seed, 4.7)
                                    if fv > b_lvl:
                                        lum_w *= 0.38 + 0.32 * (0.5 + 0.5 * math.sin(fv * 55.0))
                                elif style_r < 0.78:
                                    # Gardiner langs kantene
                                    edge = min(fu, 1.0 - fu)
                                    if edge < 0.19:
                                        lum_w *= 0.30 + 0.22 * (0.5 + 0.5 * math.sin(edge * 50.0))
                                return 0.0, 0.0, clamp01(lum_w), True
                            else:
                                # Morkt glass med svak nattehimmel-refleksjon
                                refl = 0.09 + 0.07 * fv
                                return 0.0, 0.0, refl, True
                        # Vindusbrett / lys steinramme
                        return clamp01(b.stone_alb + 0.11), 0.05, 0.0, False

        # 5. Murverk og hjoernekvadere
        dist_corner = half_span - abs(u)
        if dist_corner < 0.65:
            q_row = math.floor(hy * 1.8)
            q_edge = -0.08 if (hy * 1.8 - q_row) < 0.12 else 0.05
            return clamp01(b.stone_alb + q_edge), 0.04, 0.0, False

        row = math.floor(hy * 2.0)
        ry = hy * 2.0 - row
        col = math.floor(u * 0.9 + (0.5 if int(row) % 2 else 0.0))
        rx = (u * 0.9 + (0.5 if int(row) % 2 else 0.0)) - col
        mortar = -0.06 if (ry < 0.09 or rx < 0.06) else 0.0
        bvar = 0.03 * math.sin(row * 17.1 + col * 47.3)
        return clamp01(b.stone_alb + mortar + bvar), 0.03, 0.0, False

    def _intersect_building_cell(self, b, ox, oy, oz, dx, dy, dz, idx, idy, idz, best_t):
        """Tester en enkelt celle (intakt bygning ELLER 3D-ruinhaug hvis rasert)."""
        hit = None

        if b.demolished:
            # Rasert bygning: 3D-ruinhaug, knekte murvegger, ulmende glor og sprukket fortau
            for x0, y0, z0, x1, y1, z1, rkind in b.rubble_boxes:
                rr = ray_box(ox, oy, oz, idx, idy, idz, x0, y0, z0, x1, y1, z1, best_t)
                if rr is not None:
                    best_t = rr[0]
                    hit = (rkind, best_t, rr[1], rr[2], rr[3], b)
            # Knekte lyktestolpe-stumper
            for lx, lz in b.lamps:
                lp = ray_cyl_y(ox, oy, oz, dx, dy, dz, lx, lz, 0.11, SIDEWALK_Y, 1.35, best_t, True)
                if lp is not None:
                    best_t = lp[0]
                    hit = ("lamp_pole", best_t, lp[1], lp[2], lp[3], b)
            # Sprukket / svedd fortau
            sw = ray_box(ox, oy, oz, idx, idy, idz, b.sw_x0, 0.0, b.sw_z0, b.sw_x1, SIDEWALK_Y, b.sw_z1, best_t)
            if sw is not None:
                best_t = sw[0]
                hit = ("sidewalk_ruin", best_t, sw[1], sw[2], sw[3], b)
            return hit

        # 1. Hovedbygning
        res = ray_box(ox, oy, oz, idx, idy, idz, b.cx - b.hx, 0.0, b.cz - b.hz, b.cx + b.hx, b.wall_h, b.cz + b.hz, best_t)
        if res is not None:
            best_t = res[0]
            hit = ("wall", best_t, res[1], res[2], res[3], b)

        # 2. Gesims og takprofil (4 arkitekturstiler)
        c_res = ray_box(
            ox, oy, oz, idx, idy, idz,
            b.cx - b.hx - 0.35, b.wall_h - 0.25, b.cz - b.hz - 0.35,
            b.cx + b.hx + 0.35, b.wall_h + 0.18, b.cz + b.hz + 0.35,
            best_t,
        )
        if c_res is not None:
            best_t = c_res[0]
            hit = ("cornice", best_t, c_res[1], c_res[2], c_res[3], b)

        if b.roof_style == 0:
            # Trinnvis mansardtak + ev. liten klokkegavl
            r1 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - b.hx + 0.45, b.wall_h + 0.18, b.cz - b.hz + 0.45,
                b.cx + b.hx - 0.45, b.wall_h + 1.55, b.cz + b.hz - 0.45,
                best_t,
            )
            if r1 is not None:
                best_t = r1[0]
                hit = ("roof", best_t, r1[1], r1[2], r1[3], b)
            r2 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - b.hx + 1.35, b.wall_h + 1.55, b.cz - b.hz + 1.35,
                b.cx + b.hx - 1.35, b.total_h, b.cz + b.hz - 1.35,
                best_t,
            )
            if r2 is not None:
                best_t = r2[0]
                hit = ("roof", best_t, r2[1], r2[2], r2[3], b)
            if b.has_clock:
                gc = ray_box(
                    ox, oy, oz, idx, idy, idz,
                    b.cx - 1.9, b.wall_h + 0.18, b.cz - b.hz - 0.15,
                    b.cx + 1.9, b.wall_h + 2.55, b.cz - b.hz + 1.5,
                    best_t,
                )
                if gc is not None:
                    best_t = gc[0]
                    hit = ("clock", best_t, gc[1], gc[2], gc[3], b)
        elif b.roof_style == 1:
            # Parapet / takhus
            r1 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - b.hx + 1.4, b.wall_h + 0.18, b.cz - b.hz + 1.4,
                b.cx + b.hx - 1.4, b.total_h, b.cz + b.hz - 1.4,
                best_t,
            )
            if r1 is not None:
                best_t = r1[0]
                hit = ("roof", best_t, r1[1], r1[2], r1[3], b)
        elif b.roof_style == 2:
            # Avtrappet penthousetak med opplyste vinduer
            r1 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - b.hx * 0.68, b.wall_h + 0.18, b.cz - b.hz * 0.68,
                b.cx + b.hx * 0.68, b.total_h, b.cz + b.hz * 0.68,
                best_t,
            )
            if r1 is not None:
                best_t = r1[0]
                hit = ("roof", best_t, r1[1], r1[2], r1[3], b)
        else:
            # Hjørne- / midttarn
            r1 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - b.hx * 0.45, b.wall_h + 0.18, b.cz - b.hz * 0.45,
                b.cx + b.hx * 0.45, b.wall_h + 2.2, b.cz + b.hz * 0.45,
                best_t,
            )
            if r1 is not None:
                best_t = r1[0]
                hit = ("roof", best_t, r1[1], r1[2], r1[3], b)
            r2 = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx - 1.4, b.wall_h + 2.2, b.cz - 1.4,
                b.cx + 1.4, b.total_h, b.cz + 1.4,
                best_t,
            )
            if r2 is not None:
                best_t = r2[0]
                hit = ("roof", best_t, r2[1], r2[2], r2[3], b)

        # 3. Skorstein (for variasjon i silhuett)
        if b.has_chimneys:
            ch = ray_box(
                ox, oy, oz, idx, idy, idz,
                b.cx + b.hx * 0.48 - 0.55, b.wall_h + 0.18, b.cz - 0.45,
                b.cx + b.hx * 0.48 + 0.55, b.total_h + 1.25, b.cz + 0.45,
                best_t,
            )
            if ch is not None:
                best_t = ch[0]
                hit = ("chimney", best_t, ch[1], ch[2], ch[3], b)

        # 4. Porttrinn
        for st in b.steps:
            sr = ray_box(ox, oy, oz, idx, idy, idz, st[0], st[1], st[2], st[3], st[4], st[5], best_t)
            if sr is not None:
                best_t = sr[0]
                hit = ("step", best_t, sr[1], sr[2], sr[3], b)

        # 5. Gateobjekter (benker, plantekasser, trekasser)
        for pr in b.props:
            pr_r = ray_box(ox, oy, oz, idx, idy, idz, pr[0], pr[1], pr[2], pr[3], pr[4], pr[5], best_t)
            if pr_r is not None:
                best_t = pr_r[0]
                hit = (pr[6], best_t, pr_r[1], pr_r[2], pr_r[3], b)

        # 6. Gatelykter paa fortaushjornene
        for lx, lz in b.lamps:
            lp = ray_cyl_y(ox, oy, oz, dx, dy, dz, lx, lz, 0.11, SIDEWALK_Y, 4.15, best_t, True)
            if lp is not None:
                best_t = lp[0]
                hit = ("lamp_pole", best_t, lp[1], lp[2], lp[3], b)
            lg = ray_box(ox, oy, oz, idx, idy, idz, lx - 0.24, 4.15, lz - 0.24, lx + 0.24, 4.78, lz + 0.24, best_t)
            if lg is not None:
                best_t = lg[0]
                hit = ("lamp_glow", best_t, lg[1], lg[2], lg[3], b)
            lc = ray_box(ox, oy, oz, idx, idy, idz, lx - 0.30, 4.78, lz - 0.30, lx + 0.30, 4.98, lz + 0.30, best_t)
            if lc is not None:
                best_t = lc[0]
                hit = ("lamp_pole", best_t, lc[1], lc[2], lc[3], b)

        # 7. Fortau
        sw = ray_box(ox, oy, oz, idx, idy, idz, b.sw_x0, 0.0, b.sw_z0, b.sw_x1, SIDEWALK_Y, b.sw_z1, best_t)
        if sw is not None:
            best_t = sw[0]
            hit = ("sidewalk", best_t, sw[1], sw[2], sw[3], b)

        return hit

    def _quick_moon_shadow(self, hx, hy, hz):
        """Rask 2-stegs maanelys-skyggetest mot naermeste bygningskropper."""
        ox = hx + MOON_DIR[0] * 0.25
        oy = hy + MOON_DIR[1] * 0.25
        oz = hz + MOON_DIR[2] * 0.25
        idx = 1.0 / MOON_DIR[0]
        idy = 1.0 / MOON_DIR[1]
        idz = 1.0 / MOON_DIR[2]
        gx0, gz0 = self.city.cell_of(ox, oz)
        # Sjekk egen celle og nabo i maaneretningen (+x, -z)
        for dx_c, dz_c in ((0, 0), (1, 0), (0, -1), (1, -1)):
            b = self.city.get_building(gx0 + dx_c, gz0 + dz_c)
            if b is None or b.demolished:
                continue
            if ray_box(ox, oy, oz, idx, idy, idz, b.cx - b.hx, 0.0, b.cz - b.hz, b.cx + b.hx, b.wall_h, b.cz + b.hz, 65.0) is not None:
                return 0.28
        return 1.0

    def trace_ray_with_depth(self, ox, oy, oz, dx, dy, dz):
        lum, depth, _mat = self.trace_ray_full(ox, oy, oz, dx, dy, dz)
        return lum, depth

    def trace_ray_full(self, ox, oy, oz, dx, dy, dz):
        """2D DDA-raytracing over alle 1 024 bygninger i O(besokte celler), returnerer (lum, depth, mat_id)."""
        max_t = self.MAX_DIST
        best_t = max_t
        best_hit = None

        # Begrens med gateplanet (y = 0)
        if dy < -1e-6 and oy > 0.0:
            tg = -oy / dy
            if 0.0 < tg < best_t:
                best_t = tg
                best_hit = ("ground", tg, 0.0, 1.0, 0.0, None)

        # Rask utgang hvis straalen er over alle tak og stiger
        if not (oy > self.MAX_CITY_H and dy >= 0.0):
            idx = 1.0 / dx if abs(dx) > 1e-12 else 1e30
            idy = 1.0 / dy if abs(dy) > 1e-12 else 1e30
            idz = 1.0 / dz if abs(dz) > 1e-12 else 1e30

            # Start 2D DDA i cellen til kameraet (eller ved inngangen til byboksen)
            t_cur = 0.0
            sx_pos = ox
            sz_pos = oz
            if not (0.0 <= ox < CITY_SIZE and 0.0 <= oz < CITY_SIZE):
                # Klipp mot [0, CITY_SIZE]
                t1x = (0.0 - ox) * idx
                t2x = (CITY_SIZE - ox) * idx
                tmin = min(t1x, t2x)
                tmax = max(t1x, t2x)
                t1z = (0.0 - oz) * idz
                t2z = (CITY_SIZE - oz) * idz
                tmin = max(tmin, min(t1z, t2z))
                tmax = min(tmax, max(t1z, t2z))
                if tmax >= max(0.0, tmin) and tmin < best_t:
                    t_cur = max(0.0, tmin) + 1e-4
                    sx_pos = ox + t_cur * dx
                    sz_pos = oz + t_cur * dz
                else:
                    t_cur = best_t + 1.0

            if t_cur < best_t:
                gx = int(math.floor(sx_pos / CELL_SIZE))
                gz = int(math.floor(sz_pos / CELL_SIZE))
                step_x = 1 if dx > 0.0 else (-1 if dx < 0.0 else 0)
                step_z = 1 if dz > 0.0 else (-1 if dz < 0.0 else 0)

                if step_x > 0:
                    t_max_x = t_cur + (((gx + 1) * CELL_SIZE) - sx_pos) * idx
                    t_delta_x = CELL_SIZE * idx
                elif step_x < 0:
                    t_max_x = t_cur + ((gx * CELL_SIZE) - sx_pos) * idx
                    t_delta_x = -CELL_SIZE * idx
                else:
                    t_max_x = 1e30
                    t_delta_x = 1e30

                if step_z > 0:
                    t_max_z = t_cur + (((gz + 1) * CELL_SIZE) - sz_pos) * idz
                    t_delta_z = CELL_SIZE * idz
                elif step_z < 0:
                    t_max_z = t_cur + ((gz * CELL_SIZE) - sz_pos) * idz
                    t_delta_z = -CELL_SIZE * idz
                else:
                    t_max_z = 1e30
                    t_delta_z = 1e30

                # Gaa gjennom maks 8 celler (~250 m / > MAX_DIST)
                for _ in range(9):
                    if gx < 0 or gx >= GRID_N or gz < 0 or gz >= GRID_N:
                        break
                    if t_cur >= best_t:
                        break
                    if oy + t_cur * dy > self.MAX_CITY_H and dy >= 0.0:
                        break

                    t_next = t_max_x if t_max_x < t_max_z else t_max_z
                    b = self.city.buildings[gz][gx]
                    cell_hit = self._intersect_building_cell(b, ox, oy, oz, dx, dy, dz, idx, idy, idz, best_t)
                    if cell_hit is not None:
                        best_t = cell_hit[1]
                        best_hit = cell_hit
                        if best_t <= t_next + 1e-3:
                            break

                    if t_max_x < t_max_z:
                        t_cur = t_max_x
                        t_max_x += t_delta_x
                        gx += step_x
                    else:
                        t_cur = t_max_z
                        t_max_z += t_delta_z
                        gz += step_z

        if best_hit is None:
            slum = self.sky_luminance(dx, dy, dz)
            mdot = dx * MOON_DIR[0] + dy * MOON_DIR[1] + dz * MOON_DIR[2]
            smat = MAT_LIGHT if (mdot > 0.9986 or slum > 0.56) else MAT_SKY
            return slum, max_t, smat

        kind, t_hit, nx, ny, nz, b = best_hit
        hx = ox + t_hit * dx
        hy = oy + t_hit * dy
        hz = oz + t_hit * dz
        mat_id = MAT_BUILDING

        if kind == "lamp_glow":
            lum = 1.0
            mat_id = MAT_LIGHT
        elif kind == "wall":
            alb, sp_k, em, direct = self._shade_facade(b, hx, hy, hz, nx, ny, nz, dx, dy, dz)
            if direct:
                lum = em
                mat_id = MAT_LIGHT if em > 0.25 else MAT_SKY
            else:
                lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, sp_k, em, t_hit, b)
                mat_id = MAT_BUILDING
        elif kind == "clock":
            # Opplyst takklokke (viser nattid 23:10)
            if nz < -0.5:
                rr = math.hypot(hx - b.cx, hy - (b.wall_h + 1.38))
                if rr <= 0.85:
                    if rr >= 0.70:
                        lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.30, 0.08, 0.0, t_hit, b)
                        mat_id = MAT_BUILDING
                    else:
                        dial = 0.94 - 0.14 * smoothstep(0.55, 0.70, rr)
                        ang = math.atan2(hy - (b.wall_h + 1.38), hx - b.cx)
                        if 0.48 <= rr <= 0.64 and abs(math.sin(ang * 6.0)) < 0.15:
                            dial = 0.10
                        if rr < 0.09:
                            dial = 0.06
                        lum = dial
                        mat_id = MAT_LIGHT
                else:
                    lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, b.stone_alb + 0.08, 0.05, 0.0, t_hit, b)
                    mat_id = MAT_BUILDING
            else:
                lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, b.stone_alb, 0.04, 0.0, t_hit, b)
                mat_id = MAT_BUILDING
        elif kind == "roof":
            seam = 0.05 if abs((hx * 1.4) - round(hx * 1.4)) < 0.09 else 0.0
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, clamp01(b.roof_alb + seam), 0.18, 0.0, t_hit, b)
            mat_id = MAT_BUILDING
        elif kind == "cornice":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, clamp01(b.stone_alb + 0.12), 0.06, 0.0, t_hit, b)
            mat_id = MAT_BUILDING
        elif kind == "chimney":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.44, 0.04, 0.0, t_hit, b)
            mat_id = MAT_BUILDING
        elif kind == "step":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.64, 0.05, 0.04, t_hit, b)
            mat_id = MAT_BUILDING
        elif kind == "bench":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.34, 0.10, 0.0, t_hit, b)
            mat_id = MAT_NATURE
        elif kind == "planter":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.58 if ny < 0.5 else 0.18, 0.04, 0.0, t_hit, b)
            mat_id = MAT_NATURE
        elif kind == "crate":
            plank = -0.05 if abs((hy * 4.5) - round(hy * 4.5)) < 0.10 else 0.0
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, clamp01(0.52 + plank), 0.04, 0.0, t_hit, b)
            mat_id = MAT_NATURE
        elif kind == "lamp_pole":
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, 0.18, 0.32, 0.0, t_hit, b)
            mat_id = MAT_STREET
        elif kind == "rubble":
            crumble = 0.10 * math.sin(hx * 3.8 + hz * 4.1) * math.cos(hy * 5.2)
            crack = -0.10 if abs(math.sin((hx + hz) * 2.6)) < 0.12 else 0.0
            alb = clamp01(0.36 + crumble + crack)
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, 0.04, 0.02, t_hit, b)
            mat_id = MAT_EMBER
        elif kind == "rubble_wall":
            row = math.floor(hy * 2.1)
            mortar = -0.09 if (hy * 2.1 - row) < 0.12 else 0.0
            jagged = 0.07 * math.sin(hx * 2.9 - hz * 2.7)
            alb = clamp01(b.stone_alb * 0.78 + mortar + jagged)
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, 0.03, 0.0, t_hit, b)
            mat_id = MAT_EMBER
        elif kind == "rubble_ember":
            # Ulmende glod i midten av de raserte murrestene
            glow_p = 0.5 + 0.5 * math.sin(hx * 5.5 + hz * 6.2 + hy * 4.0)
            lum = clamp01(0.42 + 0.52 * glow_p)
            mat_id = MAT_EMBER
        elif kind == "sidewalk_ruin":
            scorch = 0.12 * math.sin(hx * 1.9 + hz * 2.3)
            alb = clamp01(0.34 + scorch)
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, 0.04, 0.0, t_hit, b)
            mat_id = MAT_EMBER
        elif kind == "sidewalk":
            if ny > 0.5:
                gx_t = abs((hx * 0.72) - round(hx * 0.72))
                gz_t = abs((hz * 0.72) - round(hz * 0.72))
                joint = -0.09 if (gx_t < 0.04 or gz_t < 0.04) else 0.0
                alb = clamp01(0.58 + joint)
            else:
                alb = 0.42
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, 0.06, 0.0, t_hit, b)
            mat_id = MAT_STREET
        else:
            # Gateplan / asfalt / fotgjengerfelt og veimerker
            lx_m = hx % CELL_SIZE
            lz_m = hz % CELL_SIZE
            dx_road = min(lx_m, CELL_SIZE - lx_m)
            dz_road = min(lz_m, CELL_SIZE - lz_m)
            cobble = 0.025 * math.sin(hx * 2.1) * math.cos(hz * 2.1)
            alb = 0.25 + cobble
            # Stiplede midtlinjer
            if dx_road < 0.18 and dz_road > ROAD_HALF and (abs(((hz * 0.22) - math.floor(hz * 0.22)) - 0.5) < 0.24):
                alb = 0.68
            elif dz_road < 0.18 and dx_road > ROAD_HALF and (abs(((hx * 0.22) - math.floor(hx * 0.22)) - 0.5) < 0.24):
                alb = 0.68
            # Fotgjengerfelt ved veikryss
            elif 4.4 < dx_road < 6.4 and dz_road < ROAD_HALF - 0.4 and abs(((hz * 0.85) - math.floor(hz * 0.85)) - 0.5) < 0.24:
                alb = 0.62
            elif 4.4 < dz_road < 6.4 and dx_road < ROAD_HALF - 0.4 and abs(((hx * 0.85) - math.floor(hx * 0.85)) - 0.5) < 0.24:
                alb = 0.62
            lum = self._shade_night_lit(hx, hy, hz, nx, ny, nz, dx, dy, dz, clamp01(alb), 0.10, 0.0, t_hit, None)
            mat_id = MAT_STREET

        # Mork, atmosfaerisk storbyskygge / nattdis (sterke lyskilder skinner tydeligere gjennom nattdisen)
        fog_scale = 0.0045 if (kind == "lamp_glow" or lum > 0.72) else 0.0110
        fog_amt = 1.0 - math.exp(-t_hit * fog_scale)
        haze = 0.095
        return clamp01(lum * (1.0 - fog_amt) + haze * fog_amt), t_hit, mat_id

    def _shade_night_lit(self, hx, hy, hz, nx, ny, nz, dx, dy, dz, alb, spec_k, em, t_hit, b_hint):
        ndotl = max(0.0, nx * MOON_DIR[0] + ny * MOON_DIR[1] + nz * MOON_DIR[2])
        sh = 1.0
        if ndotl > 0.0 and t_hit < 75.0:
            sh = self._quick_moon_shadow(hx, hy, hz)

        # Punktlys fra gatelykter i egen + nabo-celler (kun innenfor 55 m for fart)
        boost = 0.0
        if t_hit < 78.0:
            if b_hint is not None:
                gx0, gz0 = b_hint.gx, b_hint.gz
            else:
                gx0, gz0 = self.city.cell_of(hx, hz)
            for dz_c in (-1, 0, 1):
                for dx_c in (-1, 0, 1):
                    nb = self.city.get_building(gx0 + dx_c, gz0 + dz_c)
                    if nb is None:
                        continue
                    if nb.demolished:
                        vx = nb.cx - hx
                        vz = nb.cz - hz
                        if abs(vx) < 13.0 and abs(vz) < 13.0:
                            vy = (SIDEWALK_Y + 1.8) - hy
                            d2 = vx * vx + vy * vy + vz * vz
                            if d2 < 170.0:
                                ndl = (vx * nx + vy * ny + vz * nz) / math.sqrt(d2)
                                if ndl > 0.0:
                                    boost += (12.0 * ndl) / (d2 + 6.0)
                        continue
                    for lx, lz in nb.lamps:
                        vx = lx - hx
                        vz = lz - hz
                        if abs(vx) > 15.0 or abs(vz) > 15.0:
                            continue
                        vy = 4.45 - hy
                        d2 = vx * vx + vy * vy + vz * vz
                        if d2 < 230.0:
                            d = math.sqrt(d2)
                            ndl = (vx * nx + vy * ny + vz * nz) / d
                            if ndl > 0.0:
                                boost += (26.0 * ndl) / (d2 + 7.0)
                    # Portlykt
                    vx = nb.door_x - hx
                    vz = (nb.door_z - 0.35) - hz
                    if abs(vx) < 9.5 and abs(vz) < 9.5:
                        vy = 3.25 - hy
                        d2 = vx * vx + vy * vy + vz * vz
                        if d2 < 90.0:
                            d = math.sqrt(d2)
                            ndl = (vx * nx + vy * ny + vz * nz) / d
                            if ndl > 0.0:
                                boost += (11.0 * ndl) / (d2 + 3.5)

        amb = 0.11 + 0.06 * max(0.0, ny)
        lum = alb * (amb + 0.30 * ndotl * sh + boost)

        if spec_k > 0.0 and ndotl > 0.0 and sh > 0.4:
            hxv = MOON_DIR[0] - dx
            hyv = MOON_DIR[1] - dy
            hzv = MOON_DIR[2] - dz
            hl = 1.0 / math.sqrt(hxv * hxv + hyv * hyv + hzv * hzv)
            sp = max(0.0, (nx * hxv + ny * hyv + nz * hzv) * hl)
            lum += spec_k * 0.65 * (sp ** 16)

        return clamp01(lum + em)
