"""Prosedyrell storbygenerator med 32x32 = 1 024 unike 3D-bygninger, gater, lykter og rasering/ruiner."""

import math
from .math3d import hash_float, hash_int

GRID_N = 32                 # 32 x 32 = 1 024 unike bygninger
NUM_BUILDINGS = GRID_N * GRID_N
CELL_SIZE = 32.0            # 32 m per kvartal -> 1 024 m x 1 024 m storby!
CITY_SIZE = GRID_N * CELL_SIZE
ROAD_HALF = 4.2             # 8.4 m brede gater mellom fortauene
SIDEWALK_Y = 0.22           # Fortauhoyde over asfalten
FLOOR_H = 3.45              # Hoyde per etasje

SPAWN_GX = GRID_N // 2
SPAWN_GZ = GRID_N // 2

STREET_NAMES_Z = (
    "Nordhavnsgata", "Fyrlyktveien", "Stjernegata", "Klokkealleen",
    "Maanestranda", "Smedgata", "Skiferbakken", "Bystranda",
    "Tarnveien", "Granittgata", "Brogata", "Lyktetorget",
    "Vektersvingen", "Kvartergata", "Nattveien", "Kongegata",
    "Storgata", "Parkalleen", "Solnedgangen", "Murgata",
    "Balkongveien", "Kransgata", "Havnepromenaden", "Skyggeveien",
    "Skorsteinsgata", "Steintrappa", "Vindusrekka", "Buegangen",
    "Sydporten", "Kystgata", "Torgalleen", "Vaktmesterveien",
)

BUILDING_TYPES = (
    "Bygard",
    "Leiegard",
    "Handelshus",
    "Kvartalhus",
    "Tarnhus",
    "Borgergard",
)

DISTRICTS = (
    ("Nordvest-kvarteret", "Nordost-kvarteret"),
    ("Sentrum Vest", "Sentrum Ost"),
    ("Sorvest-byen", "Sorost-byen"),
)


