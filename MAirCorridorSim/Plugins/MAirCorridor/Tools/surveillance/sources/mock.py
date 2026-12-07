"""mock.py - generated traffic, as a source like any other.

    Used by adsb.py (--source mock), the planner and fly_mission.py; not run on its own.

WHAT THIS IS FOR. mock/generator.py makes aircraft and moves them. This turns what it makes into
tracks that are indistinguishable in SHAPE from real ones, so the level, the planner and the
recorder need nothing special: a generated airliner has a geometric altitude above the ellipsoid
and comes back through the geoid like a real one; a generated drone arrives as a Remote ID
message (rid_contract.py) and becomes a track through the same to_track() a receiver's will.

AND DISTINGUISHABLE IN ONE WAY. Every track says "synthetic": true and "source": "mock", the
update says so, and identifiers are written so they cannot be a real aircraft's: "~f0002a" where
an ICAO address would be (readsb's mark for a non-ICAO address), call signs that begin SIM, and
UAS IDs that begin SIM.

TIME. The generator runs on this source's clock, in simulated seconds from when the source was
opened. Give it clock.ManualClock for a run that repeats to the byte, clock.ExternalClock to
follow the simulator, or leave the default, which keeps pace with the room.

ALTITUDE. An aircraft is flown at a height in the landscape's datum and reported as a real
transponder reports: geo_m above the ellipsoid, by the reverse of the conversion adsb.Datum will
apply on the way back, so it lands where it was flown. baro_m is the flown height unchanged,
which is what a pressure altitude would be on a standard day, and is labelled as that.

WHAT IT NEVER DOES. It never transmits and never opens a socket. And it never invents an
ownship: scripted encounters wait until something tells it where the drone is.
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import adsb                                                                         # noqa: E402
from surveillance.clock import PacedClock                                           # noqa: E402
from surveillance.mock.generator import Generator                                   # noqa: E402
from surveillance.model import Track                                                # noqa: E402
from surveillance.rid_contract import RemoteIdMessage                               # noqa: E402
from surveillance.source import Report, Source                                      # noqa: E402

RECEIVER_ID = "mock-receiver"


def load_scenario(path):
    """A scenario file. Comments are allowed, the way they are in the scene files."""
    from recording import load_jsonc
    scenario = load_jsonc(path)
    if not isinstance(scenario, dict):
        raise ValueError("a scenario is a JSON object")
    return scenario


class MockSource(Source):
    kind = "mock"
    interval = 1.0
    synthetic = True

    def __init__(self, scenario, seed=None, box=None, datum=None, clock=None, ownship=None,
                 rid_record=None):
        self.scenario = scenario
        self.clock = clock or PacedClock()
        self.datum = datum if isinstance(datum, adsb.Datum) else adsb.Datum.default(datum)
        self.generator = Generator(scenario, box=box, seed=seed)
        self.seed = self.generator.seed
        self.scenario_name = self.generator.name
        self.name = "mock: %s" % self.scenario_name
        self.ownship = ownship        # a callable: time -> (lon, lat, height, track, speed)
        self.origin = None            # this clock's time when the scenario's t = 0 happened
        self.rid_record = rid_record
        self.rid_file = None

    @classmethod
    def from_file(cls, path, **kw):
        return cls(load_scenario(path), **kw)

    def open(self):
        if self.rid_record and self.rid_file is None:
            self.rid_file = io.open(self.rid_record, "a", encoding="utf-8", newline="\n")
        return self

    def close(self):
        if self.rid_file:
            self.rid_file.close()
            self.rid_file = None

    def describe(self):
        return {"source": self.name, "kind": self.kind, "synthetic": True,
                "scenario": self.scenario_name, "seed": self.seed}

    # ---- one poll ----------------------------------------------------------------------------
    def poll(self, now):
        if self.origin is None:
            self.origin = now
        t = now - self.origin
        if self.ownship is not None:
            where = self.ownship(t)
            if where is not None:
                self.generator.set_ownship(*where)
        self.generator.advance(t)
        tracks = [self._track(row) for row in self.generator.states()]
        said = self.generator.take_messages()
        if self.rid_file:
            for row in said:
                self.rid_file.write(json.dumps(self._message(row).to_json()) + "\n")
            self.rid_file.flush()
        extra = {"scenario": self.scenario_name, "seed": self.seed}
        if self.generator.waiting:
            # Said, not hidden: an encounter that never appears because nothing reported the
            # ownship would otherwise look like a test that passed.
            extra["encounters_waiting_for_ownship"] = list(self.generator.waiting)
        return Report(tracks, sim_time=self.generator.t, extra=extra)

    def _ellipsoid(self, lon, lat, height):
        return round(self.datum.to_ellipsoid(lon, lat, height), 2)

    def _message(self, row):
        operator = row.get("operator")
        return RemoteIdMessage(
            uas_id=row["uas_id"], uas_id_type="serial_number", ua_type=row.get("ua_type"),
            timestamp=round(self.origin + row["t"], 3),
            lat=round(row["lat"], 7), lon=round(row["lon"], 7),
            geodetic_altitude_m=self._ellipsoid(row["lon"], row["lat"], row["alt"]),
            pressure_altitude_m=round(row["alt"], 1),
            height_m=None if not operator else round(row["alt"] - operator[2], 1),
            height_reference=None if not operator else "takeoff",
            speed_ms=round(row["speed"], 2), track_deg=round(row["track"], 1) % 360.0,
            vertical_speed_ms=round(row["climb"], 2),
            horizontal_accuracy_m=row["horizontal_95_m"], vertical_accuracy_m=row["vertical_95_m"],
            operational_status="airborne",
            operator_lat=None if not operator else round(operator[1], 7),
            operator_lon=None if not operator else round(operator[0], 7),
            operator_altitude_m=None if not operator else self._ellipsoid(*operator),
            receiver_id=RECEIVER_ID, received_at=round(self.origin + row["t"], 3),
            synthetic=True)

    def _track(self, row):
        if row["surveillance"] == "rid":
            return self._message(row).to_track(self.kind, sim_time=row["t"],
                                               encounter_id=row["encounter_id"])
        at = round(self.origin + row["t"], 3)
        return Track(
            icao24=row["icao24"], callsign=row["callsign"], country=None,
            lon=round(row["lon"], 7), lat=round(row["lat"], 7),
            geo_m=self._ellipsoid(row["lon"], row["lat"], row["alt"]),
            baro_m=round(row["alt"], 1), on_ground=False,
            speed_ms=round(row["speed"], 2), track_deg=round(row["track"], 1) % 360.0,
            climb_ms=round(row["climb"], 2), last_contact=at, seen_at=at, time_position=at,
            category=row["category"], position_source=0,
            source=self.kind, surveillance="adsb", synthetic=True, sim_time=row["t"],
            encounter_id=row["encounter_id"],
            ids={"icao24": row["icao24"], "callsign": row["callsign"]},
            quality={"position_source": "adsb", "nac_p": 10, "nic": 8,
                     "baro": "the flown height, as on a standard day", "type": row["type"]})
