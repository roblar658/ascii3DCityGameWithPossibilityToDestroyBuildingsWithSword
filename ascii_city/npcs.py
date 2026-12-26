"""120+ vanlige folk spredd godt utover hele storbyen (1 024 bygninger), med HP, dialog og reaksjoner."""

import math
import random
from .city_gen import CELL_SIZE, CITY_SIZE, GRID_N, SIDEWALK_Y, SPAWN_GX, SPAWN_GZ
from .math3d import hash_float, hash_int

NUM_OUTDOOR_NPCS = 120

# 20 predefinerte norske setninger for snakkebobler
NPC_SENTENCES = (
    "Fin og stille natt ute i storbyen, ikke sant?",
    "Har du sett hvor enorm denne byen er? Over tusen bygninger!",
    "Jeg gaar alltid en lang kveldstur gjennom kvartalene for aa klarne hodet.",
    "Hvorfor gaar du rundt med et blankt sverd midt paa natten?",
    "Det brenner fortsatt lys i nesten halve fjerde etasje her borte.",
    "Gatelyktene kaster skarpe skygger over brosteinen paa denne tiden.",
    "Visste du at man kan gaa inn i absolutt alle bygningene i byen?",
    "Bussen min gikk for ti minutter siden, saa naa tar jeg beina fatt.",
    "Jeg synes natteluften er mye friskere enn midt paa dagen.",
    "Disse gamle murbygningene har nok staatt her i over hundre aar.",
    "Hei! Du skremte meg nesten litt der du kom hoppende forbi.",
    "Ta turen opp i oeverste etasje i et av husene — fin utsikt gjennom vinduene!",
    "Lurer paa hvem som fortsatt er oppe og leser bak gardinene der inne.",
    "Noen har satt igjen trekasser langs fortauet igjen, sikkert flyttefolk.",
    "Det er noe eget med lyden av skritt mot fortausheller sent paa kvelden.",
    "Hvis du fortsetter bortover avenyen kommer du til helt nye kvarterer.",
    "Stjernene glimter faktisk litt gjennom skydekket i kveld.",
    "Jeg skulle bare ut og hente frisk luft i fem minutter, men ble gaaende.",
    "Pass paa det sverdet ditt — folk blir nervoese hvis du svinger det rundt!",
    "God natt! Haaper du faar en fin runde gjennom hele storbyen.",
)

HURT_LINES = (
    "Au! Hva driver du med?!",
    "Pass deg, det sverdet gjør vondt!",
    "Hjelp! Noen angriper meg i nattgaten!",
    "Naa faar du smake igjen!",
    "Stopp! Jeg overgir meg nesten!",
)

DEFEAT_LINES = (
    "Uff... jeg er slaaatt ut...",
    "Auu... trenger en hvil paa bakken...",
    "Ok, ok... du vant...",
)

FIRST_NAMES = (
    "Ingrid", "Ola", "Maja", "Henrik", "Sofie", "Lukas", "Nora", "Emil",
    "Astrid", "Jakob", "Frida", "Oskar", "Klara", "Sander", "Vilde", "Filip",
    "Sigrid", "Magnus", "Thea", "Eirik", "Amalie", "Jonas", "Hanna", "Tobias",
    "Linnea", "Mikkel", "Marte", "Kasper", "Silje", "Anders", "Camilla", "Hakon",
    "Ragnhild", "Sverre", "Ida", "Petter", "Tuva", "Kristian", "Julie", "Martin",
)

assert len(NPC_SENTENCES) == 20


