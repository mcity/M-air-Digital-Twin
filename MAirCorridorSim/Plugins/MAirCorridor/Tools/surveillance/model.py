"""model.py - one track record for any aircraft from any source: "maircorridor-traffic/2".

    Used by every source; not run on its own. The field table is in SURVEILLANCE.md.

WHAT THIS IS FOR. adsb.Aircraft holds what an OpenSky state vector holds. A drone heard over
Remote ID has no ICAO address and does have an operator standing somewhere; a generated aircraft
has to say it was generated; a multilateration fix is not as good as a GPS one and should not
look as if it were. A Track is an Aircraft with the fields that carry those differences.

WHY A SUBCLASS. Everything already written takes an adsb.Aircraft: the conflict check, the dead
reckoning, the planner's map. A Track is one, so all of it works on a Remote ID drone or a
generated airliner without being touched, and the frame and datum are still worked out in
adsb.py and nowhere else.

WHAT /2 ADDS TO EACH AIRCRAFT (nothing /1 had is renamed or removed):

    source             which kind of source it came from: "opensky", "mock", "replay", ...
    surveillance       how it was seen: "adsb", "mlat", "flarm", "asterix", "rid-standard",
                       "rid-module"
    key                source family and identifier, unique across sources: "adsb:a1b2c3",
                       "rid:1581F4XYZ"
    ids                every identifier it has: icao24, callsign, uas_id, uas_id_type, session_id
    quality            what is known about how good the position is (nac_p, nic, accuracies)
    synthetic          True when the aircraft does not exist
    sim_time           simulated seconds the position was true at, when the source runs on them
    encounter_id       which scripted encounter it belongs to, if any
    operator_position  for Remote ID: where the person flying it is

THE "icao24" FIELD IS STILL THERE AND STILL UNIQUE, because the level's reader keys every
aircraft on it. For a track with no ICAO address it holds the track's own identifier, written so
it cannot be mistaken for a real address: "rid:..." for Remote ID, and "~..." (readsb's mark for
a non-ICAO address) for a generated aircraft.

WHAT IT NEVER DOES. It never marks a generated track as real. `synthetic` is set by the source
that made the track and is carried through every copy, including a replay of a recording.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import adsb                                                                         # noqa: E402

# OpenSky's position_source numbers, as words.
POSITION_SOURCES = {0: "adsb", 1: "asterix", 2: "mlat", 3: "flarm"}


class _Point:
    """Just enough of an aircraft for adsb.Datum.height to convert one altitude."""
    __slots__ = ("lon", "lat", "geo_m", "baro_m")

    def __init__(self, lon, lat, geo_m):
        self.lon, self.lat, self.geo_m, self.baro_m = lon, lat, geo_m, None


class Track(adsb.Aircraft):
    """One aircraft from one source. See the top of this file for what each field means."""

    __slots__ = ("source", "surveillance", "ids", "quality", "synthetic", "sim_time",
                 "encounter_id", "operator_position", "replayed")

    def __init__(self, **kw):
        super().__init__(**kw)
        for name in Track.__slots__:
            setattr(self, name, kw.get(name))
        self.synthetic = bool(self.synthetic)
        self.replayed = bool(self.replayed)

    @classmethod
    def from_aircraft(cls, aircraft, **more):
        """An adsb.Aircraft, as a Track. `more` sets or replaces fields."""
        kw = {name: getattr(aircraft, name) for name in adsb.Aircraft.__slots__}
        kw.update(more)
        return cls(**kw)

    @property
    def family(self):
        """"rid" for anything heard over Remote ID, "adsb" for everything with an address."""
        return "rid" if (self.surveillance or "").startswith("rid") else "adsb"

    @property
    def key(self):
        ids = self.ids or {}
        if self.family == "rid":
            return "rid:%s" % (ids.get("uas_id") or ids.get("session_id") or self.icao24)
        return "adsb:%s" % (ids.get("icao24") or self.icao24)

    def as_dict(self, terrain=None, offset=None, now=None):
        out = super().as_dict(terrain, offset, now)
        ids = dict(self.ids or {})
        ids.setdefault("icao24", None if self.family == "rid" else self.icao24)
        ids.setdefault("callsign", self.callsign)
        out.update({"source": self.source, "surveillance": self.surveillance, "key": self.key,
                    "ids": ids, "quality": self.quality or {}, "synthetic": self.synthetic,
                    "sim_time": self.sim_time, "encounter_id": self.encounter_id,
                    "operator_position": self._operator(terrain, offset)})
        if self.replayed:
            out["replayed"] = True
        return out

    def _operator(self, terrain, offset):
        """Where the operator is, with the landscape frame added when there is one to add.

        The operator's altitude is geodetic like the aircraft's own, so it goes through the same
        datum, by the same code."""
        where = self.operator_position
        if not where or where.get("lon") is None or where.get("lat") is None:
            return where or None
        out = dict(where)
        if terrain is None or where.get("geodetic_altitude_m") is None:
            return out
        datum = offset if isinstance(offset, adsb.Datum) else (
            adsb.Datum(offset=offset) if isinstance(offset, (int, float)) else None)
        if datum is None:
            return out
        height, _how = datum.height(_Point(where["lon"], where["lat"],
                                           where["geodetic_altitude_m"]))
        if height is None:
            return out
        north, east, down = terrain.ned(where["lon"], where["lat"], height)
        out.update({"altitude_m": round(height, 1),
                    "north": round(north, 2), "east": round(east, 2), "down": round(down, 2),
                    "unreal_cm": [round(north * 100.0, 1), round(east * 100.0, 1),
                                  round(-down * 100.0, 1)]})
        return out


def surveillance_of(position_source):
    """OpenSky's number for how a position was got, as the word a track carries."""
    try:
        return POSITION_SOURCES.get(int(position_source))
    except (TypeError, ValueError):
        return None


def tracks_from_payload(payload, now, replayed=True):
    """The tracks in a recorded update, /1 or /2, rebuilt from what was written down.

    Built on adsb.aircraft_from_payload for the reason given there: a replay derives the frame
    again, against the landscape loaded now. A /1 recording has none of the new fields, so they
    are filled with what can honestly be said (it came from OpenSky, it was not generated) and
    left empty otherwise."""
    items = [i for i in payload.get("aircraft", [])
             if i.get("lon") is not None and i.get("lat") is not None]
    aircraft = adsb.aircraft_from_payload(payload, now)
    old = not str(payload.get("format", "")).endswith("/2")
    out = []
    for item, craft in zip(items, aircraft):
        operator = item.get("operator_position")
        if operator:
            # The frame fields were for the landscape loaded when it was recorded.
            operator = {k: v for k, v in operator.items()
                        if k not in ("north", "east", "down", "unreal_cm", "altitude_m")}
        out.append(Track.from_aircraft(
            craft,
            source=item.get("source") or ("opensky" if old else "replay"),
            surveillance=item.get("surveillance") or surveillance_of(item.get("position_source")),
            ids=item.get("ids"), quality=item.get("quality"),
            synthetic=bool(item.get("synthetic", payload.get("synthetic", False))),
            sim_time=item.get("sim_time"), encounter_id=item.get("encounter_id"),
            operator_position=operator, replayed=replayed))
    return out
