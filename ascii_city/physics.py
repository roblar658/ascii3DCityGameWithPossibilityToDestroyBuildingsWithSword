"""3D-spillerfysikk med hopping, HP, vanlig sverdhogg og 10x Super Sverd-virvelangrep."""

import math


class Particle3D:
    """3D-partikkel i ASCII (stov ved hopp, gnister ved sverdtreff, eller flygende murstein ved rasering)."""

    __slots__ = ("x", "y", "z", "vx", "vy", "vz", "life", "max_life", "radius", "bright")

    def __init__(self, x, y, z, vx, vy, vz, life=0.35, radius=0.14, bright=False):
        self.x = x
        self.y = y
        self.z = z
        self.vx = vx
        self.vy = vy
        self.vz = vz
        self.life = life
        self.max_life = life
        self.radius = radius
        self.bright = bright


class PlayerPhysics:
    """Styrer spillerens 3D-bevegelse, kollisjon, hopping, HP, sverd og 10x Super Sverd-virvelangrep."""

    RADIUS = 0.34
    HEIGHT = 2.15
    STEP_HEIGHT = 0.30
    GRAVITY = -23.5
    JUMP_SPEED = 9.2
    WALK_SPEED = 6.2
    SPRINT_SPEED = 9.8
    ACCEL_GROUND = 46.0
    ACCEL_AIR = 20.0
    FRICTION_GROUND = 16.0
    COYOTE_TIME = 0.11
    JUMP_BUFFER_TIME = 0.12

    SWORD_SWING_DUR = 0.28
    SWORD_COOLDOWN = 0.38
    SWORD_RANGE = 2.75

    # 10x Super Sverd-virvelangrep
    WHIRL_DUR = 1.25          # 3 fulle lynraske 360-graders virvler!
    WHIRL_COOLDOWN = 2.40
    WHIRL_SWORD_SCALE = 10.0  # 10 ganger stoerre sverd (13.8 m blad!)
    WHIRL_DEMOLISH_RADIUS = 16.5  # Raserer alle bygninger innenfor 10x-sverdets sveip
    WHIRL_NPC_RANGE = 15.2    # Treffer alle fiender/NPC-er i hele 10x-sverdets radius

    def __init__(self, start_x, start_y, start_z):
        self.start_pos = (start_x, start_y, start_z)
        self.style = {
            "coat_alb": 0.28,
            "pants_alb": 0.16,
            "scarf_alb": 0.96,
            "hat_alb": 0.30,
            "has_brim": True,
            "has_pack": True,
            "height_scale": 1.0,
            "is_player": True,
            "has_sword": True,
        }
        self.reset()

    def reset(self):
        self.x, self.y, self.z = self.start_pos
        self.vx = 0.0
        self.vy = 0.0
        self.vz = 0.0
        self.facing_x = 0.35
        self.facing_z = 0.94
        self.on_ground = True
        self.ground_y = self.y
        self.coyote_timer = 0.0
        self.jump_buffer = 0.0
        self.walk_phase = 0.0
        self.idle_time = 0.0
        self.squash = 1.0
        self.jump_count = 0

        # Helse (HP) og sverd
        self.max_hp = 100
        self.hp = 100
        self.alive = True
        self.hurt_timer = 0.0
        self.regen_delay = 0.0
        self.regen_accum = 0.0
        self.sword_timer = 0.0
        self.sword_cd = 0.0
        self.sword_hit_done = False

        # Super Sverd-virvelangrep (10x sverd)
        self.whirl_timer = 0.0
        self.whirl_cd = 0.0
        self.whirl_angle = 0.0
        self.whirl_hit_ids = set()
        self.whirl_demolish_done = False
        self.pending_demolish_event = False
        self.whirl_spark_accum = 0.0

        self.kills = 0
        self.last_combat_msg = ""
        self.combat_msg_timer = 0.0

        self.dust = []

    def teleport(self, x, y, z, facing_x=None, facing_z=None):
        self.x = x
        self.y = y
        self.z = z
        self.vx = 0.0
        self.vy = 0.0
        self.vz = 0.0
        self.ground_y = y
        self.on_ground = True
        if facing_x is not None and facing_z is not None:
            fl = math.hypot(facing_x, facing_z) or 1.0
            self.facing_x = facing_x / fl
            self.facing_z = facing_z / fl
        self.dust.clear()

    def request_jump(self):
        if self.alive:
            self.jump_buffer = self.JUMP_BUFFER_TIME

    def request_sword_swing(self):
        if not self.alive or self.sword_cd > 0.0 or self.whirl_timer > 0.0:
            return False
        self.sword_timer = self.SWORD_SWING_DUR
        self.sword_cd = self.SWORD_COOLDOWN
        self.sword_hit_done = False
        self.vx += self.facing_x * 2.2
        self.vz += self.facing_z * 2.2
        return True

    def request_whirlwind(self):
        """Starter 10x Super Sverd-virvelangrep som raserer bygningene rundt!"""
        if not self.alive or self.whirl_cd > 0.0 or self.whirl_timer > 0.0:
            return False
        self.sword_timer = 0.0
        self.whirl_timer = self.WHIRL_DUR
        self.whirl_cd = self.WHIRL_COOLDOWN
        self.whirl_angle = math.atan2(self.facing_x, self.facing_z)
        self.whirl_hit_ids = set()
        self.whirl_demolish_done = False
        self.pending_demolish_event = False
        self.whirl_spark_accum = 0.0
        self.squash = 1.22
        self.spawn_sparks(self.x, self.y + 1.3, self.z, count=10)
        self.last_combat_msg = "SUPER SVERD-VIRVELANGREP (10x SVERD)!"
        self.combat_msg_timer = 3.2
        return True

    def current_whirl_scale(self):
        """Returnerer gjeldende sverdskala (1.0 vanlig -> 10.0 under hovedvirvelen)."""
        if self.whirl_timer <= 0.0:
            return 1.0
        prog = 1.0 - (self.whirl_timer / self.WHIRL_DUR)
        if prog < 0.12:
            t = prog / 0.12
            return 1.0 + (self.WHIRL_SWORD_SCALE - 1.0) * (t * t * (3.0 - 2.0 * t))
        if prog > 0.86:
            t = (1.0 - prog) / 0.14
            return 1.0 + (self.WHIRL_SWORD_SCALE - 1.0) * (t * t * (3.0 - 2.0 * t))
        return self.WHIRL_SWORD_SCALE

    def take_damage(self, dmg, knock_dx, knock_dz):
        if not self.alive:
            return
        # Halvert skade under aktiv super-virvel!
        if self.whirl_timer > 0.0:
            dmg = max(1, int(dmg * 0.4))
        self.hp = max(0, self.hp - int(max(1, dmg)))
        self.hurt_timer = 0.35
        self.regen_delay = 4.5
        self.squash = 0.82
        kl = math.hypot(knock_dx, knock_dz) or 1.0
        self.vx += (knock_dx / kl) * 4.2
        self.vz += (knock_dz / kl) * 4.2
        self.spawn_sparks(self.x, self.y + 1.2, self.z, count=5)
        self.last_combat_msg = f"Du tok -{dmg} HP skade! ({self.hp}/{self.max_hp} HP)"
        self.combat_msg_timer = 2.6
        if self.hp <= 0:
            self.alive = False
            self.whirl_timer = 0.0
            self.last_combat_msg = "Du ble slaaatt ut! Trykk [R] for aa reise deg opp igjen."
            self.combat_msg_timer = 8.0

    def spawn_dust(self, count=5, strength=1.0):
        for i in range(count):
            ang = (i / max(1, count)) * (2.0 * math.pi) + self.idle_time * 3.1
            spd = (0.7 + 0.5 * ((i * 37) % 5) / 4.0) * strength
            self.dust.append(
                Particle3D(
                    self.x + math.cos(ang) * 0.22,
                    self.y + 0.08,
                    self.z + math.sin(ang) * 0.22,
                    math.cos(ang) * spd,
                    0.55 * strength,
                    math.sin(ang) * spd,
                    life=0.34,
                    radius=0.14 + 0.04 * (i % 2),
                    bright=False,
                )
            )

    def spawn_sparks(self, sx, sy, sz, count=7):
        for i in range(count):
            ang = (i / max(1, count)) * (2.0 * math.pi) + self.idle_time * 7.3
            spd = 2.2 + 1.8 * ((i * 29) % 5) / 4.0
            self.dust.append(
                Particle3D(
                    sx, sy, sz,
                    math.cos(ang) * spd,
                    1.2 + 1.6 * ((i * 17) % 4) / 3.0,
                    math.sin(ang) * spd,
                    life=0.28,
                    radius=0.11,
                    bright=True,
                )
            )

    def spawn_demolition_burst(self, buildings):
        """Sender ut skyer av 3D ASCII-murstein, stov og gnister fra raserte bygninger."""
        for idx_b, b in enumerate(buildings[:6]):
            for i in range(10):
                ang = (i / 10.0) * (2.0 * math.pi) + idx_b * 0.7
                rad_off = 1.5 + (i % 3) * 2.2
                px_d = b.cx + math.cos(ang) * min(b.hx * 0.75, rad_off)
                pz_d = b.cz + math.sin(ang) * min(b.hz * 0.75, rad_off)
                py_d = 1.4 + (i % 4) * 2.1
                is_bright = (i % 3 == 0)
                self.dust.append(
                    Particle3D(
                        px_d, py_d, pz_d,
                        math.cos(ang) * (2.8 + (i % 3) * 1.4),
                        3.5 + (i % 4) * 1.6,
                        math.sin(ang) * (2.8 + (i % 3) * 1.4),
                        life=0.95 + (i % 3) * 0.22,
                        radius=(0.24 if is_bright else 0.55),
                        bright=is_bright,
                    )
                )

    def _check_sword_hits(self, npcs):
        hits = []
        base_dmg = 34 if not self.on_ground else 25
        for npc in npcs:
            if not npc.alive:
                continue
            dx = npc.x - self.x
            dz = npc.z - self.z
            d = math.hypot(dx, dz)
            if d > self.SWORD_RANGE or abs(npc.y - self.y) > 1.7:
                continue
            dot = (dx * self.facing_x + dz * self.facing_z) / d if d > 1e-4 else 1.0
            if dot >= -0.15 or d < 1.1:
                if npc.take_damage(base_dmg, dx, dz):
                    self.spawn_sparks(npc.x, npc.y + 1.25, npc.z, count=7)
                    hits.append((npc, base_dmg))
                    if not npc.alive:
                        self.kills += 1
        if hits:
            n0, dmg0 = hits[0]
            if not n0.alive:
                self.last_combat_msg = f"Sverdtreff paa {n0.name} (-{dmg0} HP) — slaaatt ut!"
            else:
                self.last_combat_msg = f"Sverdtreff paa {n0.name}: -{dmg0} HP ({n0.hp}/{n0.max_hp} HP)"
            self.combat_msg_timer = 3.0
        return hits

    def _check_whirl_hits(self, npcs):
        """10x sverd-virvelen treffer ALLE NPC-er i 360 grader ut til 15.2 meter med massiv skade."""
        dmg = 85
        for npc in npcs:
            if not npc.alive or npc.npc_id in self.whirl_hit_ids:
                continue
            dx = npc.x - self.x
            dz = npc.z - self.z
            d = math.hypot(dx, dz)
            if d <= self.WHIRL_NPC_RANGE and abs(npc.y - self.y) <= 3.5:
                self.whirl_hit_ids.add(npc.npc_id)
                if npc.take_damage(dmg, dx, dz):
                    # Ekstra kraftig tilbakeslag fra 10x-sverdet!
                    kl = max(1e-4, d)
                    npc.vx = (dx / kl) * 11.5
                    npc.vz = (dz / kl) * 11.5
                    self.spawn_sparks(npc.x, npc.y + 1.3, npc.z, count=8)
                    if not npc.alive:
                        self.kills += 1

    def support_height_under(self, x, z, max_y, colliders):
        best_y = 0.0
        r = self.RADIUS * 0.92
        for x0, y0, z0, x1, y1, z1 in colliders:
            if y1 <= max_y + 1e-4 and (x + r > x0) and (x - r < x1) and (z + r > z0) and (z - r < z1):
                if y1 > best_y:
                    best_y = y1
        return best_y

    def _resolve_horizontal(self, nx, nz, colliders, bounds, npcs):
        r = self.RADIUS
        min_x, max_x, min_z, max_z = bounds
        nx = max(min_x, min(max_x, nx))
        nz = max(min_z, min(max_z, nz))

        foot_y = self.y
        step_up_y = foot_y

        for _ in range(2):
            for x0, y0, z0, x1, y1, z1 in colliders:
                if foot_y >= y1 - 1e-3 or (foot_y + self.HEIGHT) <= y0 + 1e-3:
                    continue
                if (nx + r > x0) and (nx - r < x1) and (nz + r > z0) and (nz - r < z1):
                    if self.on_ground and (y1 - foot_y) <= self.STEP_HEIGHT:
                        if y1 > step_up_y:
                            step_up_y = y1
                        continue
                    pen_left = (nx + r) - x0
                    pen_right = x1 - (nx - r)
                    pen_front = (nz + r) - z0
                    pen_back = z1 - (nz - r)
                    m = min(pen_left, pen_right, pen_front, pen_back)
                    if m == pen_left:
                        nx = x0 - r
                        if self.vx > 0.0:
                            self.vx = 0.0
                    elif m == pen_right:
                        nx = x1 + r
                        if self.vx < 0.0:
                            self.vx = 0.0
                    elif m == pen_front:
                        nz = z0 - r
                        if self.vz > 0.0:
                            self.vz = 0.0
                    else:
                        nz = z1 + r
                        if self.vz < 0.0:
                            self.vz = 0.0

            for npc in npcs:
                if not npc.alive:
                    continue
                if foot_y < npc.y + npc.HEIGHT - 0.15 and (foot_y + self.HEIGHT) > npc.y + 0.15:
                    dx = nx - npc.x
                    dz = nz - npc.z
                    d = math.hypot(dx, dz)
                    min_d = r + npc.RADIUS + 0.04
                    if 1e-5 < d < min_d:
                        push = min_d - d
                        nx += (dx / d) * push
                        nz += (dz / d) * push

        nx = max(min_x, min(max_x, nx))
        nz = max(min_z, min(max_z, nz))
        return nx, nz, step_up_y

    def step(self, dt, move_right, move_fwd, sprint, jump_held, cam_right, cam_fwd, colliders, bounds, nearby_npcs=()):
        dt = min(0.05, max(0.001, dt))
        self.idle_time += dt

        if self.hurt_timer > 0.0:
            self.hurt_timer = max(0.0, self.hurt_timer - dt)
        if self.combat_msg_timer > 0.0:
            self.combat_msg_timer = max(0.0, self.combat_msg_timer - dt)
            if self.combat_msg_timer <= 0.0:
                self.last_combat_msg = ""

        if self.alive and self.hp < self.max_hp:
            if self.regen_delay > 0.0:
                self.regen_delay = max(0.0, self.regen_delay - dt)
            else:
                self.regen_accum += 3.5 * dt
                if self.regen_accum >= 1.0:
                    gain = int(self.regen_accum)
                    self.hp = min(self.max_hp, self.hp + gain)
                    self.regen_accum -= gain

        # Vanlig sverdhogg
        if self.sword_cd > 0.0:
            self.sword_cd = max(0.0, self.sword_cd - dt)
        if self.sword_timer > 0.0:
            self.sword_timer = max(0.0, self.sword_timer - dt)
            progress = 1.0 - (self.sword_timer / self.SWORD_SWING_DUR)
            if not self.sword_hit_done and progress >= 0.30:
                self.sword_hit_done = True
                self._check_sword_hits(nearby_npcs)

        # 10x Super Sverd-virvelangrep
        if self.whirl_cd > 0.0:
            self.whirl_cd = max(0.0, self.whirl_cd - dt)
        if self.whirl_timer > 0.0:
            self.whirl_timer = max(0.0, self.whirl_timer - dt)
            prog = 1.0 - (self.whirl_timer / self.WHIRL_DUR)
            # 3 fulle 360-graders omdreininger!
            self.whirl_angle += (6.0 * math.pi / self.WHIRL_DUR) * dt
            self.facing_x = math.sin(self.whirl_angle)
            self.facing_z = math.cos(self.whirl_angle)

            if prog >= 0.16:
                self._check_whirl_hits(nearby_npcs)
                if not self.whirl_demolish_done:
                    self.whirl_demolish_done = True
                    self.pending_demolish_event = True

            # Kontinuerlige gnister langs den 13.8 m lange sverdspissen!
            self.whirl_spark_accum += dt
            if self.whirl_spark_accum >= 0.06 and len(self.dust) < 60:
                self.whirl_spark_accum = 0.0
                tip_r = 1.38 * self.current_whirl_scale()
                sx_t = self.x + self.facing_x * tip_r
                sz_t = self.z + self.facing_z * tip_r
                self.dust.append(
                    Particle3D(
                        sx_t, self.y + 1.45, sz_t,
                        self.facing_z * 3.5,
                        1.8,
                        -self.facing_x * 3.5,
                        life=0.35,
                        radius=0.22,
                        bright=True,
                    )
                )

        # Oppdater partikler (stov, gnister og raserte murstein)
        if self.dust:
            alive_p = []
            for p in self.dust:
                p.life -= dt
                if p.life > 0.0:
                    p.x += p.vx * dt
                    p.y += p.vy * dt
                    p.z += p.vz * dt
                    p.vy -= (6.5 if p.bright else 8.0) * dt
                    if p.y < 0.08:
                        p.y = 0.08
                        p.vy *= -0.25
                        p.vx *= 0.65
                        p.vz *= 0.65
                    alive_p.append(p)
            self.dust = alive_p

        self.squash += (1.0 - self.squash) * min(1.0, dt * 11.0)

        if not self.alive:
            drag = math.exp(-10.0 * dt)
            self.vx *= drag
            self.vz *= drag
            return

        rx, rz = cam_right[0], cam_right[2]
        rl = math.hypot(rx, rz) or 1.0
        rx, rz = rx / rl, rz / rl

        fx, fz = cam_fwd[0], cam_fwd[2]
        fl = math.hypot(fx, fz) or 1.0
        fx, fz = fx / fl, fz / fl

        dir_x = rx * move_right + fx * move_fwd
        dir_z = rz * move_right + fz * move_fwd
        dlen = math.hypot(dir_x, dir_z)
        if dlen > 1e-5:
            dir_x /= dlen
            dir_z /= dlen
            if self.whirl_timer <= 0.0:
                blend = min(1.0, dt * 14.0)
                self.facing_x += (dir_x - self.facing_x) * blend
                self.facing_z += (dir_z - self.facing_z) * blend
                fl2 = math.hypot(self.facing_x, self.facing_z) or 1.0
                self.facing_x /= fl2
                self.facing_z /= fl2

        max_spd = self.SPRINT_SPEED if sprint else self.WALK_SPEED
        if self.whirl_timer > 0.0:
            max_spd *= 0.65
        target_vx = dir_x * max_spd
        target_vz = dir_z * max_spd

        if self.on_ground:
            if dlen > 1e-5:
                accel = self.ACCEL_GROUND * dt
                self.vx += max(-accel, min(accel, target_vx - self.vx))
                self.vz += max(-accel, min(accel, target_vz - self.vz))
            else:
                drag = math.exp(-self.FRICTION_GROUND * dt)
                self.vx *= drag
                self.vz *= drag
                if abs(self.vx) < 0.02:
                    self.vx = 0.0
                if abs(self.vz) < 0.02:
                    self.vz = 0.0
        else:
            if dlen > 1e-5:
                accel = self.ACCEL_AIR * dt
                self.vx += max(-accel, min(accel, target_vx - self.vx))
                self.vz += max(-accel, min(accel, target_vz - self.vz))
            else:
                air_drag = math.exp(-3.2 * dt)
                self.vx *= air_drag
                self.vz *= air_drag

        if self.on_ground:
            self.coyote_timer = self.COYOTE_TIME
        else:
            self.coyote_timer = max(0.0, self.coyote_timer - dt)

        if self.jump_buffer > 0.0:
            self.jump_buffer = max(0.0, self.jump_buffer - dt)
            if self.coyote_timer > 0.0:
                self.vy = self.JUMP_SPEED + (0.65 if sprint else 0.0)
                self.on_ground = False
                self.coyote_timer = 0.0
                self.jump_buffer = 0.0
                self.squash = 1.24
                self.jump_count += 1
                self.spawn_dust(count=5, strength=1.1)

        if not jump_held and self.vy > 3.2:
            self.vy *= math.exp(-9.5 * dt)

        new_x, new_z, stepped_y = self._resolve_horizontal(
            self.x + self.vx * dt,
            self.z + self.vz * dt,
            colliders,
            bounds,
            nearby_npcs,
        )
        self.x = new_x
        self.z = new_z
        if stepped_y > self.y and self.on_ground:
            self.y = stepped_y

        prev_y = self.y
        self.vy += self.GRAVITY * dt
        new_y = prev_y + self.vy * dt

        if self.vy > 0.0:
            r = self.RADIUS * 0.9
            for x0, y0, z0, x1, y1, z1 in colliders:
                if (self.x + r > x0) and (self.x - r < x1) and (self.z + r > z0) and (self.z - r < z1):
                    if prev_y + self.HEIGHT <= y0 + 0.05 and new_y + self.HEIGHT > y0:
                        new_y = y0 - self.HEIGHT
                        self.vy = 0.0

        support_y = self.support_height_under(self.x, self.z, prev_y + 0.06, colliders)
        was_airborne = not self.on_ground

        if new_y <= support_y:
            impact = -self.vy
            self.y = support_y
            self.vy = 0.0
            self.on_ground = True
            if was_airborne and impact > 4.2:
                self.squash = max(0.76, 1.0 - min(0.24, impact * 0.022))
                self.spawn_dust(count=6, strength=min(1.4, impact * 0.13))
        else:
            self.y = new_y
            self.on_ground = False

        self.ground_y = self.support_height_under(self.x, self.z, self.y + 0.05, colliders)

        horiz_spd = math.hypot(self.vx, self.vz)
        if self.on_ground and horiz_spd > 0.12:
            self.walk_phase += horiz_spd * dt * 2.5
        elif not self.on_ground:
            self.walk_phase += dt * 3.0
        else:
            self.walk_phase *= math.exp(-8.0 * dt)
