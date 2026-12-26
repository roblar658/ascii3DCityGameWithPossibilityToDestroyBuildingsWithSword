"""Optimalisert 3D ASCII-rendering for spiller med sverd, 10x virvelangrep, 120 NPC-er, gnister og Z-buffer."""

import math
from .exterior_scene import MOON_DIR
from .math3d import clamp01


def project_point_to_grid(px, py, pz, cam, rows, cols, img_aspect):
    """Projiserer et 3D-punkt til (col, row, depth_fwd) med eksakt samme kamera som scenen."""
    ox, oy, oz = cam["origin"]
    fx, fy, fz = cam["fwd"]
    rx, ry, rz = cam["right"]
    ux, uy, uz = cam["up"]
    tan_y = cam["tan_y"]

    dx = px - ox
    dy = py - oy
    dz = pz - oz
    vz = dx * fx + dy * fy + dz * fz
    if vz <= 0.25:
        return None
    vx = dx * rx + dy * ry + dz * rz
    vy = dx * ux + dy * uy + dz * uz
    ndc_x = vx / vz
    ndc_y = vy / vz
    c = (ndc_x / (img_aspect * tan_y) + 1.0) * 0.5 * cols - 0.5
    r = (1.0 - ndc_y / tan_y) * 0.5 * rows - 0.5
    return c, r, vz


def _pack_sphere(cx, cy, cz, r, alb, spec, rim, em, ox, oy, oz):
    px = ox - cx
    py = oy - cy
    pz = oz - cz
    return (0, px, py, pz, px * px + py * py + pz * pz - r * r, 1.0 / r, alb, spec, rim, em)


def _pack_capsule(ax, ay, az, bx, by, bz, r, alb, spec, rim, em, ox, oy, oz):
    bax = bx - ax
    bay = by - ay
    baz = bz - az
    baba = bax * bax + bay * bay + baz * baz
    if baba < 1e-10:
        return _pack_sphere(ax, ay, az, r, alb, spec, rim, em, ox, oy, oz)
    oax = ox - ax
    oay = oy - ay
    oaz = oz - az
    obx = ox - bx
    oby = oy - by
    obz = oz - bz
    baoa = bax * oax + bay * oay + baz * oaz
    oaoa = oax * oax + oay * oay + oaz * oaz
    r2 = r * r
    return (
        1,
        bax, bay, baz, baba,
        oax, oay, oaz,
        obx, oby, obz,
        baoa,
        baba * oaoa - baoa * baoa - r2 * baba,
        oaoa - r2,
        obx * obx + oby * oby + obz * obz - r2,
        1.0 / r,
        alb, spec, rim, em,
    )