class CitizenNPC:
    """En innbygger med 3D-posisjon, rute, HP, dialog, kampreaksjon og slaaatt-ut-tilstand."""

    RADIUS = 0.34
    HEIGHT = 2.08
    STOP_DIST = 2.85
    RESUME_DIST = 3.65
    TALK_DIST = 3.25

    def __init__(self, npc_id, name, waypoints, speed, style, max_hp=80, brave=False, indoor=False, rng=None):
        self.npc_id = npc_id
        self.name = name
        self.waypoints = list(waypoints)
        self.speed = speed
        self.style = dict(style)
        self.rng = rng or random.Random(npc_id * 97 + 13)
        self.indoor = indoor

        # Helse (HP) og kamptilstand
        self.max_hp = int(max_hp)
        self.hp = int(max_hp)
        self.alive = True
        self.brave = brave        # Hvis True: slaar tilbake naar angrepet; ellers flykter
        self.hostile = False
        self.fleeing = False
        self.hurt_timer = 0.0
        self.attack_cd = 0.0
        self.attack_anim = 0.0
        self.last_damage_text = ""
        self.damage_text_timer = 0.0

        self.wp_idx = 1 % len(self.waypoints)
        self.x, self.z = self.waypoints[0]
        self.y = 0.0 if indoor else SIDEWALK_Y
        self.ground_y = self.y
        self.vx = 0.0
        self.vz = 0.0
        self.vy = 0.0
        self.facing_x = 0.0
        self.facing_z = -1.0
        self.on_ground = True
        self.squash = 1.0
        self.walk_phase = self.rng.uniform(0.0, 6.28)
        self.idle_time = self.rng.uniform(0.0, 10.0)
        self.pause_timer = 0.0
        self.stopped_for_player = False
        self.dust = []

        self.speech_text = ""
        self.speech_timer = 0.0
        self.last_sentence_idx = -1

    def speak_random(self):
        if not self.alive:
            self.speech_text = self.rng.choice(DEFEAT_LINES)
            self.speech_timer = 4.5
            return self.speech_text
        choices = [i for i in range(len(NPC_SENTENCES)) if i != self.last_sentence_idx]
        idx = self.rng.choice(choices)
        self.last_sentence_idx = idx
        self.speech_text = NPC_SENTENCES[idx]
        self.speech_timer = 6.2
        return self.speech_text

    def take_damage(self, dmg, knock_dx, knock_dz):
        if not self.alive:
            return False
        dmg = int(max(1, dmg))
        self.hp = max(0, self.hp - dmg)
        self.hurt_timer = 0.35
        self.squash = 0.80
        self.last_damage_text = f"-{dmg} HP"
        self.damage_text_timer = 1.4

        # Tilbakeslag
        kl = math.hypot(knock_dx, knock_dz) or 1.0
        self.vx = (knock_dx / kl) * 5.2
        self.vz = (knock_dz / kl) * 5.2

        if self.hp <= 0:
            self.alive = False
            self.hostile = False
            self.fleeing = False
            self.stopped_for_player = False
            self.speech_text = self.rng.choice(DEFEAT_LINES)
            self.speech_timer = 6.0
        else:
            self.speech_text = self.rng.choice(HURT_LINES)
            self.speech_timer = 4.2
            if self.brave:
                self.hostile = True
                self.fleeing = False
            else:
                self.fleeing = True
                self.hostile = False
        return True

    def _support_y_from_boxes(self, colliders):
        if self.indoor:
            return 0.0
        best_y = 0.0
        r = self.RADIUS * 0.9
        for x0, y0, z0, x1, y1, z1 in colliders:
            if y1 <= self.y + 0.30 and (self.x + r > x0) and (self.x - r < x1) and (self.z + r > z0) and (self.z - r < z1):
                if y1 > best_y:
                    best_y = y1
        return best_y

    def _resolve_xy_boxes(self, nx, nz, colliders, min_x, max_x, min_z, max_z):
        r = self.RADIUS
        nx = max(min_x, min(max_x, nx))
        nz = max(min_z, min(max_z, nz))
        for x0, y0, z0, x1, y1, z1 in colliders:
            if self.y >= y1 - 0.28 or (self.y + self.HEIGHT) <= y0 + 0.02:
                continue
            if (nx + r > x0) and (nx - r < x1) and (nz + r > z0) and (nz - r < z1):
                pl = (nx + r) - x0
                pr = x1 - (nx - r)
                pf = (nz + r) - z0
                pb = z1 - (nz - r)
                m = min(pl, pr, pf, pb)
                if m == pl:
                    nx = x0 - r
                elif m == pr:
                    nx = x1 + r
                elif m == pf:
                    nz = z0 - r
                else:
                    nz = z1 + r
        return nx, nz

    def step_far(self, dt):
        """Lynrask O(1)-oppdatering for folk som er langt unna spilleren (> 48 m)."""
        if not self.alive:
            return
        self.idle_time += dt
        if self.speech_timer > 0.0:
            self.speech_timer = max(0.0, self.speech_timer - dt)
            if self.speech_timer <= 0.0:
                self.speech_text = ""

        wx, wz = self.waypoints[self.wp_idx]
        dx = wx - self.x
        dz = wz - self.z
        d = math.hypot(dx, dz)
        if d < 0.7:
            self.wp_idx = (self.wp_idx + 1) % len(self.waypoints)
            return
        step_d = min(d, self.speed * dt)
        inv_d = 1.0 / d
        self.x += dx * inv_d * step_d
        self.z += dz * inv_d * step_d
        self.facing_x = dx * inv_d
        self.facing_z = dz * inv_d
        self.walk_phase += step_d * 2.5

    def step_near(self, dt, player, nearby_npcs, colliders, bounds):
        """Full AI, kollisjon, stopp-og-snu, flukt/kamp og animasjon for naere folk."""
        dt = min(0.05, max(0.001, dt))
        self.idle_time += dt
        self.squash += (1.0 - self.squash) * min(1.0, dt * 10.0)

        if self.hurt_timer > 0.0:
            self.hurt_timer = max(0.0, self.hurt_timer - dt)
        if self.damage_text_timer > 0.0:
            self.damage_text_timer = max(0.0, self.damage_text_timer - dt)
        if self.attack_cd > 0.0:
            self.attack_cd = max(0.0, self.attack_cd - dt)
        if self.attack_anim > 0.0:
            self.attack_anim = max(0.0, self.attack_anim - dt)
        if self.speech_timer > 0.0:
            self.speech_timer = max(0.0, self.speech_timer - dt)
            if self.speech_timer <= 0.0:
                self.speech_text = ""

        min_x, max_x, min_z, max_z = bounds

        if not self.alive:
            drag = math.exp(-10.0 * dt)
            self.vx *= drag
            self.vz *= drag
            self.x, self.z = self._resolve_xy_boxes(
                self.x + self.vx * dt, self.z + self.vz * dt,
                colliders, min_x, max_x, min_z, max_z,
            )
            self.y = self._support_y_from_boxes(colliders)
            self.ground_y = self.y
            return

        dx_p = player.x - self.x
        dz_p = player.z - self.z
        dist_p = math.hypot(dx_p, dz_p)

        # Fiendtlig / flyktende atferd etter sverdtref
        if self.hostile:
            if dist_p > 18.0 or player.hp <= 0:
                self.hostile = False
            else:
                if dist_p > 1.35:
                    inv_d = 1.0 / max(1e-4, dist_p)
                    dir_x, dir_z = dx_p * inv_d, dz_p * inv_d
                    spd = self.speed * 1.65
                    self.vx += (dir_x * spd - self.vx) * min(1.0, dt * 8.0)
                    self.vz += (dir_z * spd - self.vz) * min(1.0, dt * 8.0)
                    self.facing_x, self.facing_z = dir_x, dir_z
                else:
                    # Slaar tilbake mot spilleren!
                    drag = math.exp(-12.0 * dt)
                    self.vx *= drag
                    self.vz *= drag
                    inv_d = 1.0 / max(1e-4, dist_p)
                    self.facing_x, self.facing_z = dx_p * inv_d, dz_p * inv_d
                    if self.attack_cd <= 0.0 and abs(player.y - self.y) < 1.3:
                        self.attack_cd = 1.15
                        self.attack_anim = 0.28
                        player.take_damage(self.rng.randint(8, 13), dx_p, dz_p)
        elif self.fleeing:
            if dist_p > 16.0:
                self.fleeing = False
            else:
                inv_d = 1.0 / max(1e-4, dist_p)
                dir_x, dir_z = -dx_p * inv_d, -dz_p * inv_d
                spd = self.speed * 1.9
                self.vx += (dir_x * spd - self.vx) * min(1.0, dt * 8.0)
                self.vz += (dir_z * spd - self.vz) * min(1.0, dt * 8.0)
                self.facing_x, self.facing_z = dir_x, dir_z
        else:
            # Fredelig innbygger: stopper opp og snur seg mot spilleren ved naerhet
            if self.stopped_for_player:
                if dist_p > self.RESUME_DIST and self.speech_timer <= 0.0:
                    self.stopped_for_player = False
            else:
                if dist_p <= self.STOP_DIST:
                    self.stopped_for_player = True

            if dist_p > 5.8 and self.speech_timer > 0.0:
                self.speech_timer = 0.0
                self.speech_text = ""

            if self.stopped_for_player:
                drag = math.exp(-14.0 * dt)
                self.vx *= drag
                self.vz *= drag
                if dist_p > 1e-4:
                    tx = dx_p / dist_p
                    tz = dz_p / dist_p
                    blend = min(1.0, dt * 10.0)
                    self.facing_x += (tx - self.facing_x) * blend
                    self.facing_z += (tz - self.facing_z) * blend
                    fl = math.hypot(self.facing_x, self.facing_z) or 1.0
                    self.facing_x /= fl
                    self.facing_z /= fl
                self.walk_phase *= math.exp(-9.0 * dt)
            else:
                if self.pause_timer > 0.0:
                    self.pause_timer = max(0.0, self.pause_timer - dt)
                    drag = math.exp(-12.0 * dt)
                    self.vx *= drag
                    self.vz *= drag
                    self.walk_phase *= math.exp(-8.0 * dt)
                else:
                    wx, wz = self.waypoints[self.wp_idx]
                    to_x = wx - self.x
                    to_z = wz - self.z
                    d_wp = math.hypot(to_x, to_z)
                    if d_wp < 0.65:
                        self.wp_idx = (self.wp_idx + 1) % len(self.waypoints)
                        if self.rng.random() < 0.20:
                            self.pause_timer = self.rng.uniform(0.5, 1.4)
                    else:
                        dir_x = to_x / d_wp
                        dir_z = to_z / d_wp
                        for other in nearby_npcs:
                            if other is self or not other.alive:
                                continue
                            ox = self.x - other.x
                            oz = self.z - other.z
                            od = math.hypot(ox, oz)
                            if 1e-4 < od < 1.25:
                                push = (1.25 - od) * 1.1
                                dir_x += (ox / od) * push
                                dir_z += (oz / od) * push
                        dl = math.hypot(dir_x, dir_z) or 1.0
                        dir_x /= dl
                        dir_z /= dl

                        self.vx += (dir_x * self.speed - self.vx) * min(1.0, dt * 8.0)
                        self.vz += (dir_z * self.speed - self.vz) * min(1.0, dt * 8.0)
                        blend = min(1.0, dt * 10.0)
                        self.facing_x += (dir_x - self.facing_x) * blend
                        self.facing_z += (dir_z - self.facing_z) * blend
                        fl = math.hypot(self.facing_x, self.facing_z) or 1.0
                        self.facing_x /= fl
                        self.facing_z /= fl

        nx, nz = self._resolve_xy_boxes(
            self.x + self.vx * dt, self.z + self.vz * dt,
            colliders, min_x, max_x, min_z, max_z,
        )
        self.x = nx
        self.z = nz
        self.y = self._support_y_from_boxes(colliders)
        self.ground_y = self.y

        spd = math.hypot(self.vx, self.vz)
        if spd > 0.12:
            self.walk_phase += spd * dt * 2.7
        else:
            self.walk_phase *= math.exp(-8.0 * dt)