class BuildingSpec:
    """Full 3D-spesifikasjon for en enkelt prosedyrell bygning (baade intakt og som rasert ruin)."""

    __slots__ = (
        "gx", "gz", "bid", "cx", "cz",
        "hx", "hz", "floors", "wall_h", "roof_h", "total_h",
        "roof_style", "stone_alb", "roof_alb", "lit_prob",
        "address", "district", "seed",
        "sw_x0", "sw_z0", "sw_x1", "sw_z1",
        "door_x", "door_z", "door_hw", "door_h",
        "has_balcony", "has_clock", "has_chimneys",
        "lamps", "props", "steps",
        "demolished", "rubble_boxes", "rubble_max_h",
    )

    def __init__(self, gx, gz, city_seed=2026):
        self.gx = gx
        self.gz = gz
        self.bid = gz * GRID_N + gx
        self.seed = hash_int(gx, gz, city_seed)
        self.demolished = False

        self.cx = (gx + 0.5) * CELL_SIZE
        self.cz = (gz + 0.5) * CELL_SIZE

        r1 = hash_float(gx, gz, city_seed + 1)
        r2 = hash_float(gx, gz, city_seed + 2)
        r3 = hash_float(gx, gz, city_seed + 3)
        r4 = hash_float(gx, gz, city_seed + 4)
        r5 = hash_float(gx, gz, city_seed + 5)
        r6 = hash_float(gx, gz, city_seed + 6)
        r7 = hash_float(gx, gz, city_seed + 7)

        dist_center = math.hypot(gx - (GRID_N - 1) * 0.5, gz - (GRID_N - 1) * 0.5) / (GRID_N * 0.5)
        if dist_center < 0.35:
            self.floors = 3 + int(r3 * 4.0)
        elif dist_center < 0.72:
            self.floors = 2 + int(r3 * 4.0)
        else:
            self.floors = 2 + int(r3 * 3.0)
        self.floors = max(2, min(6, self.floors))

        self.hx = 7.4 + r1 * 2.5
        self.hz = 6.2 + r2 * 2.2
        self.wall_h = SIDEWALK_Y + 0.90 + self.floors * FLOOR_H
        self.roof_style = int(r4 * 4.0) % 4
        self.roof_h = (2.85 if self.roof_style == 0 else (1.15 if self.roof_style == 1 else (2.40 if self.roof_style == 2 else 3.80)))
        self.total_h = self.wall_h + self.roof_h

        self.stone_alb = 0.50 + r5 * 0.24
        self.roof_alb = 0.20 + r6 * 0.14
        self.lit_prob = 0.42 + r7 * 0.32

        self.has_balcony = (self.floors >= 3 and r5 > 0.38)
        self.has_clock = (self.roof_style == 0 and r6 > 0.55)
        self.has_chimneys = (r7 > 0.30)

        st_name = STREET_NAMES_Z[gz % len(STREET_NAMES_Z)]
        btype = BUILDING_TYPES[self.seed % len(BUILDING_TYPES)]
        self.address = f"{st_name} {gx + 1} ({btype})"
        dy_i = 0 if gz < GRID_N // 3 else (1 if gz < (2 * GRID_N) // 3 else 2)
        dx_i = 0 if gx < GRID_N // 2 else 1
        self.district = DISTRICTS[dy_i][dx_i]

        sw_half = CELL_SIZE * 0.5 - ROAD_HALF
        self.sw_x0 = self.cx - sw_half
        self.sw_x1 = self.cx + sw_half
        self.sw_z0 = self.cz - sw_half
        self.sw_z1 = self.cz + sw_half

        self.door_x = self.cx
        self.door_z = self.cz - self.hz
        self.door_hw = 1.35
        self.door_h = 3.25

        self.steps = (
            (self.cx - 1.95, SIDEWALK_Y, self.door_z - 1.20, self.cx + 1.95, SIDEWALK_Y + 0.18, self.door_z),
            (self.cx - 1.75, SIDEWALK_Y + 0.18, self.door_z - 0.65, self.cx + 1.75, SIDEWALK_Y + 0.36, self.door_z),
        )

        self.lamps = (
            (self.sw_x0 + 0.75, self.sw_z0 + 0.75),
            (self.sw_x1 - 0.75, self.sw_z1 - 0.75),
        )

        props = []
        bx_side = -1.0 if (self.seed & 1) == 0 else 1.0
        bx_c = self.cx + bx_side * (self.hx * 0.62)
        bz_c = self.sw_z0 + 1.15
        props.append((bx_c - 1.35, SIDEWALK_Y, bz_c - 0.40, bx_c + 1.35, SIDEWALK_Y + 0.42, bz_c + 0.40, "bench"))
        props.append((bx_c - 1.35, SIDEWALK_Y + 0.42, bz_c + 0.24, bx_c + 1.35, SIDEWALK_Y + 0.88, bz_c + 0.42, "bench"))

        px_c = self.cx - bx_side * (self.door_hw + 1.45)
        pz_c = self.door_z - 0.68
        props.append((px_c - 0.58, SIDEWALK_Y, pz_c - 0.58, px_c + 0.58, SIDEWALK_Y + 0.76, pz_c + 0.58, "planter"))

        if (self.seed & 3) == 0:
            kx = self.cx + bx_side * (self.hx + 0.92)
            kz = self.cz - 1.8
            props.append((kx - 0.75, SIDEWALK_Y, kz - 0.75, kx + 0.75, SIDEWALK_Y + 0.74, kz + 0.75, "crate"))
            props.append((kx - 0.60, SIDEWALK_Y + 0.74, kz - 0.60, kx + 0.60, SIDEWALK_Y + 1.38, kz + 0.60, "crate"))

        self.props = tuple(props)

        # Deterministisk 3D-ruin (brukes automatisk naar bygningen raseres av 10x sverd-virvelangrep!)
        # Format: (x0, y0, z0, x1, y1, z1, rubble_kind)
        rb = []
        # 1. Bred knust betong- og steinhaug over hele tomten
        rb.append((self.cx - self.hx * 0.96, SIDEWALK_Y, self.cz - self.hz * 0.96, self.cx + self.hx * 0.96, SIDEWALK_Y + 0.62, self.cz + self.hz * 0.96, "rubble"))
        # 2. Terrassert midtre ruinhaug (kan klatres/hoppes opp paa!)
        rb.append((self.cx - self.hx * 0.68, SIDEWALK_Y + 0.62, self.cz - self.hz * 0.64, self.cx + self.hx * 0.62, SIDEWALK_Y + 1.32, self.cz + self.hz * 0.66, "rubble"))
        rb.append((self.cx - self.hx * 0.36, SIDEWALK_Y + 1.32, self.cz - self.hz * 0.34, self.cx + self.hx * 0.38, SIDEWALK_Y + 2.05 + r1 * 0.55, self.cz + self.hz * 0.36, "rubble"))
        # 3. Knekte hjoernemurer og knuste murstumper i ujevn hoyde
        h_nw = SIDEWALK_Y + 1.7 + r2 * 1.4
        h_se = SIDEWALK_Y + 1.5 + r3 * 1.5
        h_ne = SIDEWALK_Y + 1.2 + r4 * 1.2
        rb.append((self.cx - self.hx, SIDEWALK_Y, self.cz + self.hz - 1.25, self.cx - self.hx + 3.2, h_nw, self.cz + self.hz, "rubble_wall"))
        rb.append((self.cx + self.hx - 3.0, SIDEWALK_Y, self.cz - self.hz, self.cx + self.hx, h_se, self.cz - self.hz + 1.25, "rubble_wall"))
        rb.append((self.cx + self.hx - 1.4, SIDEWALK_Y, self.cz + self.hz - 2.6, self.cx + self.hx, h_ne, self.cz + self.hz, "rubble_wall"))
        # 4. Knust inngangsportal (blokkert av steinsprut saa man fysisk ser at man ikke kan gaa inn)
        rb.append((self.door_x - 2.1, SIDEWALK_Y, self.door_z - 0.85, self.door_x + 2.1, SIDEWALK_Y + 1.15, self.door_z + 0.9, "rubble"))
        # 5. Glodende sverd-kutt / ulmende glør midt i ruinene
        rb.append((self.cx - 1.35, SIDEWALK_Y + 0.60, self.cz - 1.05, self.cx + 1.25, SIDEWALK_Y + 1.48, self.cz + 1.05, "rubble_ember"))
        # 6. Spredte steinblokker paa fortauet rundt tomten
        rb.append((self.cx - self.hx - 1.0, SIDEWALK_Y, self.cz - 2.2, self.cx - self.hx + 0.1, SIDEWALK_Y + 0.58, self.cz - 0.9, "rubble"))
        rb.append((self.cx + self.hx - 0.1, SIDEWALK_Y, self.cz + 0.4, self.cx + self.hx + 1.1, SIDEWALK_Y + 0.64, self.cz + 1.8, "rubble"))

        self.rubble_boxes = tuple(rb)
        self.rubble_max_h = max(box[4] for box in rb)

    def dist_to_footprint(self, px, pz):
        """Eksakt 2D-avstand fra (px, pz) til bygningens grunnmur-rektangel."""
        dx = max(0.0, abs(px - self.cx) - self.hx)
        dz = max(0.0, abs(pz - self.cz) - self.hz)
        return math.hypot(dx, dz)