def build_actor_primitives(actor, ox, oy, oz):
    """Bygger forhaandsberegnede 3D-sfarer og kapsler for spiller (med vanlig sverd) eller NPC."""
    px, py, pz = actor.x, actor.y, actor.z
    fx, fz = actor.facing_x, actor.facing_z
    rx, rz = fz, -fx

    st = actor.style
    h_scale = st.get("height_scale", 1.0)
    coat_alb = st.get("coat_alb", 0.28)
    pants_alb = st.get("pants_alb", 0.16)
    scarf_alb = st.get("scarf_alb", 0.90)
    hat_alb = st.get("hat_alb", 0.24)
    has_brim = st.get("has_brim", True)
    has_pack = st.get("has_pack", False)
    is_player = st.get("is_player", False)
    has_sword = st.get("has_sword", False)
    hurt_glow = 0.28 if getattr(actor, "hurt_timer", 0.0) > 0.0 else 0.0
    in_whirl = getattr(actor, "whirl_timer", 0.0) > 0.0

    prims = []

    if not getattr(actor, "alive", True):
        def pt_flat(lx, ly, lz):
            return (px + lx * rx + lz * fx, py + ly, pz + lx * rz + lz * fz)
        prims.append(_pack_capsule(*pt_flat(-0.12, 0.16, -0.85), *pt_flat(-0.12, 0.16, -0.05), 0.11, pants_alb, 0.05, 0.22, 0.0, ox, oy, oz))
        prims.append(_pack_capsule(*pt_flat(0.14, 0.16, -0.82), *pt_flat(0.14, 0.16, -0.05), 0.11, pants_alb, 0.05, 0.22, 0.0, ox, oy, oz))
        prims.append(_pack_capsule(*pt_flat(0.0, 0.20, -0.05), *pt_flat(0.0, 0.22, 0.56), 0.22, coat_alb, 0.06, 0.25, 0.0, ox, oy, oz))
        prims.append(_pack_sphere(*pt_flat(0.0, 0.22, 0.82), 0.20, 0.76, 0.06, 0.22, 0.0, ox, oy, oz))
        prims.append(_pack_capsule(*pt_flat(-0.26, 0.17, 0.45), *pt_flat(-0.55, 0.14, 0.72), 0.085, coat_alb, 0.06, 0.20, 0.0, ox, oy, oz))
        prims.append(_pack_capsule(*pt_flat(0.26, 0.17, 0.45), *pt_flat(0.55, 0.14, 0.20), 0.085, coat_alb, 0.06, 0.20, 0.0, ox, oy, oz))
        return (px, py + 0.25, pz), 1.25, prims

    speed = math.hypot(actor.vx, actor.vz)
    move_amt = clamp01(speed / 3.8)
    air = not actor.on_ground

    sy = actor.squash * h_scale
    sx = (1.0 / math.sqrt(max(0.55, actor.squash))) * (0.94 + 0.06 * h_scale)

    def pt(lx, ly, lz):
        return (px + (lx * sx) * rx + (lz * sx) * fx, py + ly * sy, pz + (lx * sx) * rz + (lz * sx) * fz)

    if air:
        rising = actor.vy > -1.0
        leg_l_fwd = 0.28 if rising else 0.14
        leg_l_up = 0.22 if rising else 0.10
        leg_r_fwd = -0.22 if rising else -0.10
        leg_r_up = 0.08
        arm_l_fwd = -0.20
        arm_l_up = 0.05
        arm_r_fwd = 0.26
        arm_r_up = 0.45 if rising else 0.26
        bob = 0.0
        lean = 0.10 if rising else -0.05
    else:
        ph = actor.walk_phase
        sw = math.sin(ph) * move_amt
        leg_l_fwd = 0.34 * sw
        leg_r_fwd = -0.34 * sw
        leg_l_up = max(0.0, math.cos(ph)) * 0.11 * move_amt
        leg_r_up = max(0.0, -math.cos(ph)) * 0.11 * move_amt
        arm_l_fwd = -0.30 * sw
        arm_r_fwd = 0.24 * sw
        arm_l_up = 0.0
        arm_r_up = 0.0
        bob = abs(math.sin(ph)) * 0.055 * move_amt + 0.018 * math.sin(actor.idle_time * 2.4) * (1.0 - move_amt)
        lean = 0.06 * move_amt

    if getattr(actor, "attack_anim", 0.0) > 0.0:
        arm_r_fwd = 0.55
        arm_r_up = 0.35

    rim_boost = 0.44 if is_player else 0.28

    # 1. Ben og stovler
    hip_y = 0.96 + bob
    prims.append(_pack_capsule(*pt(-0.14, hip_y, 0.0), *pt(-0.15, 0.14 + leg_l_up, leg_l_fwd), 0.115 * sx, pants_alb, 0.06, rim_boost, hurt_glow, ox, oy, oz))
    prims.append(_pack_capsule(*pt(0.14, hip_y, 0.0), *pt(0.15, 0.14 + leg_r_up, leg_r_fwd), 0.115 * sx, pants_alb, 0.06, rim_boost, hurt_glow, ox, oy, oz))

    # 2. Frakk / jakke og lyst skjerf
    prims.append(_pack_capsule(*pt(0.0, 0.96 + bob, 0.0), *pt(0.0, 1.52 + bob, lean), 0.235 * sx, coat_alb, 0.08, rim_boost, hurt_glow, ox, oy, oz))
    prims.append(_pack_sphere(*pt(0.0, 1.66 + bob, lean + 0.03), 0.172 * sx, scarf_alb, 0.06, rim_boost * 0.6, hurt_glow * 0.5, ox, oy, oz))

    # 3. Venstre arm
    sh_l = pt(-0.27, 1.54 + bob, lean)
    hand_l = pt(-0.34, 1.28 + bob, lean + 0.35) if in_whirl else pt(-0.34, 1.04 + bob + arm_l_up, lean + arm_l_fwd)
    prims.append(_pack_capsule(*sh_l, *hand_l, 0.088 * sx, clamp01(coat_alb + 0.05), 0.08, rim_boost, hurt_glow, ox, oy, oz))

    # 4. Hoyre arm + vanlig sverd (10x megasverd tegnes separat med egen ultra-rask per-primitiv boks!)
    sh_r = pt(0.27, 1.54 + bob, lean)
    sword_t = getattr(actor, "sword_timer", 0.0) if has_sword else 0.0
    bound_extra = 0.0

    if has_sword and in_whirl:
        hand_r = pt(0.22, 1.32 + bob, lean + 0.42)
        prims.append(_pack_capsule(*sh_r, *hand_r, 0.092 * sx, clamp01(coat_alb + 0.08), 0.10, rim_boost, 0.25, ox, oy, oz))
    elif has_sword:
        if sword_t > 0.0:
            prog = 1.0 - (sword_t / actor.SWORD_SWING_DUR)
            ang = -1.35 + prog * 2.75
            ca, sa = math.cos(ang), math.sin(ang)
            hx_l = 0.24 - 0.58 * sa
            hy_l = 1.28 + bob + 0.16 * math.sin(prog * math.pi)
            hz_l = lean + 0.36 + 0.42 * ca
            hand_r = pt(hx_l, hy_l, hz_l)

            bx_dir = -sa * 0.92 + ca * 0.35
            bz_dir = ca * 0.92 + sa * 0.35
            tip = pt(hx_l + bx_dir * 1.38, hy_l + 0.06, hz_l + bz_dir * 1.38)
            gx_d, gz_d = bz_dir * 0.24, -bx_dir * 0.24
            guard_a = pt(hx_l + bx_dir * 0.10 - gx_d, hy_l + 0.01, hz_l + bz_dir * 0.10 - gz_d)
            guard_b = pt(hx_l + bx_dir * 0.10 + gx_d, hy_l + 0.01, hz_l + bz_dir * 0.10 + gz_d)

            prims.append(_pack_capsule(*sh_r, *hand_r, 0.088 * sx, clamp01(coat_alb + 0.06), 0.08, rim_boost, hurt_glow, ox, oy, oz))
            prims.append(_pack_capsule(*guard_a, *guard_b, 0.052, 0.85, 0.50, 0.35, 0.12, ox, oy, oz))
            prims.append(_pack_capsule(*hand_r, *tip, 0.060, 0.98, 0.85, 0.65, 0.58, ox, oy, oz))

            for k in (1, 2, 3):
                p_prev = max(0.0, prog - k * 0.14)
                a_p = -1.35 + p_prev * 2.75
                cp, sp_a = math.cos(a_p), math.sin(a_p)
                tx_d = -sp_a * 0.92 + cp * 0.35
                tz_d = cp * 0.92 + sp_a * 0.35
                arc_pt = pt(0.18 - 0.45 * sp_a + tx_d * 1.15, hy_l + 0.04, lean + 0.32 + 0.36 * cp + tz_d * 1.15)
                prims.append(_pack_sphere(*arc_pt, 0.115 - k * 0.018, 1.0, 0.2, 0.0, 0.88 - k * 0.22, ox, oy, oz))
            bound_extra = 1.15
        else:
            hand_r = pt(0.36, 1.12 + bob + arm_r_up, lean + 0.22 + arm_r_fwd * 0.5)
            tip = pt(0.56, 2.02 + bob + arm_r_up, lean + 0.92 + arm_r_fwd * 0.5)
            guard_a = pt(0.22, 1.24 + bob + arm_r_up, lean + 0.34 + arm_r_fwd * 0.5)
            guard_b = pt(0.54, 1.16 + bob + arm_r_up, lean + 0.26 + arm_r_fwd * 0.5)

            prims.append(_pack_capsule(*sh_r, *hand_r, 0.088 * sx, clamp01(coat_alb + 0.05), 0.08, rim_boost, hurt_glow, ox, oy, oz))
            prims.append(_pack_capsule(*guard_a, *guard_b, 0.048, 0.85, 0.50, 0.30, 0.10, ox, oy, oz))
            prims.append(_pack_capsule(*hand_r, *tip, 0.054, 0.96, 0.82, 0.60, 0.38, ox, oy, oz))
            bound_extra = 0.72
    else:
        hand_r = pt(0.34, 1.04 + bob + arm_r_up, lean + arm_r_fwd)
        prims.append(_pack_capsule(*sh_r, *hand_r, 0.088 * sx, clamp01(coat_alb + 0.05), 0.08, rim_boost, hurt_glow, ox, oy, oz))

    # 5. Hode og lue/hatt
    prims.append(_pack_sphere(*pt(0.0, 1.88 + bob, lean + 0.03), 0.214 * sx, 0.82, 0.08, rim_boost * 0.6, hurt_glow * 0.5, ox, oy, oz))
    prims.append(_pack_sphere(*pt(0.0, 2.02 + bob, lean + 0.01), 0.224 * sx, hat_alb, 0.16, rim_boost, hurt_glow * 0.3, ox, oy, oz))
    if has_brim:
        prims.append(_pack_capsule(*pt(-0.12, 1.98 + bob, lean + 0.20), *pt(0.12, 1.98 + bob, lean + 0.20), 0.064 * sx, max(0.10, hat_alb - 0.08), 0.18, rim_boost * 0.8, 0.0, ox, oy, oz))

    if has_pack:
        prims.append(_pack_capsule(*pt(0.0, 1.24 + bob, lean - 0.22), *pt(0.0, 1.50 + bob, lean - 0.22), 0.148 * sx, 0.42, 0.06, rim_boost, 0.0, ox, oy, oz))

    center = (px, py + 1.15 * sy, pz)
    bound_radius = 1.28 * max(1.0, h_scale) + bound_extra
    return center, bound_radius, prims


