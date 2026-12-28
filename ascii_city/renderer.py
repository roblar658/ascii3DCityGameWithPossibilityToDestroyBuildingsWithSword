"""Multikjerne 3D-raytracing-motor og zlib-cache med material-ID og stotte for ruiner og GDI Mikro-Farge."""

from array import array
from concurrent.futures import ProcessPoolExecutor
import hashlib
import math
import os
import struct
import zlib

try:
    import numpy as _np
except Exception:
    _np = None

from .city_gen import CityGrid
from .exterior_scene import ExteriorCityRaytracer
from .interior_scene import InteriorRoomScene
from .math3d import RAMP, RAMP_MAX

CACHE_MAGIC = b"AWMC"
CACHE_VERSION = 3
_LUM_TO_ASCII_TABLE = bytes(ord(RAMP[int((i / 255.0) * RAMP_MAX + 0.5)]) for i in range(256))

_WORKER_CITY = None
_WORKER_SEED = None
_WORKER_EXT = None


def _get_worker_exterior(city_seed, demolished_coords=()):
    global _WORKER_CITY, _WORKER_SEED, _WORKER_EXT
    if _WORKER_CITY is None or _WORKER_SEED != city_seed:
        _WORKER_CITY = CityGrid(seed=city_seed)
        _WORKER_SEED = city_seed
        _WORKER_EXT = ExteriorCityRaytracer(_WORKER_CITY)
    _WORKER_CITY.apply_demolished_set(demolished_coords)
    return _WORKER_EXT, _WORKER_CITY


def demolished_sig(demolished_coords):
    """Kort deterministisk hash for settet av raserte bygninger i kamerautsnittet."""
    if not demolished_coords:
        return "0"
    raw = ",".join(f"{gx}:{gz}" for gx, gz in sorted(demolished_coords)).encode("ascii")
    return hashlib.blake2b(raw, digest_size=6).hexdigest()


def render_band_worker(args):
    """Toppnivaa-funksjon for parallell rendring (utendors storby med ruiner eller innendors rom)."""
    mode, city_seed, demolished_coords, r0, r1, rows, cols, img_aspect, cam = args
    ext_rt, city = _get_worker_exterior(city_seed, demolished_coords)
    if mode == "interior":
        b = city.get_building(cam["gx"], cam["gz"])
        tracer = InteriorRoomScene(b, cam["floor"])
    else:
        tracer = ext_rt

    ox, oy, oz = cam["origin"]
    fx, fy, fz = cam["fwd"]
    rx, ry, rz = cam["right"]
    ux, uy, uz = cam["up"]
    tan_y = cam["tan_y"]

    inv_rows = 2.0 / rows
    inv_cols = 2.0 / cols
    sx_scale = img_aspect * tan_y
    sqrt = math.sqrt

    count = (r1 - r0) * cols
    lum_bytes = bytearray(count)
    mat_bytes = bytearray(count)
    z_vals = array("f", [0.0]) * count

    pos = 0
    for r in range(r0, r1):
        ndc_y = (1.0 - (r + 0.5) * inv_rows) * tan_y
        bdx = fx + ndc_y * ux
        bdy = fy + ndc_y * uy
        bdz = fz + ndc_y * uz
        for c in range(cols):
            ndc_x = ((c + 0.5) * inv_cols - 1.0) * sx_scale
            dx = bdx + ndc_x * rx
            dy = bdy + ndc_x * ry
            dz = bdz + ndc_x * rz
            inv = 1.0 / sqrt(dx * dx + dy * dy + dz * dz)
            lum, depth, mat_id = tracer.trace_ray_full(ox, oy, oz, dx * inv, dy * inv, dz * inv)
            li = int(lum * 255.0 + 0.5)
            if li < 0:
                li = 0
            elif li > 255:
                li = 255
            lum_bytes[pos] = li
            mat_bytes[pos] = mat_id
            z_vals[pos] = depth
            pos += 1

    return r0, r1, bytes(lum_bytes), bytes(mat_bytes), z_vals.tobytes()


def lum_bytes_to_lines(lum_bytes, rows, cols):
    ascii_str = lum_bytes.translate(_LUM_TO_ASCII_TABLE).decode("ascii")
    lines = [ascii_str[r * cols : (r + 1) * cols] for r in range(rows)]
    return lines, RAMP


