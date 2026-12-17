"""generator.py - traffic made up on the spot, the same every time it is asked for.

    Used by sources/mock.py; not run on its own. Scenario files are in surveillance/scenarios
    and their format is described in SURVEILLANCE.md.

WHAT THIS IS FOR. M-Air does not yet have a feed from its own receivers, and a test that depends
on what happened to be flying over Ann Arbor that afternoon cannot be run twice. This makes
traffic instead: a steady background (so many aircraft an hour of each type, coming in at the
edge of the box and leaving at the edge), aircraft on written routes, and intruders placed on
purpose relative to the drone being flown (mock/encounters.py).

THE SAME SEED GIVES THE SAME TRAFFIC, and three things are done on purpose to make that true:

    TIME MOVES IN FIXED STEPS. advance(t) takes as many half-second steps as fit, however often
    and however irregularly it is called. So the traffic at t = 60 s is the same whether it was
    asked for once a second, once every five, or once at the end.

    EVERY AIRCRAFT HAS ITS OWN RANDOM NUMBERS, seeded from the scenario's seed, the line of the
    scenario it came from and its number on that line. Adding a line of traffic to a scenario,
    or an encounter, does not change a single aircraft that was already there.

    NOTHING READS A CLOCK. The time is given, by the caller, in simulated seconds.

WHAT COMES OUT. states() is one plain dict for each aircraft, in longitude, latitude and height
above the landscape's own datum, with speed, true track and climb rate. An aircraft that
broadcasts Remote ID is not reported as it IS but as it last SAID it was: one message a second,
each with a position error drawn inside the bound Part 89 allows. Turning these into tracks, with
the altitudes a transponder would really report, is sources/mock.py's job.

WHAT IT NEVER DOES. It does not know about the level, its frame, or the geoid; it does not read
a clock or the network; and it does not send anything anywhere. It is arithmetic on a list.
"""

import math
import random

from . import geo
from . import profiles

TICK_S = 0.5                  # the fixed step; every time that matters is a multiple of it
G = 9.80665
LEAVE_MARGIN_M = 3000.0       # how far outside the box an aircraft goes before it is dropped
DEFAULT_WARMUP_S = 1800.0     # background traffic is run this long before t = 0, so the sky is
#                               already populated when the scenario starts
RID_INTERVAL_S = 1.0          # one Remote ID message a second, the Part 89 minimum
RID_HORIZONTAL_95_M = 10.0    # default position error (95 %), well inside the 30.48 m bound
RID_VERTICAL_95_M = 15.0      # default altitude error (95 %), inside the 45.72 m bound
RID_ERROR_MEMORY = 0.95       # how much of one second's error carries to the next: GNSS error
#                               wanders, it does not jump about independently every second
SCENARIO_FORMAT = "maircorridor-scenario/1"


def _clamp(value, low, high):
    return low if value < low else high if value > high else value


