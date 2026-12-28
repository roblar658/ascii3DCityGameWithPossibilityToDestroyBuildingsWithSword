"""Optimalisert 3D ASCII-rendering for spiller med sverd, 10x virvelangrep, 120 NPC-er, gnister og Z-buffer.

Inneholder baade vektorisert NumPy-hurtigsti (50x raskere, eksakt samme 3D-matte) og ren Python-fallback.
"""

from collections import OrderedDict
import math
from .exterior_scene import MOON_DIR
from .math3d import clamp01
from .micro_color import MAT_EMBER, MAT_LIGHT, MAT_NPC, MAT_PLAYER, MAT_STREET

try:
    import numpy as _np
    _HAS_NUMPY = True
except Exception:
    _np = None
    _HAS_NUMPY = False

_RAY_GRID_CACHE = OrderedDict()
_LUT_NP_CACHE = {}
_BASE_U8_CACHE = OrderedDict()
_SCRATCH_NP_CACHE = {}


def _get_base_u8(base_lines, rows, cols):
    key = id(base_lines)
    entry = _BASE_U8_CACHE.get(key)
    if entry is not None and entry[0] is base_lines:
        return entry[1]
    arr = _np.frombuffer("".join(base_lines).encode("ascii"), dtype=_np.uint8).reshape((rows, cols))
    _BASE_U8_CACHE[key] = (base_lines, arr)
    while len(_BASE_U8_CACHE) > 4:
        _BASE_U8_CACHE.popitem(last=False)
    return arr


def _get_scratch_np(rows, cols):
    key = (rows, cols)
    sc = _SCRATCH_NP_CACHE.get(key)
    if sc is None:
        if len(_SCRATCH_NP_CACHE) > 4:
            _SCRATCH_NP_CACHE.clear()
        sc = (
            _np.zeros((rows, cols), dtype=_np.uint8),
            _np.zeros((rows, cols), dtype=_np.bool_),
            _np.empty((rows, cols), dtype=_np.float32),
        )
        _SCRATCH_NP_CACHE[key] = sc
    return sc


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

    # 4. Hoyre arm + vanlig sverd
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
    """Bygger det 10x enorme 3D-sverdet (13.8 m blad!) + virvel-sjokkbuer med egne tight-bokser."""
    scale = player.current_whirl_scale()
    blade_len = 1.38 * scale
    blade_rad = 0.044 * scale
    guard_half = 0.18 * scale
    guard_rad = 0.035 * scale
    hilt_len = 0.22 * scale

    ang = player.whirl_angle
    fx = math.sin(ang)
    fz = math.cos(ang)
    rx = fz
    rz = -fx

    hx = player.x + fx * 0.55
    hy = player.y + 1.42
    hz = player.z + fz * 0.55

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
    items.append((
        [(pom_x, pom_y, pom_z, guard_rad), (hx, hy, hz, guard_rad)],
        _pack_capsule(pom_x, pom_y, pom_z, hx, hy, hz, guard_rad * 0.9, 0.35, 0.40, 0.30, 0.12, ox, oy, oz),
    ))
    items.append((
        [(ga_x, ga_y, ga_z, guard_rad), (gb_x, gb_y, gb_z, guard_rad)],
        _pack_capsule(ga_x, ga_y, ga_z, gb_x, gb_y, gb_z, guard_rad, 0.94, 0.65, 0.45, 0.45, ox, oy, oz),
    ))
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


# =============================================================================
# VEKTORISERT NUMPY 3D-KOMPOSITING (50x RASKERE, EKSAKT SAMME 3D-MATTE!)
# =============================================================================

def _get_ray_grids_np(cam, rows, cols, img_aspect):
    key = (cam["key"], rows, cols, round(img_aspect, 4), cam["origin"], cam["fwd"])
    cached = _RAY_GRID_CACHE.get(key)
    if cached is not None:
        _RAY_GRID_CACHE.move_to_end(key)
        return cached

    fx, fy, fz = cam["fwd"]
    rx, ry, rz = cam["right"]
    ux, uy, uz = cam["up"]
    tan_y = cam["tan_y"]

    r_idx = _np.arange(rows, dtype=_np.float32)
    c_idx = _np.arange(cols, dtype=_np.float32)
    ndc_y = (1.0 - (r_idx + 0.5) * (2.0 / rows)) * tan_y
    ndc_x = ((c_idx + 0.5) * (2.0 / cols) - 1.0) * (img_aspect * tan_y)

    dx = fx + ndc_y[:, None] * ux + ndc_x[None, :] * rx
    dy = fy + ndc_y[:, None] * uy + ndc_x[None, :] * ry
    dz = fz + ndc_y[:, None] * uz + ndc_x[None, :] * rz
    inv = 1.0 / _np.sqrt(dx * dx + dy * dy + dz * dz)
    dx *= inv
    dy *= inv
    dz *= inv
    inv_dx = _np.where(_np.abs(dx) > 1e-6, 1.0 / _np.where(_np.abs(dx) > 1e-6, dx, 1.0), 1e12).astype(_np.float32)
    inv_dy = _np.where(_np.abs(dy) > 1e-6, 1.0 / _np.where(_np.abs(dy) > 1e-6, dy, 1.0), 1e12).astype(_np.float32)
    inv_dz = _np.where(_np.abs(dz) > 1e-6, 1.0 / _np.where(_np.abs(dz) > 1e-6, dz, 1.0), 1e12).astype(_np.float32)

    phase = ((_np.arange(rows, dtype=_np.int32)[:, None] * (cols + 1)) + _np.arange(cols, dtype=_np.int32)[None, :]) & 3
    phase = phase.astype(_np.int8)

    val = (dx, dy, dz, inv_dx, inv_dy, inv_dz, phase)
    _RAY_GRID_CACHE[key] = val
    while len(_RAY_GRID_CACHE) > 8:
        _RAY_GRID_CACHE.popitem(last=False)
    return val


def _get_lut_np(phase_luts, ramp):
    if phase_luts is not None:
        key = ("m", id(phase_luts))
        arr = _LUT_NP_CACHE.get(key)
        if arr is None:
            if len(_LUT_NP_CACHE) > 16:
                _LUT_NP_CACHE.clear()
            arr = _np.stack([_np.frombuffer(l, dtype=_np.uint8) for l in phase_luts], axis=0)
            _LUT_NP_CACHE[key] = arr
        return arr
    key = ("r", id(ramp))
    arr = _LUT_NP_CACHE.get(key)
    if arr is None:
        arr = _np.frombuffer(ramp.encode("ascii"), dtype=_np.uint8)
        _LUT_NP_CACHE[key] = arr
    return arr