class CityGrid:
    """Holder hele 32x32-storbyen (1 024 bygninger) med O(1) oppslag og raseringstilstand."""

    def __init__(self, seed=2026):
        self.seed = seed
        self.grid_n = GRID_N
        self.cell_size = CELL_SIZE
        self.city_size = CITY_SIZE
        self.buildings = [
            [BuildingSpec(gx, gz, seed) for gx in range(GRID_N)]
            for gz in range(GRID_N)
        ]
        self.demolished_coords = set()
        self._collider_cache = {}
        self._lamp_cell_cache = {}

    def _invalidate_caches(self):
        self._collider_cache.clear()
        self._lamp_cell_cache.clear()

    @property
    def building_count(self):
        return GRID_N * GRID_N

    @property
    def demolished_count(self):
        return len(self.demolished_coords)

    def get_building(self, gx, gz):
        if 0 <= gx < GRID_N and 0 <= gz < GRID_N:
            return self.buildings[gz][gx]
        return None

    def cell_of(self, x, z):
        gx = int(math.floor(x / CELL_SIZE))
        gz = int(math.floor(z / CELL_SIZE))
        return gx, gz

    def demolish_building(self, gx, gz):
        b = self.get_building(gx, gz)
        if b is None or b.demolished:
            return False
        b.demolished = True
        self.demolished_coords.add((gx, gz))
        self._invalidate_caches()
        return True

    def demolish_buildings_in_radius(self, px, pz, radius=16.5):
        """Raserer alle intakte bygninger innenfor 10x-sverdets rekkevidde rundt (px, pz)."""
        gx0, gz0 = self.cell_of(px, pz)
        newly_demolished = []
        cell_span = max(1, int(math.ceil((radius + 14.0) / CELL_SIZE)))
        for dz in range(-cell_span, cell_span + 1):
            for dx in range(-cell_span, cell_span + 1):
                b = self.get_building(gx0 + dx, gz0 + dz)
                if b is None or b.demolished:
                    continue
                if b.dist_to_footprint(px, pz) <= radius:
                    b.demolished = True
                    self.demolished_coords.add((b.gx, b.gz))
                    newly_demolished.append(b)
        if newly_demolished:
            self._invalidate_caches()
        return newly_demolished

    def reset_demolitions(self):
        for gx, gz in list(self.demolished_coords):
            b = self.get_building(gx, gz)
            if b is not None:
                b.demolished = False
        self.demolished_coords.clear()
        self._invalidate_caches()

    def apply_demolished_set(self, coords):
        """Synkroniserer raseringstilstand i arbeiderprosesser (O(|diff|))."""
        target = set(coords)
        to_restore = self.demolished_coords - target
        to_demolish = target - self.demolished_coords
        for gx, gz in to_restore:
            b = self.get_building(gx, gz)
            if b is not None:
                b.demolished = False
        for gx, gz in to_demolish:
            b = self.get_building(gx, gz)
            if b is not None:
                b.demolished = True
        self.demolished_coords = target
        if to_restore or to_demolish:
            self._invalidate_caches()

    def visible_demolished_tuple(self, cam_origin, max_dist=165.0):
        """Returnerer sortert tuppel av raserte (gx, gz) innenfor kameraets synsvidde."""
        if not self.demolished_coords:
            return ()
        ox, _, oz = cam_origin
        out = []
        lim = max_dist + CELL_SIZE
        for gx, gz in self.demolished_coords:
            cx = (gx + 0.5) * CELL_SIZE
            cz = (gz + 0.5) * CELL_SIZE
            if abs(cx - ox) <= lim and abs(cz - oz) <= lim:
                out.append((gx, gz))
        out.sort()
        return tuple(out)

    def get_spawn_position(self):
        b = self.buildings[SPAWN_GZ][SPAWN_GX]
        return b.door_x, SIDEWALK_Y, b.door_z - 2.6

    def find_nearby_door(self, px, py, pz, max_dist=2.45):
        """Returnerer BuildingSpec hvis spilleren staar ved en INTAKT inngangsport (raserte kan IKKE entres)."""
        gx, gz = self.cell_of(px, pz)
        best_b = None
        best_d = max_dist
        for dz in (-1, 0, 1):
            for dx in (-1, 0, 1):
                b = self.get_building(gx + dx, gz + dz)
                if b is None or b.demolished:
                    continue
                d = math.hypot(px - b.door_x, pz - (b.door_z - 0.95))
                if d < best_d and py < SIDEWALK_Y + 1.8:
                    best_d = d
                    best_b = b
        return best_b

    def find_nearby_ruin(self, px, py, pz, max_dist=3.4):
        """Returnerer rasert BuildingSpec hvis spilleren staar rett ved ruinene av en rasert bygning."""
        if not self.demolished_coords:
            return None
        gx, gz = self.cell_of(px, pz)
        best_b = None
        best_d = max_dist
        for dz in (-1, 0, 1):
            for dx in (-1, 0, 1):
                b = self.get_building(gx + dx, gz + dz)
                if b is None or not b.demolished:
                    continue
                d = min(
                    math.hypot(px - b.door_x, pz - (b.door_z - 0.8)),
                    b.dist_to_footprint(px, pz),
                )
                if d < best_d:
                    best_d = d
                    best_b = b
        return best_b

    def get_local_colliders(self, x, z):
        """O(1) kollisjonsbokser fra naerliggende 3x3 kvartaler (cached per kvartal, ugyldiggjoeres ved rasering)."""
        key = self.cell_of(x, z)
        cached = self._collider_cache.get(key)
        if cached is not None:
            return cached
        gx, gz = key
        boxes = []
        for dz in (-1, 0, 1):
            for dx in (-1, 0, 1):
                b = self.get_building(gx + dx, gz + dz)
                if b is None:
                    continue
                boxes.append((b.sw_x0, 0.0, b.sw_z0, b.sw_x1, SIDEWALK_Y, b.sw_z1))
                if b.demolished:
                    for rb in b.rubble_boxes:
                        boxes.append(rb[:6])
                else:
                    boxes.append((b.cx - b.hx, 0.0, b.cz - b.hz, b.cx + b.hx, b.wall_h, b.cz + b.hz))
                    for st in b.steps:
                        boxes.append(st)
                    for pr in b.props:
                        boxes.append(pr[:6])
                    for lx, lz in b.lamps:
                        boxes.append((lx - 0.22, 0.0, lz - 0.22, lx + 0.22, 4.9, lz + 0.22))
        res = tuple(boxes)
        self._collider_cache[key] = res
        return res

    def get_nearby_lamps(self, x, z, radius=24.0):
        """Henter gatelykter og portlykter i naerheten (cached per 3x3 kvartal, raserte bygg har svak glod)."""
        key = self.cell_of(x, z)
        cell_lamps = self._lamp_cell_cache.get(key)
        if cell_lamps is None:
            gx, gz = key
            raw = []
            for dz in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    b = self.get_building(gx + dx, gz + dz)
                    if b is None:
                        continue
                    if b.demolished:
                        raw.append((b.cx, SIDEWALK_Y + 1.8, b.cz, 12.0, 6.0))
                        continue
                    for lx, lz in b.lamps:
                        raw.append((lx, 4.45, lz, 26.0, 7.5))
                    raw.append((b.door_x, 3.35, b.door_z - 0.35, 11.0, 4.0))
            cell_lamps = tuple(raw)
            self._lamp_cell_cache[key] = cell_lamps
        return [
            lamp for lamp in cell_lamps
            if abs(lamp[0] - x) <= radius and abs(lamp[2] - z) <= radius
        ]