class FrameBuffer3D:
    """Ferdig raytracet lysstyrke, material-ID, 3D Z-buffer og ASCII-linjer for normal og GDI mikro-modus."""

    def __init__(self, rows, cols, img_aspect, cam, lum_bytes, mat_bytes, z_array, ruin_sig="0", is_preview=False):
        self.rows = rows
        self.cols = cols
        self.img_aspect = img_aspect
        self.cam = cam
        self.ruin_sig = ruin_sig
        self.is_preview = is_preview
        self.key = (cam["key"], ruin_sig)
        self.lum = lum_bytes
        self.mat = mat_bytes
        self.zbuf = z_array
        self.base_lines = None
        self.ramp = RAMP
        self.packed_micro = None
        self.packed_micro_ver = -1
        self.micro_lines = None
        self.micro_lines_ver = -1

    def ensure_base_lines(self):
        if self.base_lines is None:
            self.base_lines, self.ramp = lum_bytes_to_lines(self.lum, self.rows, self.cols)
        return self.base_lines

    def ensure_micro_lines(self, palette, engine, phase_luts):
        if self.packed_micro is None or self.packed_micro_ver != palette.pack_version:
            self.packed_micro = palette.pack_buffer(self.lum, self.mat, self.rows, self.cols)
            self.packed_micro_ver = palette.pack_version
            self.micro_lines_ver = -1
        if self.micro_lines is None or self.micro_lines_ver != palette.version:
            translated = engine.translate_frame(self.packed_micro, phase_luts)
            self.micro_lines = translated[:-1].decode("ascii").split("\n")
            self.micro_lines_ver = palette.version
        return self.micro_lines