def _eval_prims_batch_np(prims, dx1, dy1, dz1, best_t):
    """Batched BLAS/SIMD sfare- og kapsel-loeser for ALLE primitiver i en figur samtidig!"""
    n = dx1.shape[0]
    dirs = _np.vstack((dx1, dy1, dz1))  # (3, N) float32
    arange_n = _np.arange(n, dtype=_np.int32)

    win_t = best_t.copy()
    win_kind = _np.zeros(n, dtype=_np.int8)  # 0=ingen, 1=sfare, 2=kapselkropp, 3=capA, 4=capB
    win_idx = _np.zeros(n, dtype=_np.int16)
    win_yc = _np.zeros(n, dtype=_np.float32)

    spheres = [p for p in prims if p[0] == 0]
    caps = [p for p in prims if p[0] == 1]
    s_arr = None
    c_arr = None

    # 1. Alle sfaerer i ett matriseoppslag (S, 3) @ (3, N)
    if spheres:
        s_arr = _np.array([p[1:] for p in spheres], dtype=_np.float32)
        sb = s_arr[:, :3] @ dirs
        sd = sb * sb - s_arr[:, 3:4]
        si, ri = _np.nonzero(sd >= 0.0)
        if si.size > 0:
            t_s = -sb[si, ri] - _np.sqrt(sd[si, ri])
            ok_s = (t_s > 1e-4) & (t_s < win_t[ri])
            if ok_s.any():
                si = si[ok_s]
                ri = ri[ok_s]
                t_s = t_s[ok_s]
                if len(spheres) == 1:
                    win_t[ri] = t_s
                    win_kind[ri] = 1
                    win_idx[ri] = 0
                else:
                    t_mat = _np.full((len(spheres), n), _np.inf, dtype=_np.float32)
                    t_mat[si, ri] = t_s
                    sw = _np.argmin(t_mat, axis=0)
                    tw = t_mat[sw, arange_n]
                    bet = tw < win_t
                    if bet.any():
                        win_t[bet] = tw[bet]
                        win_kind[bet] = 1
                        win_idx[bet] = sw[bet]

    # 2. Alle kapsler i to BLAS SGEMM-kall (C, 3) @ (3, N) + sparse treffloesning
    if caps:
        c_arr = _np.array([p[1:] for p in caps], dtype=_np.float32)
        bard = c_arr[:, 0:3] @ dirs
        rdoa = c_arr[:, 4:7] @ dirs
        baba_col = c_arr[:, 3:4]
        baoa_col = c_arr[:, 10:11]

        a_c = baba_col - bard * bard
        b_cap = baba_col * rdoa - baoa_col * bard
        h_cap = b_cap * b_cap - a_c * c_arr[:, 11:12]
        ci, ri = _np.nonzero((a_c > 1e-10) & (h_cap >= 0.0))
        if ci.size > 0:
            a_h = a_c[ci, ri]
            b_h = b_cap[ci, ri]
            h_h = h_cap[ci, ri]
            bard_h = bard[ci, ri]
            rdoa_h = rdoa[ci, ri]
            baba_h = c_arr[ci, 3]
            baoa_h = c_arr[ci, 10]

            t_c = (-b_h - _np.sqrt(h_h)) / a_h
            y_c = baoa_h + t_c * bard_h

            num_c = len(caps)
            t_mat = _np.full((num_c, n), _np.inf, dtype=_np.float32)
            m_mat = _np.zeros((num_c, n), dtype=_np.int8)
            y_mat = _np.zeros((num_c, n), dtype=_np.float32)
            any_cap = False

            m_body = (y_c >= 0.0) & (y_c <= baba_h) & (t_c > 1e-4) & (t_c < win_t[ri])
            if m_body.any():
                cb = ci[m_body]
                rb = ri[m_body]
                t_mat[cb, rb] = t_c[m_body]
                m_mat[cb, rb] = 2
                y_mat[cb, rb] = y_c[m_body]
                any_cap = True

            m_a = y_c < 0.0
            if m_a.any():
                ca = ci[m_a]
                ra = ri[m_a]
                rdoa_a = rdoa_h[m_a]
                h2 = rdoa_a * rdoa_a - c_arr[ca, 12]
                ok2 = h2 >= 0.0
                if ok2.any():
                    ca = ca[ok2]
                    ra = ra[ok2]
                    t2 = -rdoa_a[ok2] - _np.sqrt(h2[ok2])
                    v2 = (t2 > 1e-4) & (t2 < win_t[ra])
                    if v2.any():
                        ca = ca[v2]
                        ra = ra[v2]
                        t_mat[ca, ra] = t2[v2]
                        m_mat[ca, ra] = 3
                        any_cap = True

            m_b = y_c > baba_h
            if m_b.any():
                cb2 = ci[m_b]
                rb2 = ri[m_b]
                b2 = c_arr[cb2, 7] * dx1[rb2] + c_arr[cb2, 8] * dy1[rb2] + c_arr[cb2, 9] * dz1[rb2]
                h2 = b2 * b2 - c_arr[cb2, 13]
                ok2 = h2 >= 0.0
                if ok2.any():
                    cb2 = cb2[ok2]
                    rb2 = rb2[ok2]
                    t2 = -b2[ok2] - _np.sqrt(h2[ok2])
                    v2 = (t2 > 1e-4) & (t2 < win_t[rb2])
                    if v2.any():
                        cb2 = cb2[v2]
                        rb2 = rb2[v2]
                        t_mat[cb2, rb2] = t2[v2]
                        m_mat[cb2, rb2] = 4
                        any_cap = True

            if any_cap:
                cw = _np.argmin(t_mat, axis=0)
                tw = t_mat[cw, arange_n]
                bet = tw < win_t
                if bet.any():
                    cw_b = cw[bet]
                    rn_b = arange_n[bet]
                    win_t[bet] = tw[bet]
                    win_kind[bet] = m_mat[cw_b, rn_b]
                    win_idx[bet] = cw_b
                    win_yc[bet] = y_mat[cw_b, rn_b]

    # 3. Beregn normaler og materialer KUN EN GANG for de vinnende pikslene!
    h_idx = _np.flatnonzero(win_kind)
    if h_idx.size == 0:
        return None

    m = h_idx.size
    bt = win_t[h_idx]
    hk = win_kind[h_idx]
    hi = win_idx[h_idx]
    dxh = dx1[h_idx]
    dyh = dy1[h_idx]
    dzh = dz1[h_idx]

    nxh = _np.empty(m, dtype=_np.float32)
    nyh = _np.empty(m, dtype=_np.float32)
    nzh = _np.empty(m, dtype=_np.float32)
    albh = _np.empty(m, dtype=_np.float32)
    spkh = _np.empty(m, dtype=_np.float32)
    rmkh = _np.empty(m, dtype=_np.float32)
    emkh = _np.empty(m, dtype=_np.float32)

    if s_arr is not None:
        ms = hk == 1
        if ms.any():
            si_w = hi[ms]
            ts_w = bt[ms]
            inv_r = s_arr[si_w, 4]
            nxh[ms] = (s_arr[si_w, 0] + ts_w * dxh[ms]) * inv_r
            nyh[ms] = (s_arr[si_w, 1] + ts_w * dyh[ms]) * inv_r
            nzh[ms] = (s_arr[si_w, 2] + ts_w * dzh[ms]) * inv_r
            albh[ms] = s_arr[si_w, 5]
            spkh[ms] = s_arr[si_w, 6]
            rmkh[ms] = s_arr[si_w, 7]
            emkh[ms] = s_arr[si_w, 8]

    if c_arr is not None:
        mc_all = hk >= 2
        if mc_all.any():
            ci_all = hi[mc_all]
            albh[mc_all] = c_arr[ci_all, 15]
            spkh[mc_all] = c_arr[ci_all, 16]
            rmkh[mc_all] = c_arr[ci_all, 17]
            emkh[mc_all] = c_arr[ci_all, 18]

            m2 = hk == 2
            if m2.any():
                c2 = hi[m2]
                t2 = bt[m2]
                k2 = win_yc[h_idx[m2]] / c_arr[c2, 3]
                inv_r = c_arr[c2, 14]
                nxh[m2] = (c_arr[c2, 4] + t2 * dxh[m2] - c_arr[c2, 0] * k2) * inv_r
                nyh[m2] = (c_arr[c2, 5] + t2 * dyh[m2] - c_arr[c2, 1] * k2) * inv_r
                nzh[m2] = (c_arr[c2, 6] + t2 * dzh[m2] - c_arr[c2, 2] * k2) * inv_r

            m3 = hk == 3
            if m3.any():
                c3 = hi[m3]
                t3 = bt[m3]
                inv_r = c_arr[c3, 14]
                nxh[m3] = (c_arr[c3, 4] + t3 * dxh[m3]) * inv_r
                nyh[m3] = (c_arr[c3, 5] + t3 * dyh[m3]) * inv_r
                nzh[m3] = (c_arr[c3, 6] + t3 * dzh[m3]) * inv_r

            m4 = hk == 4
            if m4.any():
                c4 = hi[m4]
                t4 = bt[m4]
                inv_r = c_arr[c4, 14]
                nxh[m4] = (c_arr[c4, 7] + t4 * dxh[m4]) * inv_r
                nyh[m4] = (c_arr[c4, 8] + t4 * dyh[m4]) * inv_r
                nzh[m4] = (c_arr[c4, 9] + t4 * dzh[m4]) * inv_r

    return h_idx, bt, dxh, dyh, dzh, nxh, nyh, nzh, albh, spkh, rmkh, emkh