def _make_style(idx, rng):
    return {
        "coat_alb": 0.24 + rng.random() * 0.48,
        "pants_alb": 0.14 + rng.random() * 0.18,
        "scarf_alb": 0.72 + rng.random() * 0.24,
        "hat_alb": 0.16 + rng.random() * 0.34,
        "has_brim": (idx % 2 == 0),
        "has_pack": (idx % 3 == 0),
        "height_scale": 0.92 + rng.random() * 0.14,
        "is_player": False,
    }


def _block_loop_waypoints(gx, gz, rng):
    """Lager en naturlig fotgjengerrute langs gatene rundt et kvartal (eller to nabokvartaler)."""
    # Gater ligger ved x = k * 32 og z = m * 32 (klar bredde >= 12 m)
    x_west = max(2.5, gx * CELL_SIZE + rng.uniform(-2.6, 2.6))
    x_east = min(CITY_SIZE - 2.5, (gx + 1) * CELL_SIZE + rng.uniform(-2.6, 2.6))
    z_south = max(2.5, gz * CELL_SIZE + rng.uniform(-2.6, 2.6))
    z_north = min(CITY_SIZE - 2.5, (gz + 1) * CELL_SIZE + rng.uniform(-2.6, 2.6))

    # Utvid enkelte ruter over 2 kvartaler for mer dynamisk bytrafikk
    if rng.random() < 0.45 and gx + 2 < GRID_N:
        x_east = (gx + 2) * CELL_SIZE + rng.uniform(-2.2, 2.2)
    elif rng.random() < 0.45 and gz + 2 < GRID_N:
        z_north = (gz + 2) * CELL_SIZE + rng.uniform(-2.2, 2.2)

    pts = [
        (x_west, z_south),
        (x_east, z_south),
        (x_east, z_north),
        (x_west, z_north),
    ]
    if rng.random() < 0.5:
        pts.reverse()
    rot = rng.randint(0, 3)
    pts = pts[rot:] + pts[:rot]
    return pts