def _build_mega_whirl_items(player, ox, oy, oz):
    """Bygger det 10x enorme 3D-sverdet (13.8 m blad!) + virvel-sjokkbuer med egne tight-bokser.

    Returnerer liste av (sample_points_with_rad, packed_primitive) for ultra-rask per-primitiv rasterisering.
    """
    scale = player.current_whirl_scale()
    blade_len = 1.38 * scale               # 13.8 meter langt kjempesverd ved 10x!
    blade_rad = 0.044 * scale              # ~0.44 m tykt glodende blad
    guard_half = 0.18 * scale              # ~3.6 m bred tverrstang!
    guard_rad = 0.035 * scale
    hilt_len = 0.22 * scale

    ang = player.whirl_angle
    fx = math.sin(ang)
    fz = math.cos(ang)
    rx = fz
    rz = -fx

    # Utgangspunkt i spillerens hender
    hx = player.x + fx * 0.55
    hy = player.y + 1.42
    hz = player.z + fz * 0.55

    # Bladet peker ut horisontalt med en lett dramatisk helning
    tip_x = hx + fx * blade_len
    tip_y = hy + 0.55
    tip_z = hz + fz * blade_len

    pom_x = hx - fx * hilt_len
    pom_y = hy - 0.06
    pom_z = hz - fz * hilt_len

    ga_x = hx + fx * (0.14 * scale) - rx * guard_half
    ga_y = hy + 0.05
    ga_z = hz + fz * (0.14 * scale) - rz * guard_half
    gb_x = hx + fx * (0.14 * scale) + rx * guard_half
    gb_y = hy + 0.05
    gb_z = hz + fz * (0.14 * scale) + rz * guard_half

    items = []

    # 1. Kjempe-hjaelte / pommel
    items.append((
        [(pom_x, pom_y, pom_z, guard_rad), (hx, hy, hz, guard_rad)],
        _pack_capsule(pom_x, pom_y, pom_z, hx, hy, hz, guard_rad * 0.9, 0.35, 0.40, 0.30, 0.12, ox, oy, oz),
    ))
    # 2. Kjempe-tverrstang (crossguard)
    items.append((
        [(ga_x, ga_y, ga_z, guard_rad), (gb_x, gb_y, gb_z, guard_rad)],
        _pack_capsule(ga_x, ga_y, ga_z, gb_x, gb_y, gb_z, guard_rad, 0.94, 0.65, 0.45, 0.45, ox, oy, oz),
    ))
    # 3. 10x Kjempe-sverdblad (delt i 2 overlappende seksjoner for ekstra tight 2D-boks i perspektiv!)
    mid_x = 0.5 * (hx + tip_x)
    mid_y = 0.5 * (hy + tip_y)
    mid_z = 0.5 * (hz + tip_z)
    items.append((
        [(hx, hy, hz, blade_rad), (mid_x, mid_y, mid_z, blade_rad)],
        _pack_capsule(hx, hy, hz, mid_x, mid_y, mid_z, blade_rad, 1.0, 0.90, 0.70, 0.80, ox, oy, oz),
    ))
    items.append((
        [(mid_x, mid_y, mid_z, blade_rad), (tip_x, tip_y, tip_z, blade_rad * 0.85)],
        _pack_capsule(mid_x, mid_y, mid_z, tip_x, tip_y, tip_z, blade_rad * 0.92, 1.0, 0.95, 0.75, 0.92, ox, oy, oz),
    ))

    # 4. 360-graders virvel-hoggbue (4 lysende sjokkbolge-segmenter bak kjempebladet!)
    for k in range(4):
        a0 = ang - (k + 0.1) * 0.42
        a1 = ang - (k + 1.05) * 0.42
        r_arc = blade_len * (0.94 - k * 0.04)
        p0x = player.x + math.sin(a0) * r_arc
        p0y = hy + 0.45 + 0.25 * math.sin(a0 * 2.0)
        p0z = player.z + math.cos(a0) * r_arc
        p1x = player.x + math.sin(a1) * r_arc
        p1y = hy + 0.45 + 0.25 * math.sin(a1 * 2.0)
        p1z = player.z + math.cos(a1) * r_arc
        rad_a = max(0.14, 0.36 - k * 0.055)
        em_a = max(0.32, 0.96 - k * 0.18)
        items.append((
            [(p0x, p0y, p0z, rad_a), (p1x, p1y, p1z, rad_a)],
            _pack_capsule(p0x, p0y, p0z, p1x, p1y, p1z, rad_a, 1.0, 0.40, 0.20, em_a, ox, oy, oz),
        ))

    # 5. Indre virvelring (halv radius) for skikkelig tornado-folelse!
    for k in range(3):
        a0 = ang - k * 0.65 - 0.3
        a1 = a0 - 0.60
        r_in = blade_len * 0.52
        p0x = player.x + math.sin(a0) * r_in
        p0z = player.z + math.cos(a0) * r_in
        p1x = player.x + math.sin(a1) * r_in
        p1z = player.z + math.cos(a1) * r_in
        rad_i = 0.24 - k * 0.04
        items.append((
            [(p0x, hy + 0.2, p0z, rad_i), (p1x, hy + 0.2, p1z, rad_i)],
            _pack_capsule(p0x, hy + 0.2, p0z, p1x, hy + 0.2, p1z, rad_i, 0.95, 0.25, 0.15, 0.78 - k * 0.18, ox, oy, oz),
        ))

    return items