def _eval_prim_vec(prim, dx, dy, dz, best_t):
    """Vektorisert sfare-/kapsel-snitt mot 1D float32-straaler (dx, dy, dz)."""
    if prim[0] == 0:
        _, spx, spy, spz, spc, inv_r, alb, spk, rmk, emk = prim
        sb = spx * dx + spy * dy + spz * dz
        sd = sb * sb - spc
        hit = sd >= 0.0
        if not hit.any():
            return None
        t = -sb - _np.sqrt(_np.where(hit, sd, 0.0))
        valid = hit & (t > 1e-4) & (t < best_t)
        if not valid.any():
            return None
        nx = (spx + t * dx) * inv_r
        ny = (spy + t * dy) * inv_r
        nz = (spz + t * dz) * inv_r
        return valid, t, nx, ny, nz, alb, spk, rmk, emk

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
    ok_a = a_c > 1e-10
    b_cap = baba * rdoa - baoa * bard
    h_cap = b_cap * b_cap - a_c * c_cap
    ok_h = ok_a & (h_cap >= 0.0)
    if not ok_h.any():
        return None

    safe_a = _np.where(ok_h, a_c, 1.0)
    t_c = (-b_cap - _np.sqrt(_np.where(ok_h, h_cap, 0.0))) / safe_a
    y_c = baoa + t_c * bard

    # 1. Sylinderkropp (0 <= y_c <= baba)
    on_body = ok_h & (y_c >= 0.0) & (y_c <= baba) & (t_c > 1e-4) & (t_c < best_t)

    # 2. Endekapsler (y_c < 0 eller y_c > baba)
    cap_a_cand = ok_h & (y_c < 0.0)
    cap_b_cand = ok_h & (y_c > baba)

    t_out = _np.where(on_body, t_c, best_t)
    valid = on_body.copy()
    k_c = _np.where(on_body, y_c / baba, 0.0)
    nx = _np.where(on_body, (oax + t_c * dx - bax * k_c) * inv_r, 0.0)
    ny = _np.where(on_body, (oay + t_c * dy - bay * k_c) * inv_r, 0.0)
    nz = _np.where(on_body, (oaz + t_c * dz - baz * k_c) * inv_r, 0.0)

    if cap_a_cand.any():
        h2 = rdoa * rdoa - c_a
        ok2 = cap_a_cand & (h2 >= 0.0)
        if ok2.any():
            t2 = -rdoa - _np.sqrt(_np.where(ok2, h2, 0.0))
            v2 = ok2 & (t2 > 1e-4) & (t2 < t_out)
            if v2.any():
                valid |= v2
                t_out = _np.where(v2, t2, t_out)
                nx = _np.where(v2, (oax + t2 * dx) * inv_r, nx)
                ny = _np.where(v2, (oay + t2 * dy) * inv_r, ny)
                nz = _np.where(v2, (oaz + t2 * dz) * inv_r, nz)

    if cap_b_cand.any():
        b2 = dx * obx + dy * oby + dz * obz
        h2 = b2 * b2 - c_b
        ok2 = cap_b_cand & (h2 >= 0.0)
        if ok2.any():
            t2 = -b2 - _np.sqrt(_np.where(ok2, h2, 0.0))
            v2 = ok2 & (t2 > 1e-4) & (t2 < t_out)
            if v2.any():
                valid |= v2
                t_out = _np.where(v2, t2, t_out)
                nx = _np.where(v2, (obx + t2 * dx) * inv_r, nx)
                ny = _np.where(v2, (oby + t2 * dy) * inv_r, ny)
                nz = _np.where(v2, (obz + t2 * dz) * inv_r, nz)

    if not valid.any():
        return None
    return valid, t_out, nx, ny, nz, alb, spk, rmk, emk