def create_city_npcs(city, count=NUM_OUTDOOR_NPCS, seed=2026):
    """Oppretter 120 innbyggere jevnt fordelt over hele 32x32-storbyen + noen rett ved start."""
    rng = random.Random(seed + 777)
    npcs = []

    # 1. Stratifikasjon over 10 x 11 = 110 sektorer saa HELE den 1 024-bygninger store byen har liv
    sec_x = 10
    sec_z = 11
    npc_id = 0
    for sz in range(sec_z):
        for sx in range(sec_x):
            if npc_id >= count - 10:
                break
            gx = min(GRID_N - 1, int((sx + rng.uniform(0.1, 0.9)) * (GRID_N / sec_x)))
            gz = min(GRID_N - 1, int((sz + rng.uniform(0.1, 0.9)) * (GRID_N / sec_z)))
            wps = _block_loop_waypoints(gx, gz, rng)
            name = f"{FIRST_NAMES[npc_id % len(FIRST_NAMES)]}"
            max_hp = rng.choice((65, 75, 80, 90, 100))
            brave = rng.random() < 0.45
            npcs.append(
                CitizenNPC(
                    npc_id=npc_id,
                    name=name,
                    waypoints=wps,
                    speed=rng.uniform(1.65, 2.35),
                    style=_make_style(npc_id, rng),
                    max_hp=max_hp,
                    brave=brave,
                    indoor=False,
                    rng=random.Random(rng.randint(1, 999999)),
                )
            )
            npc_id += 1

    # 2. De siste 10 innbyggerne plasseres i og rundt sentrumskvartalene (15..17, 15..17)
    # slik at spilleren umiddelbart ser flere folk paa hovedgaten ved oppstart!
    b0 = city.get_building(SPAWN_GX, SPAWN_GZ)
    st_z = SPAWN_GZ * CELL_SIZE
    center_routes = [
        [(b0.cx - 8.5, st_z + 3.2), (b0.cx + 9.5, st_z + 3.2), (b0.cx + 9.5, st_z - 3.2), (b0.cx - 8.5, st_z - 3.2)],
        [(b0.cx + 5.5, st_z + 4.4), (b0.cx - 11.0, st_z + 4.4), (b0.cx - 16.0, st_z + 18.0), (b0.cx - 16.0, st_z - 3.0)],
        [(b0.cx - 14.0, st_z - 2.6), (b0.cx + 16.0, st_z - 2.6), (b0.cx + 16.0, st_z + 16.0), (b0.cx - 14.0, st_z + 3.6)],
        [(b0.cx + 15.8, st_z - 12.0), (b0.cx + 15.8, st_z + 20.0), (b0.cx + 22.0, st_z + 20.0), (b0.cx + 22.0, st_z - 12.0)],
    ]
    while npc_id < count:
        idx_local = npc_id - (count - 10)
        if idx_local < len(center_routes):
            wps = center_routes[idx_local]
        else:
            gx = SPAWN_GX + rng.randint(-2, 2)
            gz = SPAWN_GZ + rng.randint(-2, 2)
            wps = _block_loop_waypoints(max(0, min(GRID_N - 1, gx)), max(0, min(GRID_N - 1, gz)), rng)
        name = FIRST_NAMES[npc_id % len(FIRST_NAMES)]
        max_hp = rng.choice((70, 80, 90, 100))
        brave = (idx_local % 2 == 1)
        npcs.append(
            CitizenNPC(
                npc_id=npc_id,
                name=name,
                waypoints=wps,
                speed=rng.uniform(1.70, 2.25),
                style=_make_style(npc_id, rng),
                max_hp=max_hp,
                brave=brave,
                indoor=False,
                rng=random.Random(rng.randint(1, 999999)),
            )
        )
        npc_id += 1

    return npcs


def create_indoor_npcs(building, floor_num):
    """Deterministisk 1–2 innendors beboere for et gitt bygg og etasje."""
    seed = hash_int(building.gx, building.gz, floor_num * 911 + 55)
    rng = random.Random(seed)
    n_res = 1 if (seed & 1) == 0 else 2
    out = []
    routes = (
        [(-3.6, -2.6), (1.8, -2.6), (1.8, 2.8), (-3.6, 2.8)],
        [(2.6, 2.5), (-3.8, 2.5), (-3.8, -0.8), (2.6, -0.8)],
    )
    for i in range(n_res):
        idx = (seed + i * 7) % len(FIRST_NAMES)
        name = FIRST_NAMES[idx]
        max_hp = rng.choice((60, 75, 85))
        npc = CitizenNPC(
            npc_id=10000 + building.bid * 10 + floor_num * 2 + i,
            name=name,
            waypoints=routes[i % len(routes)],
            speed=1.35 + rng.random() * 0.4,
            style=_make_style(idx + i, rng),
            max_hp=max_hp,
            brave=(i == 1),
            indoor=True,
            rng=random.Random(rng.randint(1, 999999)),
        )
        out.append(npc)
    return out