class Vehicle:
    """One generated aircraft: where it is, and the route it is following."""

    def __init__(self, serial, spec, start, rng, born):
        self.serial = serial
        self.spec = spec
        self.rng = rng
        self.born = born
        self.lon, self.lat, self.alt = start["lon"], start["lat"], start["alt"]
        self.speed, self.track = start["speed"], start["track"] % 360.0
        self.climb = float(start.get("climb", 0.0))
        self.cruise = start.get("cruise", max(start["speed"], 1.0))
        self.route = list(start.get("route") or [])
        self.leg = 0
        self.leg_from = (self.lon, self.lat)
        self.straight_until = start.get("straight_until")     # an intruder on a fixed course
        self.operator = start.get("operator")
        self.encounter_id = start.get("encounter_id")
        self.done = False
        self.said = None              # the last Remote ID message, for a type that sends them
        self.error = None             # (north, east, up) error carried between messages
        self.icao24 = start.get("icao24") or "~%06x" % (0xF00000 + serial % 0xFFFFF)
        prefix = spec.get("callsign")
        self.callsign = start.get("callsign") or (
            None if not prefix else "%s%0*d" % (prefix, 8 - len(prefix),
                                                serial % 10 ** (8 - len(prefix))))
        self.uas_id = None
        if spec["surveillance"] == "rid":
            self.uas_id = start.get("uas_id") or "SIM" + "".join(
                rng.choice("0123456789ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(12))

    # ---- moving ------------------------------------------------------------------------------
    def step(self, dt, t):
        if self.straight_until is not None:
            self.lon, self.lat = geo.move(self.lon, self.lat, self.track, self.speed * dt)
            self.alt += self.climb * dt
            self.done = t >= self.straight_until
            return
        if self.leg >= len(self.route):
            self.done = True
            return
        spec = self.spec
        lon1, lat1, alt1, leg_speed = self.route[self.leg]
        north, east = geo.offset(self.lon, self.lat, lon1, lat1)
        away = math.hypot(north, east)
        capture = spec["capture_m"]
        # A leg that goes nowhere across the ground is a climb or a descent on the spot.
        vertical = geo.distance(self.leg_from[0], self.leg_from[1], lon1, lat1) <= capture
        if vertical:
            if abs(alt1 - self.alt) <= 0.5:
                return self._next_leg()
        else:
            # Reached, or gone past: the second test stops an aircraft that turns too wide to
            # hit a waypoint from circling it for ever.
            fn, fe = geo.offset(self.leg_from[0], self.leg_from[1], lon1, lat1)
            if away <= capture or fn * north + fe * east <= 0.0:
                return self._next_leg()

        target = 0.0 if vertical else (self.cruise if leg_speed is None else leg_speed)
        limit = spec["accel_ms2"] * dt
        self.speed += _clamp(target - self.speed, -limit, limit)

        if not vertical:
            rate = min(spec["max_turn_deg_s"],
                       math.degrees(G * math.tan(math.radians(spec["max_bank_deg"]))
                                    / max(self.speed, 1.0)))
            want = math.degrees(math.atan2(east, north))
            self.track = (self.track + _clamp(geo.turn(self.track, want),
                                              -rate * dt, rate * dt)) % 360.0

        # Height changes evenly along the leg, as fast as needed and no faster than allowed.
        seconds_left = 2.0 if vertical else max(2.0, away / max(self.speed, 1.0))
        self.climb = _clamp((alt1 - self.alt) / seconds_left,
                            -spec["max_descent_ms"], spec["max_climb_ms"])
        self.alt += self.climb * dt
        self.lon, self.lat = geo.move(self.lon, self.lat, self.track, self.speed * dt)

    def _next_leg(self):
        self.leg_from = (self.route[self.leg][0], self.route[self.leg][1])
        self.leg += 1
        if self.leg >= len(self.route):
            self.done = True

    # ---- Remote ID ---------------------------------------------------------------------------
    def say(self, t, horizontal_95, vertical_95):
        """Broadcast: the position as this drone's own GNSS has it, which is not quite right."""
        sh = horizontal_95 / 2.448        # 95 % of a 2D normal error lies within 2.448 sigma
        sv = vertical_95 / 1.960          # and of a 1D one within 1.960 sigma
        fresh = (self.rng.gauss(0.0, sh), self.rng.gauss(0.0, sh), self.rng.gauss(0.0, sv))
        if self.error is None:
            self.error = fresh
        else:
            keep, new = RID_ERROR_MEMORY, math.sqrt(1.0 - RID_ERROR_MEMORY ** 2)
            self.error = tuple(keep * e + new * f for e, f in zip(self.error, fresh))
        lon, lat = geo.move(self.lon, self.lat, 0.0, self.error[0])
        lon, lat = geo.move(lon, lat, 90.0, self.error[1])
        self.said = {"t": t, "lon": lon, "lat": lat, "alt": self.alt + self.error[2],
                     "speed": self.speed, "track": self.track, "climb": self.climb,
                     "horizontal_95_m": horizontal_95, "vertical_95_m": vertical_95,
                     "true": {"lon": self.lon, "lat": self.lat, "alt": self.alt}}
        return self.said


class Generator:
    """A scenario, running. Give it the time with advance(t); read the traffic with states()."""

    def __init__(self, scenario, box=None, seed=None):
        if scenario.get("format") not in (None, SCENARIO_FORMAT):
            raise ValueError("this is '%s', not a %s file" % (scenario.get("format"),
                                                              SCENARIO_FORMAT))
        self.scenario = scenario
        self.name = scenario.get("name") or "unnamed scenario"
        self.seed = scenario.get("seed", 0) if seed is None else seed
        box = scenario.get("box") or box
        if not box or len(box) != 4:
            raise ValueError("a scenario needs a box (west, south, east, north), its own or the "
                             "landscape's")
        self.box = tuple(float(v) for v in box)
        self.sites = scenario.get("sites") or {}
        rid = scenario.get("remote_id") or {}
        self.rid_h95 = float(rid.get("horizontal_accuracy_m_95", RID_HORIZONTAL_95_M))
        self.rid_v95 = float(rid.get("vertical_accuracy_m_95", RID_VERTICAL_95_M))

        # Each line of background traffic keeps its own arrivals, on its own random numbers.
        self.lines = []
        for index, entry in enumerate(scenario.get("background") or []):
            spec = profiles.spec_for(entry)
            per_hour = float(entry.get("per_hour", 0.0))
            if per_hour < 0.0:
                raise ValueError("per_hour cannot be negative (%s)" % spec["type"])
            self.lines.append({"index": index, "spec": spec, "rate": per_hour / 3600.0,
                               "site": profiles.site_for(entry, spec, self.sites),
                               "rng": random.Random("%s/line/%d" % (self.seed, index)),
                               "count": 0, "next": None})

        self.scripted = []
        for index, entry in enumerate(scenario.get("aircraft") or []):
            spec = profiles.spec_for(entry)
            route = entry.get("route") or []
            if len(route) < 2 or any(len(p) < 3 for p in route):
                raise ValueError("a scripted aircraft needs a route of at least two "
                                 "[lon, lat, height_m] points")
            self.scripted.append({"index": index, "entry": entry, "spec": spec,
                                  "start": float(entry.get("start_s", 0.0)), "made": False})

        self.encounters = []
        for index, entry in enumerate(scenario.get("encounters") or []):
            spec = profiles.spec_for(dict(entry, type=entry.get("type", "ga_transit")))
            self.encounters.append({"index": index, "entry": entry, "spec": spec,
                                    "start": float(entry.get("start_s", 0.0)), "made": False})

        warmup = float(scenario.get("warmup_s", DEFAULT_WARMUP_S if self.lines else 0.0))
        self.steps = -int(round(max(0.0, warmup) / TICK_S))    # steps taken, counted from t = 0
        self.vehicles = []
        self.serial = 0
        self.ownship = None
        self.messages = []            # Remote ID messages said since they were last taken
        self.waiting = []             # encounters whose time has come with no ownship to place by
        for line in self.lines:
            line["next"] = self.t + self._gap(line)
        self.advance(0.0)
        if self.steps == 0:
            self._arrivals(0.0)       # no warm-up ran, so what starts at t = 0 starts here
        self.messages = []            # what was said while warming up was heard by no one

    # ---- time --------------------------------------------------------------------------------
    @property
    def t(self):
        """Simulated seconds. A whole number of steps, so it never drifts."""
        return self.steps * TICK_S

    def advance(self, t):
        """Run forward to time t, in fixed steps. Going backwards does nothing."""
        while (self.steps + 1) * TICK_S <= t + 1e-9:
            self._step()
        return self.t

    def _gap(self, line):
        """Seconds to the next arrival on a line: a Poisson stream, so they bunch and thin out
        the way real arrivals do."""
        return line["rng"].expovariate(line["rate"]) if line["rate"] > 0.0 else float("inf")

    def _step(self):
        self.steps += 1
        t = self.t
        self._arrivals(t)
        for craft in self.vehicles:
            if craft.born == t:
                continue                 # made this step: it starts where it was put
            craft.step(TICK_S, t)
            if not craft.done and self._outside(craft):
                craft.done = True
        self.vehicles = [c for c in self.vehicles if not c.done]

        if t >= 0.0 and abs(t / RID_INTERVAL_S - round(t / RID_INTERVAL_S)) < 1e-6:
            for craft in self.vehicles:
                if craft.uas_id:
                    self.messages.append((craft, craft.say(t, self.rid_h95, self.rid_v95)))

    def _arrivals(self, t):
        """Everything due to appear by time t: background, written routes, encounters."""
        for line in self.lines:
            while line["next"] <= t:
                self._add(line["spec"], line["site"],
                          "%s/line/%d/%d" % (self.seed, line["index"], line["count"]), t)
                line["count"] += 1
                line["next"] += self._gap(line)
        for item in self.scripted:
            if not item["made"] and t >= item["start"]:
                item["made"] = True
                self._add_scripted(item, t)
        self.waiting = []
        for item in self.encounters:
            if not item["made"] and t >= item["start"]:
                if self.ownship is None:
                    self.waiting.append(item["entry"].get("id") or "encounter %d" % item["index"])
                else:
                    item["made"] = True
                    self._add_encounter(item, t)

    def _outside(self, craft):
        west, south, east, north = self.box
        dlat = LEAVE_MARGIN_M / geo.M_PER_DEG
        dlon = LEAVE_MARGIN_M / (geo.M_PER_DEG * max(0.05, math.cos(math.radians(craft.lat))))
        return not (west - dlon <= craft.lon <= east + dlon
                    and south - dlat <= craft.lat <= north + dlat)

    # ---- making aircraft ---------------------------------------------------------------------
    def _new(self, spec, start, rng, t):
        self.serial += 1
        craft = Vehicle(self.serial, spec, start, rng, t)
        self.vehicles.append(craft)
        return craft

    def _add(self, spec, site, stream, t):
        rng = random.Random(stream)
        return self._new(spec, profiles.build(spec, site, self.box, rng), rng, t)

    def _add_scripted(self, item, t):
        entry, spec = item["entry"], item["spec"]
        rng = random.Random("%s/aircraft/%d" % (self.seed, item["index"]))
        route = [(float(p[0]), float(p[1]), float(p[2]), float(p[3]) if len(p) > 3 else None)
                 for p in entry["route"]]
        speed = float(entry.get("speed_ms", sum(spec["speed_ms"]) / 2.0))
        first, second = route[0], route[1]
        # A written route may have legs shorter than the type's own idea of "close enough" (an
        # airliner's is 800 m), and would then be over before it began. A waypoint on a written
        # route counts as reached within a quarter of the shortest leg.
        shortest = min(geo.distance(a[0], a[1], b[0], b[1]) for a, b in zip(route, route[1:]))
        spec = dict(spec, capture_m=max(5.0, min(spec["capture_m"], 0.25 * shortest)))
        start = {"lon": first[0], "lat": first[1], "alt": first[2], "speed": speed,
                 "cruise": speed, "track": geo.bearing(first[0], first[1], second[0], second[1]),
                 "route": route[1:], "callsign": entry.get("callsign"),
                 "icao24": entry.get("icao24"), "uas_id": entry.get("uas_id")}
        if spec["surveillance"] == "rid":
            operator = entry.get("operator") or [first[0], first[1], first[2]]
            start["operator"] = tuple(float(v) for v in operator)
        return self._new(spec, start, rng, t)

    def _add_encounter(self, item, t):
        from . import encounters
        entry, spec = item["entry"], item["spec"]
        rng = random.Random("%s/encounter/%d" % (self.seed, item["index"]))
        start = encounters.place(entry, spec, self.ownship)
        start["straight_until"] = t + float(entry.get("duration_s", 180.0))
        start["encounter_id"] = entry.get("id") or "encounter-%d" % item["index"]
        start["callsign"] = entry.get("callsign")
        start["icao24"] = entry.get("icao24")
        if spec["surveillance"] == "rid":
            start["operator"] = (start["lon"], start["lat"], start["alt"])
        return self._new(spec, start, rng, t)

    # ---- the ownship -------------------------------------------------------------------------
    def set_ownship(self, lon, lat, alt, track_deg=0.0, speed_ms=0.0):
        """Where the drone being flown is, for placing scripted intruders relative to it.

        Height is in the landscape's datum, like everything else here. Call it before advance()
        each time; an encounter is placed against the last position given."""
        self.ownship = {"lon": float(lon), "lat": float(lat), "alt": float(alt),
                        "track": float(track_deg) % 360.0, "speed": float(speed_ms)}

    # ---- what there is -----------------------------------------------------------------------
    def states(self):
        """Every aircraft now, as plain dicts, in the order they were made.

        A Remote ID drone appears as its last message, with the truth kept beside it under
        "true" for a test to measure the error against; one that has not yet said anything does
        not appear, because nothing has heard it."""
        out = []
        for craft in self.vehicles:
            row = {"serial": craft.serial, "type": craft.spec["type"],
                   "surveillance": craft.spec["surveillance"], "category": craft.spec["category"],
                   "icao24": craft.icao24, "callsign": craft.callsign,
                   "encounter_id": craft.encounter_id, "born": craft.born}
            if craft.uas_id:
                if craft.said is None:
                    continue
                row.update(craft.said)
                row.update({"uas_id": craft.uas_id, "operator": craft.operator,
                            "ua_type": craft.spec.get("ua_type")})
            else:
                row.update({"t": self.t, "lon": craft.lon, "lat": craft.lat, "alt": craft.alt,
                            "speed": craft.speed, "track": craft.track, "climb": craft.climb})
            out.append(row)
        return out

    def take_messages(self):
        """Every Remote ID message said since this was last called, oldest first."""
        out = []
        for craft, said in self.messages:
            row = dict(said)
            row.update({"serial": craft.serial, "uas_id": craft.uas_id,
                        "operator": craft.operator, "ua_type": craft.spec.get("ua_type"),
                        "encounter_id": craft.encounter_id})
            out.append(row)
        self.messages = []
        return out