def _eval_packed_prim(prim, dx, dy, dz, best_t, sqrt):
    """Evaluerer et ferdigpakket sfare-/kapselprimitiv mot straale (dx, dy, dz)."""
    if prim[0] == 0:
        _, spx, spy, spz, spc, inv_r, alb, spk, rmk, emk = prim
        sb = spx * dx + spy * dy + spz * dz
        sd = sb * sb - spc
        if sd >= 0.0:
            st = -sb - sqrt(sd)
            if 1e-4 < st < best_t:
                return st, (spx + st * dx) * inv_r, (spy + st * dy) * inv_r, (spz + st * dz) * inv_r, alb, spk, rmk, emk
        return None

    (
        _, bax, bay, baz, baba,
        oax, oay, oaz,
        obx, oby, obz,
        baoa, c_cap, c_a, c_b,
        inv_r, alb, spk, rmk, emk,
    ) = prim
    bard = bax * dx + bay * dy + baz * dz
    rdoa = dx * oax + dy * oay + dz * oaz
    a_c = baba - bard * bard
    if a_c > 1e-10:
        b_cap = baba * rdoa - baoa * bard
        h_cap = b_cap * b_cap - a_c * c_cap
        if h_cap >= 0.0:
            t_c = (-b_cap - sqrt(h_cap)) / a_c
            y_c = baoa + t_c * bard
            if 0.0 <= y_c <= baba:
                if 1e-4 < t_c < best_t:
                    k_c = y_c / baba
                    return (
                        t_c,
                        (oax + t_c * dx - bax * k_c) * inv_r,
                        (oay + t_c * dy - bay * k_c) * inv_r,
                        (oaz + t_c * dz - baz * k_c) * inv_r,
                        alb, spk, rmk, emk,
                    )
            else:
                if y_c <= 0.0:
                    b2 = rdoa
                    h2 = b2 * b2 - c_a
                    if h2 >= 0.0:
                        t2 = -b2 - sqrt(h2)
                        if 1e-4 < t2 < best_t:
                            return t2, (oax + t2 * dx) * inv_r, (oay + t2 * dy) * inv_r, (oaz + t2 * dz) * inv_r, alb, spk, rmk, emk
                else:
                    b2 = dx * obx + dy * oby + dz * obz
                    h2 = b2 * b2 - c_b
                    if h2 >= 0.0:
                        t2 = -b2 - sqrt(h2)
                        if 1e-4 < t2 < best_t:
                            return t2, (obx + t2 * dx) * inv_r, (oby + t2 * dy) * inv_r, (obz + t2 * dz) * inv_r, alb, spk, rmk, emk
    return None