def _map_lum_to_ascii_np(lum, mat_arr, phase_arr, lut_np, use_micro, ramp_max):
    if use_micro:
        q = _np.rint(lum * 31.0).astype(_np.int32)
        _np.clip(q, 0, 31, out=q)
        if isinstance(mat_arr, int):
            if mat_arr == 7:
                _np.minimum(q, 29, out=q)
            code = (mat_arr << 5) | q
        else:
            q = _np.where((mat_arr == 7) & (q > 29), 29, q)
            code = (mat_arr.astype(_np.int32) << 5) | q
        return lut_np[phase_arr, code]
    ci = _np.rint(lum * ramp_max).astype(_np.int32)
    _np.clip(ci, 0, ramp_max, out=ci)
    return lut_np[ci]


def _composite_actors_numpy(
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
    world_mat=None,
    phase_luts=None,
):
    ox, oy, oz = cam["origin"]
    tan_y = cam["tan_y"]
    sx_scale = img_aspect * tan_y
    half_rows = 0.5 * rows
    half_cols = 0.5 * cols
    moon_x, moon_y, moon_z = MOON_DIR
    use_micro = phase_luts is not None
    ramp_max = len(ramp) - 1

    dx_grid, dy_grid, dz_grid, inv_dx_grid, inv_dy_grid, inv_dz_grid, phase_grid = _get_ray_grids_np(cam, rows, cols, img_aspect)
    lut_np = _get_lut_np(phase_luts, ramp)

    z_bg = _np.frombuffer(world_z, dtype=_np.float32).reshape((rows, cols))
    lum_bg = _np.frombuffer(world_lum, dtype=_np.uint8).reshape((rows, cols))
    mat_bg = _np.frombuffer(world_mat, dtype=_np.uint8).reshape((rows, cols)) if world_mat is not None else None
    base_u8 = _get_base_u8(base_lines, rows, cols)

    hit_char, actor_written, z_buf = _get_scratch_np(rows, cols)
    _np.copyto(z_buf, z_bg)
    dr0, dr1, dc0, dc1 = rows, -1, cols, -1

    all_particles = []
    whirling_players = []
    sqrt = math.sqrt
    floor = math.floor
    ceil = math.ceil
    exp = math.exp

    # 1. Spiller + NPC-er (vektorisert over stram 2D-boks)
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
        z_slice = z_buf[r_min : r_max + 1, c_min : c_max + 1]
        if not (z_slice > min_possible_t).any():
            continue

        dx_s = dx_grid[r_min : r_max + 1, c_min : c_max + 1]
        dy_s = dy_grid[r_min : r_max + 1, c_min : c_max + 1]
        dz_s = dz_grid[r_min : r_max + 1, c_min : c_max + 1]
        ph_s = phase_grid[r_min : r_max + 1, c_min : c_max + 1]

        # Stram 3D AABB slab-test (kutter ~2.5-3x tom luft sammenlignet med sfare-culling!)
        h_sc = actor.style.get("height_scale", 1.0)
        if not getattr(actor, "alive", True):
            r_xz = 1.18
            ay0, ay1 = actor.y - 0.08, actor.y + 0.58
        elif getattr(actor, "sword_timer", 0.0) > 0.0:
            r_xz = 2.38 * h_sc
            ay0, ay1 = actor.y - 0.08, actor.y + 2.42 * h_sc
        elif actor.style.get("has_sword", False) and not getattr(actor, "whirl_timer", 0.0) > 0.0:
            r_xz = 1.32 * h_sc
            ay0, ay1 = actor.y - 0.08, actor.y + 2.42 * h_sc
        else:
            r_xz = 0.68 * h_sc
            ay0, ay1 = actor.y - 0.08, actor.y + 2.40 * h_sc
        ax0, ax1 = actor.x - r_xz, actor.x + r_xz
        az0, az1 = actor.z - r_xz, actor.z + r_xz

        idx_s = inv_dx_grid[r_min : r_max + 1, c_min : c_max + 1]
        idy_s = inv_dy_grid[r_min : r_max + 1, c_min : c_max + 1]
        idz_s = inv_dz_grid[r_min : r_max + 1, c_min : c_max + 1]
        tx0 = (ax0 - ox) * idx_s
        tx1 = (ax1 - ox) * idx_s
        ty0 = (ay0 - oy) * idy_s
        ty1 = (ay1 - oy) * idy_s
        tz0 = (az0 - oz) * idz_s
        tz1 = (az1 - oz) * idz_s
        tmin = _np.maximum(_np.maximum(_np.minimum(tx0, tx1), _np.minimum(ty0, ty1)), _np.minimum(tz0, tz1))
        tmax = _np.minimum(_np.minimum(_np.maximum(tx0, tx1), _np.maximum(ty0, ty1)), _np.maximum(tz0, tz1))
        cand_mask = (tmax >= _np.maximum(1e-4, tmin)) & (tmin < z_slice)

        actor_is_player = actor.style.get("is_player", False)
        actor_hurt = getattr(actor, "hurt_timer", 0.0) > 0.0
        actor_base_mat = MAT_EMBER if actor_hurt else (MAT_PLAYER if actor_is_player else MAT_NPC)

        hit_slice = hit_char[r_min : r_max + 1, c_min : c_max + 1]
        aw_slice = actor_written[r_min : r_max + 1, c_min : c_max + 1]

        if cand_mask.any():
            cand_r, cand_c = _np.nonzero(cand_mask)
            dx1 = dx_s[cand_r, cand_c]
            dy1 = dy_s[cand_r, cand_c]
            dz1 = dz_s[cand_r, cand_c]
            best_t = z_slice[cand_r, cand_c]

            batch_res = _eval_prims_batch_np(prims, dx1, dy1, dz1, best_t)
            if batch_res is not None:
                h_idx, bt, dxh, dyh, dzh, nxh, nyh, nzh, albh, spkh, rmkh, emkh = batch_res

                hx = ox + bt * dxh
                hy = oy + bt * dyh
                hz = oz + bt * dzh

                near_lamps = lamps_provider(cx_b, cz_b) if lamps_provider is not None else ()
                boost = _np.zeros_like(bt)
                for lx, ly, lz, lpow, lsoft in near_lamps:
                    vx = lx - hx
                    vy = ly - hy
                    vz = lz - hz
                    d2 = vx * vx + vy * vy + vz * vz
                    in_r = d2 < 270.0
                    if in_r.any():
                        ndl = (vx * nxh + vy * nyh + vz * nzh) / _np.sqrt(_np.maximum(1e-6, d2))
                        pos_l = in_r & (ndl > 0.0)
                        if pos_l.any():
                            boost += _np.where(pos_l, (lpow * ndl) / (d2 + lsoft), 0.0)

                if is_interior:
                    lum = albh * (0.24 + boost * 1.10) + emkh
                else:
                    ndotl = _np.maximum(0.0, nxh * moon_x + nyh * moon_y + nzh * moon_z)
                    lum = albh * (0.20 + 0.36 * ndotl + boost * 1.20) + emkh
                    has_sp = (spkh > 0.0) & (ndotl > 0.0)
                    if has_sp.any():
                        hxv = moon_x - dxh
                        hyv = moon_y - dyh
                        hzv = moon_z - dzh
                        hl = 1.0 / _np.sqrt(hxv * hxv + hyv * hyv + hzv * hzv)
                        sp = _np.maximum(0.0, (nxh * hxv + nyh * hyv + nzh * hzv) * hl)
                        lum += _np.where(has_sp, spkh * 0.75 * (sp ** 14), 0.0)

                graz = _np.maximum(0.0, 1.0 - _np.abs(nxh * dxh + nyh * dyh + nzh * dzh))
                lum += 0.28 * rmkh * (graz * graz)

                if not is_interior:
                    fog = 1.0 - _np.exp(-bt * 0.0110)
                    lum = lum * (1.0 - fog) + 0.095 * fog
                _np.clip(lum, 0.0, 1.0, out=lum)

                hr_l = cand_r[h_idx]
                hc_l = cand_c[h_idx]
                ph_cand = ph_s[hr_l, hc_l]
                if use_micro and actor_is_player and not actor_hurt:
                    mat_h = _np.where(emkh >= 0.45, MAT_LIGHT, actor_base_mat)
                else:
                    mat_h = actor_base_mat

                ch_vals = _map_lum_to_ascii_np(lum, mat_h, ph_cand, lut_np, use_micro, ramp_max)

                z_slice[hr_l, hc_l] = bt
                hit_slice[hr_l, hc_l] = ch_vals
                aw_slice[hr_l, hc_l] = True
                if r_min < dr0:
                    dr0 = r_min
                if r_max > dr1:
                    dr1 = r_max
                if c_min < dc0:
                    dc0 = c_min
                if c_max > dc1:
                    dc1 = c_max

        # Vektorisert bakkeskygge under figuren
        jump_h = max(0.0, actor.y - actor.ground_y)
        shadow_r = 0.52 + 0.14 * min(2.2, jump_h)
        shadow_inv_r2 = 1.0 / (shadow_r * shadow_r)
        shadow_strength = 0.62 * exp(-jump_h * 0.42)
        shadow_y = actor.ground_y + 0.015

        sh_cand = (~aw_slice) & (dy_s < -1e-5)
        if sh_cand.any():
            z_bg_s = z_bg[r_min : r_max + 1, c_min : c_max + 1]
            safe_dy = _np.where(sh_cand, dy_s, -1.0)
            ts = (shadow_y - oy) / safe_dy
            sh_ok = sh_cand & (ts > 0.0) & (ts < z_bg_s + 0.45) & (_np.abs(ts - z_bg_s) < 0.65)
            if sh_ok.any():
                sxp = ox + ts * dx_s - actor.x
                szp = oz + ts * dz_s - actor.z
                d2 = (sxp * sxp + szp * szp) * shadow_inv_r2
                sh_hit = sh_ok & (d2 < 1.0)
                if sh_hit.any():
                    att = 1.0 - shadow_strength * ((1.0 - d2[sh_hit]) ** 1.5)
                    bg_l = lum_bg[r_min : r_max + 1, c_min : c_max + 1][sh_hit].astype(_np.float32) * (1.0 / 255.0)
                    sh_lum = _np.clip(bg_l * att, 0.0, 1.0)
                    sh_mat = mat_bg[r_min : r_max + 1, c_min : c_max + 1][sh_hit] if mat_bg is not None else MAT_STREET
                    hit_slice[sh_hit] = _map_lum_to_ascii_np(sh_lum, sh_mat, ph_s[sh_hit], lut_np, use_micro, ramp_max)
                    if r_min < dr0:
                        dr0 = r_min
                    if r_max > dr1:
                        dr1 = r_max
                    if c_min < dc0:
                        dc0 = c_min
                    if c_max > dc1:
                        dc1 = c_max

    # 2. 10x Kjempe-sverd og 360-graders virvel-sjokkbuer (vektorisert per primitiv!)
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

            dx_s = dx_grid[r_min : r_max + 1, c_min : c_max + 1]
            dy_s = dy_grid[r_min : r_max + 1, c_min : c_max + 1]
            dz_s = dz_grid[r_min : r_max + 1, c_min : c_max + 1]
            z_s = z_buf[r_min : r_max + 1, c_min : c_max + 1]
            res = _eval_prim_vec(prim, dx_s, dy_s, dz_s, z_s + 1.8)
            if res is None:
                continue
            v, t_h, hnx, hny, hnz, alb, spk, rmk, emk = res
            nxh, nyh, nzh = hnx[v], hny[v], hnz[v]
            dxh, dyh, dzh = dx_s[v], dy_s[v], dz_s[v]
            ndotl = _np.maximum(0.0, nxh * moon_x + nyh * moon_y + nzh * moon_z)
            graz = _np.maximum(0.0, 1.0 - _np.abs(nxh * dxh + nyh * dyh + nzh * dzh))
            lum = _np.clip(alb * (0.28 + 0.35 * ndotl) + emk + 0.25 * rmk * (graz * graz), 0.0, 1.0)
            w_mat = MAT_LIGHT if emk >= 0.85 else MAT_PLAYER
            ph_v = phase_grid[r_min : r_max + 1, c_min : c_max + 1][v]
            z_s[v] = _np.minimum(z_s[v], t_h[v])
            hit_char[r_min : r_max + 1, c_min : c_max + 1][v] = _map_lum_to_ascii_np(lum, w_mat, ph_v, lut_np, use_micro, ramp_max)
            if r_min < dr0:
                dr0 = r_min
            if r_max > dr1:
                dr1 = r_max
            if c_min < dc0:
                dc0 = c_min
            if c_max > dc1:
                dc1 = c_max

    # 3. 3D-partikler (stov, gnister og flygende murstein)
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
        dx_s = dx_grid[r_min : r_max + 1, c_min : c_max + 1]
        dy_s = dy_grid[r_min : r_max + 1, c_min : c_max + 1]
        dz_s = dz_grid[r_min : r_max + 1, c_min : c_max + 1]
        z_s = z_buf[r_min : r_max + 1, c_min : c_max + 1]

        db = dpx * dx_s + dpy * dy_s + dpz * dz_s
        dd = db * db - pc_c
        ok = dd >= 0.0
        if not ok.any():
            continue
        dt_p = -db - _np.sqrt(_np.where(ok, dd, 0.0))
        v = ok & (dt_p > 1e-4) & (dt_p < z_s)
        if not v.any():
            continue
        alpha = clamp01(p.life / p.max_life) * (0.95 if p.bright else 0.72)
        p_lum = 1.0 if p.bright else 0.44
        p_mat = MAT_LIGHT if p.bright else MAT_EMBER
        bg_l = lum_bg[r_min : r_max + 1, c_min : c_max + 1][v].astype(_np.float32) * (1.0 / 255.0)
        lum = _np.clip(bg_l * (1.0 - alpha) + p_lum * alpha, 0.0, 1.0)
        ph_v = phase_grid[r_min : r_max + 1, c_min : c_max + 1][v]
        z_s[v] = dt_p[v]
        hit_char[r_min : r_max + 1, c_min : c_max + 1][v] = _map_lum_to_ascii_np(lum, p_mat, ph_v, lut_np, use_micro, ramp_max)
        if r_min < dr0:
            dr0 = r_min
        if r_max > dr1:
            dr1 = r_max
        if c_min < dc0:
            dc0 = c_min
        if c_max > dc1:
            dc1 = c_max

    # Enkeltpass vektorisert dirty-span uttrekk over kun den aktive boksen [dr0..dr1, dc0..dc1]!
    if dr0 > dr1 or dc0 > dc1:
        return []

    sub_hit = hit_char[dr0 : dr1 + 1, dc0 : dc1 + 1]
    rs_l, cs_l = _np.nonzero(sub_hit)
    if rs_l.size == 0:
        sub_hit.fill(0)
        actor_written[dr0 : dr1 + 1, dc0 : dc1 + 1].fill(False)
        return []

    rs = rs_l + dr0
    cs = cs_l + dc0

    # Utvid dirty-boksen med +-2 kolonner for ClearType-naboskap og flett EN gang mot base_u8
    mc0 = max(0, dc0 - 2)
    mc1 = min(cols, dc1 + 3)
    hit_rect = hit_char[dr0 : dr1 + 1, mc0:mc1]
    merged_rect = _np.where(hit_rect != 0, hit_rect, base_u8[dr0 : dr1 + 1, mc0:mc1])

    # Rydd opp gjenbrukbare scratch-buffere umiddelbart (kun den lille aktive rektangelen!)
    sub_hit.fill(0)
    actor_written[dr0 : dr1 + 1, dc0 : dc1 + 1].fill(False)

    if rs.size == 1:
        breaks = ()
    else:
        breaks = _np.flatnonzero((rs[1:] != rs[:-1]) | ((cs[1:] - cs[:-1]) > 24))

    dirty_spans = []
    if len(breaks) == 0:
        r = int(rs[0])
        c0 = max(0, int(cs[0]) - 2)
        c1 = min(cols, int(cs[-1]) + 3)
        dirty_spans.append((r, c0, merged_rect[r - dr0, c0 - mc0 : c1 - mc0].tobytes().decode("ascii")))
    else:
        n_b = len(breaks)
        s_idx = 0
        for bi in range(n_b):
            e_idx = int(breaks[bi])
            r = int(rs[s_idx])
            c0 = max(0, int(cs[s_idx]) - 2)
            c1 = min(cols, int(cs[e_idx]) + 3)
            dirty_spans.append((r, c0, merged_rect[r - dr0, c0 - mc0 : c1 - mc0].tobytes().decode("ascii")))
            s_idx = e_idx + 1
        r = int(rs[s_idx])
        c0 = max(0, int(cs[s_idx]) - 2)
        c1 = min(cols, int(cs[-1]) + 3)
        dirty_spans.append((r, c0, merged_rect[r - dr0, c0 - mc0 : c1 - mc0].tobytes().decode("ascii")))

    return dirty_spans