def upscale_framebuffer(fb, new_rows, new_cols):
    """Lynrask oppskalering av en ferdig 3D-buffer til (new_rows, new_cols) for oeyeblikkelig GDI-forhaandsvisning."""
    src_rows = fb.rows
    src_cols = fb.cols
    src_lum = fb.lum
    src_mat = fb.mat
    src_z = fb.zbuf

    if _np is not None:
        row_idx = _np.minimum(src_rows - 1, (_np.arange(new_rows, dtype=_np.int32) * src_rows) // new_rows)
        col_idx = _np.minimum(src_cols - 1, (_np.arange(new_cols, dtype=_np.int32) * src_cols) // new_cols)
        s_lum = _np.frombuffer(src_lum, dtype=_np.uint8).reshape(src_rows, src_cols)
        s_mat = _np.frombuffer(src_mat, dtype=_np.uint8).reshape(src_rows, src_cols)
        s_z = _np.frombuffer(src_z, dtype=_np.float32).reshape(src_rows, src_cols)
        dst_lum = bytearray(s_lum[row_idx][:, col_idx].tobytes())
        dst_mat = bytearray(s_mat[row_idx][:, col_idx].tobytes())
        dst_z = array("f")
        dst_z.frombytes(s_z[row_idx][:, col_idx].tobytes())
        return FrameBuffer3D(
            new_rows,
            new_cols,
            fb.img_aspect,
            fb.cam,
            dst_lum,
            dst_mat,
            dst_z,
            ruin_sig=fb.ruin_sig,
            is_preview=True,
        )

    n = new_rows * new_cols
    dst_lum = bytearray(n)
    dst_mat = bytearray(n)
    dst_z = array("f", [0.0]) * n

    col_map = [min(src_cols - 1, (c * src_cols) // new_cols) for c in range(new_cols)]
    dst = 0
    for r in range(new_rows):
        sr = min(src_rows - 1, (r * src_rows) // new_rows)
        s_off = sr * src_cols
        for sc in col_map:
            idx = s_off + sc
            dst_lum[dst] = src_lum[idx]
            dst_mat[dst] = src_mat[idx]
            dst_z[dst] = src_z[idx]
            dst += 1

    return FrameBuffer3D(
        new_rows,
        new_cols,
        fb.img_aspect,
        fb.cam,
        dst_lum,
        dst_mat,
        dst_z,
        ruin_sig=fb.ruin_sig,
        is_preview=True,
    )


def _cache_filename(cache_dir, city_seed, rows, cols, img_aspect, cam_key, ruin_sig):
    aspect_k = int(round(img_aspect * 1000))
    tag = "_".join(str(x) for x in cam_key)
    return os.path.join(cache_dir, f"mc_v{CACHE_VERSION}_s{city_seed}_{tag}_r{ruin_sig}_{cols}x{rows}_a{aspect_k}.bin")


def load_cached_frame(cache_dir, city_seed, rows, cols, img_aspect, cam, ruin_sig="0"):
    if not cache_dir or ruin_sig != "0":
        return None
    path = _cache_filename(cache_dir, city_seed, rows, cols, img_aspect, cam["key"], ruin_sig)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if len(raw) < 16 or raw[:4] != CACHE_MAGIC:
            return None
        ver, c_rows, c_cols = struct.unpack("<III", raw[4:16])
        if ver != CACHE_VERSION or c_rows != rows or c_cols != cols:
            return None
        payload = zlib.decompress(raw[16:])
        n = rows * cols
        if len(payload) != 2 * n + 4 * n:
            return None
        lum = bytearray(payload[:n])
        mat = bytearray(payload[n : 2 * n])
        zbuf = array("f")
        zbuf.frombytes(payload[2 * n :])
        return FrameBuffer3D(rows, cols, img_aspect, cam, lum, mat, zbuf, ruin_sig=ruin_sig)
    except Exception:
        return None


def save_cached_frame(cache_dir, city_seed, fb):
    if not cache_dir or fb.ruin_sig != "0" or fb.is_preview:
        return
    try:
        os.makedirs(cache_dir, exist_ok=True)
        path = _cache_filename(cache_dir, city_seed, fb.rows, fb.cols, fb.img_aspect, fb.cam["key"], fb.ruin_sig)
        header = CACHE_MAGIC + struct.pack("<III", CACHE_VERSION, fb.rows, fb.cols)
        payload = zlib.compress(bytes(fb.lum) + bytes(fb.mat) + fb.zbuf.tobytes(), level=5)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(header)
            f.write(payload)
        os.replace(tmp, path)
    except Exception:
        pass


def bake_camera_view(
    city_seed,
    rows,
    cols,
    img_aspect,
    cam,
    demolished_coords=(),
    cache_dir=None,
    use_multiprocessing=True,
    max_workers=None,
    progress_cb=None,
):
    """Baker (eller laster fra cache) en 3D-visning med luminans, material-ID og Z-buffer."""
    dem_tuple = tuple(sorted(demolished_coords)) if demolished_coords else ()
    rsig = demolished_sig(dem_tuple)

    cached = load_cached_frame(cache_dir, city_seed, rows, cols, img_aspect, cam, ruin_sig=rsig)
    if cached is not None:
        if progress_cb is not None:
            progress_cb(rows, rows, from_cache=True)
        return cached

    n = rows * cols
    lum = bytearray(n)
    mat = bytearray(n)
    zbuf = array("f", [0.0]) * n
    mode = cam["mode"]

    band_h = max(4, min(14, rows // 14))
    tasks = []
    for r0 in range(0, rows, band_h):
        r1 = min(rows, r0 + band_h)
        tasks.append((mode, city_seed, dem_tuple, r0, r1, rows, cols, img_aspect, cam))

    done_rows = 0
    cpu_cnt = os.cpu_count() or 1
    ran_parallel = False

    if use_multiprocessing and cpu_cnt >= 2 and len(tasks) >= 4:
        workers = min(cpu_cnt, len(tasks), max_workers or 10)
        if workers >= 2:
            try:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    for r0, r1, lum_chunk, mat_chunk, z_chunk in pool.map(render_band_worker, tasks):
                        start = r0 * cols
                        end = r1 * cols
                        lum[start:end] = lum_chunk
                        mat[start:end] = mat_chunk
                        z_part = array("f")
                        z_part.frombytes(z_chunk)
                        zbuf[start:end] = z_part
                        done_rows += (r1 - r0)
                        if progress_cb is not None:
                            progress_cb(done_rows, rows, from_cache=False)
                ran_parallel = True
            except Exception:
                ran_parallel = False

    if not ran_parallel:
        done_rows = 0
        for task in tasks:
            r0, r1, lum_chunk, mat_chunk, z_chunk = render_band_worker(task)
            start = r0 * cols
            end = r1 * cols
            lum[start:end] = lum_chunk
            mat[start:end] = mat_chunk
            z_part = array("f")
            z_part.frombytes(z_chunk)
            zbuf[start:end] = z_part
            done_rows += (r1 - r0)
            if progress_cb is not None:
                progress_cb(done_rows, rows, from_cache=False)

    fb = FrameBuffer3D(rows, cols, img_aspect, cam, lum, mat, zbuf, ruin_sig=rsig)
    save_cached_frame(cache_dir, city_seed, fb)
    return fb