def composite_actors_into_rows(
    actors,
    cam,
    rows,
    cols,
    img_aspect,
    world_lum,
    world_z,
    base_lines,
    ramp,
    lamps_provider=None,
    is_interior=False,
):
    """Inline-optimalisert 3D Z-buffer-kompositing for spiller (med 10x virvelsverd!) + NPC-er + partikler."""
    ox, oy, oz = cam["origin"]
    fx, fy, fz = cam["fwd"]
    rx, ry, rz = cam["right"]
    ux, uy, uz = cam["up"]
    tan_y = cam["tan_y"]
    ramp_max = len(ramp) - 1
    moon_x, moon_y, moon_z = MOON_DIR

    inv_rows = 2.0 / rows
    inv_cols = 2.0 / cols
    sx_scale = img_aspect * tan_y
    half_rows = 0.5 * rows
    half_cols = 0.5 * cols

    dirty_rows = {}
    cell_z = {}
    sqrt = math.sqrt
    exp = math.exp
    floor = math.floor
    ceil = math.ceil

    # 1. Tegn spillerkropp + alle synlige NPC-er (uten aa dra med store partikler i kroppsboksen!)
    all_particles = []
    whirling_players = []

    for actor in actors:
        dust_list = getattr(actor, "dust", ())
        if dust_list:
            all_particles.extend(dust_list)
        if getattr(actor, "whirl_timer", 0.0) > 0.0 and actor.style.get("has_sword"):
            whirling_players.append(actor)

        dist_center = sqrt((actor.x - ox) ** 2 + (actor.y + 1.1 - oy) ** 2 + (actor.z - oz) ** 2)
        if not is_interior and dist_center > 72.0:
            continue

        center, bound_r, prims = build_actor_primitives(actor, ox, oy, oz)
        cx_b, cy_b, cz_b = center

        pr_c = project_point_to_grid(cx_b, cy_b, cz_b, cam, rows, cols, img_aspect)
        if pr_c is None:
            continue
        pc_c, pr_yc, vz_c = pr_c

        h_half_w = 0.62 + (1.28 if getattr(actor, "sword_timer", 0.0) > 0.0 else (0.55 if actor.style.get("has_sword") else 0.0))
        if not getattr(actor, "alive", True):
            h_half_w = 1.15
        body_rad_r = (bound_r / (vz_c * tan_y)) * half_rows + 1.2
        body_rad_c = (h_half_w / (vz_c * sx_scale)) * half_cols + 1.6

        r_min = int(floor(pr_yc - body_rad_r))
        r_max = int(ceil(pr_yc + body_rad_r))
        c_min = int(floor(pc_c - body_rad_c))
        c_max = int(ceil(pc_c + body_rad_c))

        pr_s = project_point_to_grid(actor.x, actor.ground_y + 0.02, actor.z, cam, rows, cols, img_aspect)
        if pr_s is not None:
            pc_s, pr_ys, vz_s = pr_s
            sr_r = (0.34 / (vz_s * tan_y)) * half_rows + 1.2
            sr_c = (0.80 / (vz_s * sx_scale)) * half_cols + 1.6
            r_min = min(r_min, int(floor(pr_ys - sr_r)))
            r_max = max(r_max, int(ceil(pr_ys + sr_r)))
            c_min = min(c_min, int(floor(pc_s - sr_c)))
            c_max = max(c_max, int(ceil(pc_s + sr_c)))

        r_min = max(0, r_min)
        r_max = min(rows - 1, r_max)
        c_min = max(0, c_min)
        c_max = min(cols - 1, c_max)
        if r_min > r_max or c_min > c_max:
            continue

        min_possible_t = dist_center - bound_r - 0.5
        any_visible = False
        step_r = max(1, (r_max - r_min) // 4)
        step_c = max(1, (c_max - c_min) // 4)
        for rr in range(r_min, r_max + 1, step_r):
            roff = rr * cols
            for cc in range(c_min, c_max + 1, step_c):
                if world_z[roff + cc] > min_possible_t:
                    any_visible = True
                    break
            if any_visible:
                break
        if not any_visible:
            continue

        near_lamps = lamps_provider(cx_b, cz_b) if lamps_provider is not None else ()

        jump_h = max(0.0, actor.y - actor.ground_y)
        shadow_r = 0.52 + 0.14 * min(2.2, jump_h)
        shadow_inv_r2 = 1.0 / (shadow_r * shadow_r)
        shadow_strength = 0.62 * exp(-jump_h * 0.42)
        shadow_y = actor.ground_y + 0.015

        b_ocx, b_ocy, b_ocz = ox - cx_b, oy - cy_b, oz - cz_b
        b_c = b_ocx * b_ocx + b_ocy * b_ocy + b_ocz * b_ocz - (bound_r * bound_r)

        for r in range(r_min, r_max + 1):
            row_off = r * cols
            ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
            base_dx = fx + ndc_y * ux
            base_dy = fy + ndc_y * uy
            base_dz = fz + ndc_y * uz
            row_buf = dirty_rows.get(r)

            for c in range(c_min, c_max + 1):
                idx_cell = row_off + c
                bg_z = world_z[idx_cell]
                cur_z = cell_z.get(idx_cell, bg_z)
                if cur_z <= min_possible_t:
                    continue

                ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
                dx = base_dx + ndc_x * rx
                dy = base_dy + ndc_x * ry
                dz = base_dz + ndc_x * rz
                inv_d = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
                dx *= inv_d
                dy *= inv_d
                dz *= inv_d

                best_t = cur_z
                hit_lum = -1.0
                wrote_z = False

                b_b = b_ocx * dx + b_ocy * dy + b_ocz * dz
                b_disc = b_b * b_b - b_c
                if b_disc >= 0.0 and (-b_b - sqrt(b_disc)) < best_t:
                    hit_res = None
                    for prim in prims:
                        res = _eval_packed_prim(prim, dx, dy, dz, best_t, sqrt)
                        if res is not None:
                            best_t = res[0]
                            hit_res = res

                    if hit_res is not None:
                        _, hit_nx, hit_ny, hit_nz, alb, spec_k, rim_k, em_k = hit_res
                        hx = ox + best_t * dx
                        hy = oy + best_t * dy
                        hz = oz + best_t * dz

                        boost = 0.0
                        for lx, ly, lz, lpow, lsoft in near_lamps:
                            vx = lx - hx
                            vy = ly - hy
                            vz = lz - hz
                            d2 = vx * vx + vy * vy + vz * vz
                            if d2 < 270.0:
                                ndl = (vx * hit_nx + vy * hit_ny + vz * hit_nz) / sqrt(d2)
                                if ndl > 0.0:
                                    boost += (lpow * ndl) / (d2 + lsoft)

                        if is_interior:
                            lum = alb * (0.24 + boost * 1.10) + em_k
                        else:
                            ndotl = hit_nx * moon_x + hit_ny * moon_y + hit_nz * moon_z
                            if ndotl < 0.0:
                                ndotl = 0.0
                            lum = alb * (0.20 + 0.36 * ndotl + boost * 1.20) + em_k
                            if spec_k > 0.0 and ndotl > 0.0:
                                hxv = moon_x - dx
                                hyv = moon_y - dy
                                hzv = moon_z - dz
                                hl = 1.0 / sqrt(hxv * hxv + hyv * hyv + hzv * hzv)
                                sp = (hit_nx * hxv + hit_ny * hyv + hit_nz * hzv) * hl
                                if sp > 0.0:
                                    lum += spec_k * 0.75 * (sp ** 14)

                        grazing = 1.0 - abs(hit_nx * dx + hit_ny * dy + hit_nz * dz)
                        if grazing > 0.0:
                            lum += 0.28 * rim_k * (grazing * grazing)

                        if is_interior:
                            hit_lum = clamp01(lum)
                        else:
                            fog_amt = 1.0 - exp(-best_t * 0.0110)
                            hit_lum = clamp01(lum * (1.0 - fog_amt) + 0.095 * fog_amt)
                        wrote_z = True

                if hit_lum < 0.0 and idx_cell not in cell_z and dy < -1e-5:
                    ts = (shadow_y - oy) / dy
                    if 0.0 < ts < bg_z + 0.45 and abs(ts - bg_z) < 0.65:
                        sx_p = ox + ts * dx - actor.x
                        sz_p = oz + ts * dz - actor.z
                        d2 = (sx_p * sx_p + sz_p * sz_p) * shadow_inv_r2
                        if d2 < 1.0:
                            att = 1.0 - shadow_strength * ((1.0 - d2) ** 1.5)
                            bg_lum = world_lum[idx_cell] / 255.0
                            hit_lum = clamp01(bg_lum * att)

                if hit_lum >= 0.0:
                    if row_buf is None:
                        row_buf = list(base_lines[r])
                        dirty_rows[r] = row_buf
                    if wrote_z:
                        cell_z[idx_cell] = best_t
                    ci = int(hit_lum * ramp_max + 0.5)
                    if ci < 0:
                        ci = 0
                    elif ci > ramp_max:
                        ci = ramp_max
                    row_buf[c] = ramp[ci]

    # 2. Tegn 10x Kjempe-sverd og 360-graders virvel-hoggbuer med TIGHT per-primitiv 2D-boks!
    for wplayer in whirling_players:
        mega_items = _build_mega_whirl_items(wplayer, ox, oy, oz)
        for sample_pts, prim in mega_items:
            r_min = rows
            r_max = -1
            c_min = cols
            c_max = -1
            for sx_p, sy_p, sz_p, srad in sample_pts:
                pr = project_point_to_grid(sx_p, sy_p, sz_p, cam, rows, cols, img_aspect)
                if pr is None:
                    continue
                pc, pr_y, vz = pr
                rr = (srad / (vz * tan_y)) * half_rows + 1.5
                rc = (srad / (vz * sx_scale)) * half_cols + 1.8
                r_min = min(r_min, int(floor(pr_y - rr)))
                r_max = max(r_max, int(ceil(pr_y + rr)))
                c_min = min(c_min, int(floor(pc - rc)))
                c_max = max(c_max, int(ceil(pc + rc)))
            r_min = max(0, r_min)
            r_max = min(rows - 1, r_max)
            c_min = max(0, c_min)
            c_max = min(cols - 1, c_max)
            if r_min > r_max or c_min > c_max:
                continue

            for r in range(r_min, r_max + 1):
                row_off = r * cols
                ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
                base_dx = fx + ndc_y * ux
                base_dy = fy + ndc_y * uy
                base_dz = fz + ndc_y * uz
                row_buf = dirty_rows.get(r)

                for c in range(c_min, c_max + 1):
                    idx_cell = row_off + c
                    cur_z = cell_z.get(idx_cell, world_z[idx_cell])

                    ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
                    dx = base_dx + ndc_x * rx
                    dy = base_dy + ndc_x * ry
                    dz = base_dz + ndc_x * rz
                    inv_d = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
                    dx *= inv_d
                    dy *= inv_d
                    dz *= inv_d

                    # Kjempesverdet skjærer tvers gjennom murene (lett dybde-offset for synlighet)
                    res = _eval_packed_prim(prim, dx, dy, dz, cur_z + 1.8, sqrt)
                    if res is None:
                        continue
                    t_h, hnx, hny, hnz, alb, spk, rmk, emk = res
                    ndotl = max(0.0, hnx * moon_x + hny * moon_y + hnz * moon_z)
                    graz = max(0.0, 1.0 - abs(hnx * dx + hny * dy + hnz * dz))
                    lum = clamp01(alb * (0.28 + 0.35 * ndotl) + emk + 0.25 * rmk * graz * graz)

                    if row_buf is None:
                        row_buf = list(base_lines[r])
                        dirty_rows[r] = row_buf
                    cell_z[idx_cell] = min(cur_z, t_h)
                    ci = int(lum * ramp_max + 0.5)
                    row_buf[c] = ramp[ramp_max if ci > ramp_max else (0 if ci < 0 else ci)]

    # 3. Tegn alle 3D-partikler (stov, gnister og flygende murstein) i egne bittesmaa 2D-bokser!
    for p in all_particles:
        pr = project_point_to_grid(p.x, p.y, p.z, cam, rows, cols, img_aspect)
        if pr is None:
            continue
        pc, pr_y, vz = pr
        rr = (p.radius / (vz * tan_y)) * half_rows + 1.0
        rc = (p.radius / (vz * sx_scale)) * half_cols + 1.0
        r_min = max(0, int(floor(pr_y - rr)))
        r_max = min(rows - 1, int(ceil(pr_y + rr)))
        c_min = max(0, int(floor(pc - rc)))
        c_max = min(cols - 1, int(ceil(pc + rc)))
        if r_min > r_max or c_min > c_max:
            continue

        dpx, dpy, dpz = ox - p.x, oy - p.y, oz - p.z
        pc_c = dpx * dpx + dpy * dpy + dpz * dpz - p.radius * p.radius
        alpha = clamp01(p.life / p.max_life) * (0.95 if p.bright else 0.72)
        p_lum = 1.0 if p.bright else 0.44

        for r in range(r_min, r_max + 1):
            row_off = r * cols
            ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
            base_dx = fx + ndc_y * ux
            base_dy = fy + ndc_y * uy
            base_dz = fz + ndc_y * uz
            row_buf = dirty_rows.get(r)
            for c in range(c_min, c_max + 1):
                idx_cell = row_off + c
                cur_z = cell_z.get(idx_cell, world_z[idx_cell])
                ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
                dx = base_dx + ndc_x * rx
                dy = base_dy + ndc_x * ry
                dz = base_dz + ndc_x * rz
                inv_d = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
                dx *= inv_d
                dy *= inv_d
                dz *= inv_d

                db = dpx * dx + dpy * dy + dpz * dz
                dd = db * db - pc_c
                if dd >= 0.0:
                    dt_p = -db - sqrt(dd)
                    if 1e-4 < dt_p < cur_z:
                        bg_lum = world_lum[idx_cell] / 255.0
                        lum = clamp01(bg_lum * (1.0 - alpha) + p_lum * alpha)
                        if row_buf is None:
                            row_buf = list(base_lines[r])
                            dirty_rows[r] = row_buf
                        cell_z[idx_cell] = dt_p
                        ci = int(lum * ramp_max + 0.5)
                        row_buf[c] = ramp[ramp_max if ci > ramp_max else (0 if ci < 0 else ci)]

    return {r: "".join(buf) for r, buf in dirty_rows.items()}