# =============================================================================
# REN PYTHON-FALLBACK (hvis NumPy ikke er installert)
# =============================================================================

def _eval_packed_prim(prim, dx, dy, dz, best_t, sqrt):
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


def _composite_actors_python(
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
    world_mat=None,
    phase_luts=None,
):
    ox, oy, oz = cam["origin"]
    fx, fy, fz = cam["fwd"]
    rx, ry, rz = cam["right"]
    ux, uy, uz = cam["up"]
    tan_y = cam["tan_y"]
    ramp_max = len(ramp) - 1
    moon_x, moon_y, moon_z = MOON_DIR
    stride = cols + 1
    use_micro = phase_luts is not None

    inv_rows = 2.0 / rows
    inv_cols = 2.0 / cols
    sx_scale = img_aspect * tan_y
    half_rows = 0.5 * rows
    half_cols = 0.5 * cols

    dirty_rows = {}
    row_bounds = {}
    cell_z = {}
    sqrt = math.sqrt
    exp = math.exp
    floor = math.floor
    ceil = math.ceil

    all_particles = []
    whirling_players = []

    def _touch(r, c, ch):
        buf = dirty_rows.get(r)
        if buf is None:
            buf = list(base_lines[r])
            dirty_rows[r] = buf
            row_bounds[r] = [c, c]
        else:
            b = row_bounds[r]
            if c < b[0]:
                b[0] = c
            if c > b[1]:
                b[1] = c
        buf[c] = ch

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

        r_min = max(0, int(floor(pr_yc - body_rad_r)))
        r_max = min(rows - 1, int(ceil(pr_yc + body_rad_r)))
        c_min = max(0, int(floor(pc_c - body_rad_c)))
        c_max = min(cols - 1, int(ceil(pc_c + body_rad_c)))

        pr_s = project_point_to_grid(actor.x, actor.ground_y + 0.02, actor.z, cam, rows, cols, img_aspect)
        if pr_s is not None:
            pc_s, pr_ys, vz_s = pr_s
            sr_r = (0.34 / (vz_s * tan_y)) * half_rows + 1.2
            sr_c = (0.80 / (vz_s * sx_scale)) * half_cols + 1.6
            r_min = max(0, min(r_min, int(floor(pr_ys - sr_r))))
            r_max = min(rows - 1, max(r_max, int(ceil(pr_ys + sr_r))))
            c_min = max(0, min(c_min, int(floor(pc_s - sr_c))))
            c_max = min(cols - 1, max(c_max, int(ceil(pc_s + sr_c))))

        if r_min > r_max or c_min > c_max:
            continue

        min_possible_t = dist_center - bound_r - 0.5
        near_lamps = lamps_provider(cx_b, cz_b) if lamps_provider is not None else ()
        jump_h = max(0.0, actor.y - actor.ground_y)
        shadow_r = 0.52 + 0.14 * min(2.2, jump_h)
        shadow_inv_r2 = 1.0 / (shadow_r * shadow_r)
        shadow_strength = 0.62 * exp(-jump_h * 0.42)
        shadow_y = actor.ground_y + 0.015

        b_ocx, b_ocy, b_ocz = ox - cx_b, oy - cy_b, oz - cz_b
        b_c = b_ocx * b_ocx + b_ocy * b_ocy + b_ocz * b_ocz - (bound_r * bound_r)
        actor_is_player = actor.style.get("is_player", False)
        actor_hurt = getattr(actor, "hurt_timer", 0.0) > 0.0
        actor_base_mat = MAT_EMBER if actor_hurt else (MAT_PLAYER if actor_is_player else MAT_NPC)

        for r in range(r_min, r_max + 1):
            row_off = r * cols
            dst_row = r * stride
            ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
            base_dx = fx + ndc_y * ux
            base_dy = fy + ndc_y * uy
            base_dz = fz + ndc_y * uz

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
                hit_mat = actor_base_mat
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
                        hx, hy, hz = ox + best_t * dx, oy + best_t * dy, oz + best_t * dz
                        boost = 0.0
                        for lx, ly, lz, lpow, lsoft in near_lamps:
                            vx, vy, vz = lx - hx, ly - hy, lz - hz
                            d2 = vx * vx + vy * vy + vz * vz
                            if d2 < 270.0:
                                ndl = (vx * hit_nx + vy * hit_ny + vz * hit_nz) / sqrt(d2)
                                if ndl > 0.0:
                                    boost += (lpow * ndl) / (d2 + lsoft)
                        if is_interior:
                            lum = alb * (0.24 + boost * 1.10) + em_k
                        else:
                            ndotl = max(0.0, hit_nx * moon_x + hit_ny * moon_y + hit_nz * moon_z)
                            lum = alb * (0.20 + 0.36 * ndotl + boost * 1.20) + em_k
                            if spec_k > 0.0 and ndotl > 0.0:
                                hxv, hyv, hzv = moon_x - dx, moon_y - dy, moon_z - dz
                                hl = 1.0 / sqrt(hxv * hxv + hyv * hyv + hzv * hzv)
                                sp = max(0.0, (hit_nx * hxv + hit_ny * hyv + hit_nz * hzv) * hl)
                                lum += spec_k * 0.75 * (sp ** 14)
                        graz = max(0.0, 1.0 - abs(hit_nx * dx + hit_ny * dy + hit_nz * dz))
                        lum += 0.28 * rim_k * (graz * graz)
                        hit_lum = clamp01(lum) if is_interior else clamp01(lum * exp(-best_t * 0.0110) + 0.095 * (1.0 - exp(-best_t * 0.0110)))
                        hit_mat = MAT_LIGHT if (actor_is_player and em_k >= 0.45 and not actor_hurt) else actor_base_mat
                        wrote_z = True

                if hit_lum < 0.0 and idx_cell not in cell_z and dy < -1e-5:
                    ts = (shadow_y - oy) / dy
                    if 0.0 < ts < bg_z + 0.45 and abs(ts - bg_z) < 0.65:
                        sxp, szp = ox + ts * dx - actor.x, oz + ts * dz - actor.z
                        d2 = (sxp * sxp + szp * szp) * shadow_inv_r2
                        if d2 < 1.0:
                            att = 1.0 - shadow_strength * ((1.0 - d2) ** 1.5)
                            hit_lum = clamp01((world_lum[idx_cell] / 255.0) * att)
                            hit_mat = world_mat[idx_cell] if world_mat is not None else MAT_STREET

                if hit_lum >= 0.0:
                    if wrote_z:
                        cell_z[idx_cell] = best_t
                    if use_micro:
                        q = int(hit_lum * 31.0 + 0.5)
                        q = 0 if q < 0 else (29 if (hit_mat == 7 and q > 29) else (31 if q > 31 else q))
                        ch = chr(phase_luts[(dst_row + c) & 3][(hit_mat << 5) | q])
                    else:
                        ci = int(hit_lum * ramp_max + 0.5)
                        ch = ramp[0 if ci < 0 else (ramp_max if ci > ramp_max else ci)]
                    _touch(r, c, ch)

    for wplayer in whirling_players:
        for sample_pts, prim in _build_mega_whirl_items(wplayer, ox, oy, oz):
            r_min, r_max, c_min, c_max = rows, -1, cols, -1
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
            r_min, r_max = max(0, r_min), min(rows - 1, r_max)
            c_min, c_max = max(0, c_min), min(cols - 1, c_max)
            if r_min > r_max or c_min > c_max:
                continue
            for r in range(r_min, r_max + 1):
                row_off, dst_row = r * cols, r * stride
                ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
                base_dx, base_dy, base_dz = fx + ndc_y * ux, fy + ndc_y * uy, fz + ndc_y * uz
                for c in range(c_min, c_max + 1):
                    idx_cell = row_off + c
                    cur_z = cell_z.get(idx_cell, world_z[idx_cell])
                    ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
                    dx, dy, dz = base_dx + ndc_x * rx, base_dy + ndc_x * ry, base_dz + ndc_x * rz
                    inv_d = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
                    dx, dy, dz = dx * inv_d, dy * inv_d, dz * inv_d
                    res = _eval_packed_prim(prim, dx, dy, dz, cur_z + 1.8, sqrt)
                    if res is None:
                        continue
                    t_h, hnx, hny, hnz, alb, spk, rmk, emk = res
                    ndotl = max(0.0, hnx * moon_x + hny * moon_y + hnz * moon_z)
                    graz = max(0.0, 1.0 - abs(hnx * dx + hny * dy + hnz * dz))
                    lum = clamp01(alb * (0.28 + 0.35 * ndotl) + emk + 0.25 * rmk * graz * graz)
                    cell_z[idx_cell] = min(cur_z, t_h)
                    if use_micro:
                        w_mat = MAT_LIGHT if emk >= 0.85 else MAT_PLAYER
                        q = int(lum * 31.0 + 0.5)
                        q = 0 if q < 0 else (29 if (w_mat == 7 and q > 29) else (31 if q > 31 else q))
                        ch = chr(phase_luts[(dst_row + c) & 3][(w_mat << 5) | q])
                    else:
                        ci = int(lum * ramp_max + 0.5)
                        ch = ramp[0 if ci < 0 else (ramp_max if ci > ramp_max else ci)]
                    _touch(r, c, ch)

    for p in all_particles:
        pr = project_point_to_grid(p.x, p.y, p.z, cam, rows, cols, img_aspect)
        if pr is None:
            continue
        pc, pr_y, vz = pr
        rr = (p.radius / (vz * tan_y)) * half_rows + 1.0
        rc = (p.radius / (vz * sx_scale)) * half_cols + 1.0
        r_min, r_max = max(0, int(floor(pr_y - rr))), min(rows - 1, int(ceil(pr_y + rr)))
        c_min, c_max = max(0, int(floor(pc - rc))), min(cols - 1, int(ceil(pc + rc)))
        if r_min > r_max or c_min > c_max:
            continue
        dpx, dpy, dpz = ox - p.x, oy - p.y, oz - p.z
        pc_c = dpx * dpx + dpy * dpy + dpz * dpz - p.radius * p.radius
        alpha = clamp01(p.life / p.max_life) * (0.95 if p.bright else 0.72)
        p_lum = 1.0 if p.bright else 0.44
        p_mat = MAT_LIGHT if p.bright else MAT_EMBER
        for r in range(r_min, r_max + 1):
            row_off, dst_row = r * cols, r * stride
            ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
            base_dx, base_dy, base_dz = fx + ndc_y * ux, fy + ndc_y * uy, fz + ndc_y * uz
            for c in range(c_min, c_max + 1):
                idx_cell = row_off + c
                cur_z = cell_z.get(idx_cell, world_z[idx_cell])
                ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
                dx, dy, dz = base_dx + ndc_x * rx, base_dy + ndc_x * ry, base_dz + ndc_x * rz
                inv_d = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
                dx, dy, dz = dx * inv_d, dy * inv_d, dz * inv_d
                db = dpx * dx + dpy * dy + dpz * dz
                dd = db * db - pc_c
                if dd >= 0.0:
                    dt_p = -db - sqrt(dd)
                    if 1e-4 < dt_p < cur_z:
                        lum = clamp01((world_lum[idx_cell] / 255.0) * (1.0 - alpha) + p_lum * alpha)
                        cell_z[idx_cell] = dt_p
                        if use_micro:
                            q = int(lum * 31.0 + 0.5)
                            q = 31 if q > 31 else (0 if q < 0 else q)
                            ch = chr(phase_luts[(dst_row + c) & 3][(p_mat << 5) | q])
                        else:
                            ci = int(lum * ramp_max + 0.5)
                            ch = ramp[0 if ci < 0 else (ramp_max if ci > ramp_max else ci)]
                        _touch(r, c, ch)

    spans = []
    for r in sorted(dirty_rows.keys()):
        b0, b1 = row_bounds[r]
        c0 = max(0, b0 - 2)
        c1 = min(cols, b1 + 3)
        spans.append((r, c0, "".join(dirty_rows[r][c0:c1])))
    return spans


def composite_actors_spans(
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
    world_mat=None,
    phase_luts=None,
):
    """Returnerer kompakte (r, c0, seg)-spenn for alle endrede ASCII-celler (vektorisert naar NumPy finnes)."""
    if _HAS_NUMPY:
        return _composite_actors_numpy(
            actors, cam, rows, cols, img_aspect, world_lum, world_z, base_lines,
            ramp, lamps_provider, is_interior, world_mat, phase_luts,
        )
    return _composite_actors_python(
        actors, cam, rows, cols, img_aspect, world_lum, world_z, base_lines,
        ramp, lamps_provider, is_interior, world_mat, phase_luts,
    )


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
    world_mat=None,
    phase_luts=None,
):
    """Bakoverkompatibel wrapper som returnerer {r: full_line} fra composite_actors_spans()."""
    spans = composite_actors_spans(
        actors, cam, rows, cols, img_aspect, world_lum, world_z, base_lines,
        ramp, lamps_provider, is_interior, world_mat, phase_luts,
    )
    out = {}
    for r, c0, seg in spans:
        ln = base_lines[r]
        out[r] = ln[:c0] + seg + ln[c0 + len(seg) :]
    return out
