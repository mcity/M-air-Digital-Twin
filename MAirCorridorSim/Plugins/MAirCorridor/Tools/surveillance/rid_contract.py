"""rid_contract.py - one received Remote ID message, whatever received it: "maircorridor-rid/1".

    Used by the mock generator now and by receiver adapters later; not run on its own.

WHAT THIS IS FOR. M-Air's Remote ID sensor is a Pierce Aerospace YR1, and Pierce does not
publish the format of its feed. Rather than wait for it, this project owns the record a receiver
has to produce: one RemoteIdMessage per message heard, holding the fields ASTM F3411 puts in a
broadcast and 14 CFR Part 89 requires. The generator writes this record today. A YR1 adapter, or
one for an OpenDroneID receiver on Linux, will be a thin translation INTO this record, and
everything after it (the track, the level, the planner, the recorder) is already built and
tested against it.

THE FIELDS. Units are SI and degrees; a field a receiver did not get is None.

    uas_id, uas_id_type       the identifier and which kind it is (UAS_ID_TYPES)
    ua_type                   what sort of aircraft, in F3411's words, if given
    timestamp                 when the position was true, seconds (the clock is the source's)
    lat, lon                  degrees, WGS84
    geodetic_altitude_m       height above the WGS84 ELLIPSOID, which is what Remote ID sends
    pressure_altitude_m       barometric altitude, if sent
    height_m, height_reference   height above "takeoff" or "ground", if sent
    speed_ms, track_deg, vertical_speed_ms
    horizontal_accuracy_m, vertical_accuracy_m, speed_accuracy_ms   as the aircraft claimed them
    operational_status        "undeclared", "ground", "airborne", "emergency",
                              "remote_id_system_failure"
    operator_lat, operator_lon, operator_altitude_m   where the operator is (geodetic altitude);
                              for a broadcast module this is the takeoff point instead
    operator_id               if sent
    receiver_id, rssi_dbm, received_at   which receiver heard it, how strongly and when
    synthetic                 True when no radio was involved

ALTITUDE. Geodetic altitude is ellipsoidal, like ADS-B's geometric altitude, so to_track() hands
it on as geo_m and adsb.Datum converts it with the geoid at that position. Pressure altitude is
handed on as baro_m and is never geoid corrected. Nothing here adds an offset of its own.

WHAT IT NEVER DOES. It does not encode or send a Remote ID message. This is the record of one
having been RECEIVED, kept in memory and in files. Nothing in this project puts a generated
message on Bluetooth or Wi-Fi.
"""

import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from surveillance.model import Track                                                # noqa: E402

FORMAT = "maircorridor-rid/1"

UAS_ID_TYPES = ("serial_number", "caa_registration", "utm_uuid", "specific_session_id")
STATUSES = ("undeclared", "ground", "airborne", "emergency", "remote_id_system_failure")

# The minimum performance 14 CFR Part 89 asks of a broadcast (89.310 for standard Remote ID,
# 89.320 for a broadcast module): the reported position within 100 feet of the true one and the
# geometric altitude within 150 feet, each with 95 % probability, and at least one message a
# second. Read the rule itself before relying on these for anything but generated traffic.
PART_89_HORIZONTAL_M = 100.0 * 0.3048
PART_89_VERTICAL_M = 150.0 * 0.3048
PART_89_RATE_HZ = 1.0

# ADS-B emitter category 14 is an unmanned aircraft: what a Remote ID track is drawn as.
CATEGORY_UAV = 14

FIELDS = ("uas_id", "uas_id_type", "ua_type", "timestamp", "lat", "lon",
          "geodetic_altitude_m", "pressure_altitude_m", "height_m", "height_reference",
          "speed_ms", "track_deg", "vertical_speed_ms",
          "horizontal_accuracy_m", "vertical_accuracy_m", "speed_accuracy_ms",
          "operational_status", "operator_lat", "operator_lon", "operator_altitude_m",
          "operator_id", "receiver_id", "rssi_dbm", "received_at", "synthetic")


class RemoteIdMessage:
    """One Remote ID message as a receiver heard it. See the top of this file for the fields."""

    __slots__ = FIELDS

    def __init__(self, **kw):
        unknown = set(kw) - set(FIELDS)
        if unknown:
            raise ValueError("not a Remote ID field: %s" % ", ".join(sorted(unknown)))
        for name in FIELDS:
            setattr(self, name, kw.get(name))
        self.synthetic = bool(self.synthetic)
        if self.operational_status is None:
            self.operational_status = "undeclared"

    # ---- checking ----------------------------------------------------------------------------
    def problems(self):
        """Everything wrong with this message, as sentences. Empty means it can be used."""
        out = []
        if not self.uas_id or not isinstance(self.uas_id, str):
            out.append("there is no UAS ID")
        elif len(self.uas_id.encode("utf-8")) > 20:
            out.append("the UAS ID is longer than the 20 bytes a broadcast can hold")
        if self.uas_id_type not in UAS_ID_TYPES:
            out.append("'%s' is not a kind of UAS ID" % self.uas_id_type)
        if self.operational_status not in STATUSES:
            out.append("'%s' is not an operational status" % self.operational_status)
        for name, low, high in (("lat", -90.0, 90.0), ("lon", -180.0, 180.0)):
            value = getattr(self, name)
            if not _number(value) or not low <= value <= high:
                out.append("%s is %r" % (name, value))
        if not _number(self.timestamp):
            out.append("there is no timestamp")
        for name in ("geodetic_altitude_m", "pressure_altitude_m", "height_m", "speed_ms",
                     "track_deg", "vertical_speed_ms", "operator_lat", "operator_lon",
                     "operator_altitude_m", "rssi_dbm", "received_at"):
            value = getattr(self, name)
            if value is not None and not _number(value):
                out.append("%s is %r" % (name, value))
        if _number(self.track_deg) and not 0.0 <= self.track_deg < 360.0:
            out.append("track_deg is %r, which is not a bearing" % self.track_deg)
        if _number(self.speed_ms) and self.speed_ms < 0.0:
            out.append("speed_ms is negative")
        if (self.operator_lat is None) != (self.operator_lon is None):
            out.append("the operator has a latitude or a longitude but not both")
        return out

    def validate(self):
        """Raise ValueError naming every problem, or return self."""
        found = self.problems()
        if found:
            raise ValueError("a Remote ID message that cannot be used: %s" % "; ".join(found))
        return self

    # ---- files -------------------------------------------------------------------------------
    def to_json(self):
        row = {"format": FORMAT}
        row.update({name: getattr(self, name) for name in FIELDS})
        return row

    @classmethod
    def from_json(cls, row):
        if isinstance(row, str):
            row = json.loads(row)
        if row.get("format") not in (None, FORMAT):
            raise ValueError("this is '%s', not %s" % (row.get("format"), FORMAT))
        return cls(**{k: v for k, v in row.items() if k != "format"})

    # ---- into the common picture -------------------------------------------------------------
    def to_track(self, source, surveillance="rid-standard", sim_time=None, encounter_id=None):
        """This message as a Track, so the level, the planner and the recorder take it as they
        take any aircraft. `source` is the kind of source that heard it ("mock", "yr1", ...)."""
        self.validate()
        operator = None
        if self.operator_lat is not None:
            operator = {"lat": self.operator_lat, "lon": self.operator_lon,
                        "geodetic_altitude_m": self.operator_altitude_m,
                        "operator_id": self.operator_id}
        return Track(
            icao24="rid:%s" % self.uas_id, callsign=None, country=None,
            lon=float(self.lon), lat=float(self.lat),
            baro_m=self.pressure_altitude_m, geo_m=self.geodetic_altitude_m,
            on_ground=self.operational_status == "ground",
            speed_ms=self.speed_ms, track_deg=self.track_deg, climb_ms=self.vertical_speed_ms,
            last_contact=self.received_at if self.received_at is not None else self.timestamp,
            seen_at=self.received_at if self.received_at is not None else self.timestamp,
            time_position=self.timestamp, category=CATEGORY_UAV,
            source=source, surveillance=surveillance, synthetic=self.synthetic,
            sim_time=sim_time, encounter_id=encounter_id, operator_position=operator,
            ids={"uas_id": self.uas_id, "uas_id_type": self.uas_id_type,
                 "session_id": self.uas_id if self.uas_id_type == "specific_session_id" else None,
                 "ua_type": self.ua_type},
            quality={"horizontal_accuracy_m": self.horizontal_accuracy_m,
                     "vertical_accuracy_m": self.vertical_accuracy_m,
                     "speed_accuracy_ms": self.speed_accuracy_ms,
                     "operational_status": self.operational_status,
                     "receiver_id": self.receiver_id, "rssi_dbm": self.rssi_dbm})


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and not math.isnan(value) and not math.isinf(value)
