"""surveillance_checks.py - what the surveillance tests share. Not a test itself.

A stand-in landscape, so these tests run on a machine with no landscape plan installed: it is
enough of flightplan.Terrain for adsb.py to work out a frame, with a flat ground and plain
axes. The real conversions are tested where the real plan is (test_control_loop.py and
test_deconfliction.py).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

SCENARIOS = os.path.join(TOOLS, "surveillance", "scenarios")
BOX = (-84.12, 42.00, -82.71, 42.62)          # about the corridor's own box, with its margin


class FlatTerrain:
    """North and east in metres from a corner near Ann Arbor, on ground 270 m up everywhere."""
    epsg = 32617
    path = "a stand-in landscape for tests"
    LON0, LAT0, GROUND = -84.0, 42.0, 270.0

    def ned(self, lon, lat, elevation_m):
        return ((lat - self.LAT0) * 111320.0, (lon - self.LON0) * 82700.0,
                -(elevation_m - self.GROUND))

    def lonlat_from_ned(self, north, east):
        return self.LON0 + east / 82700.0, self.LAT0 + north / 111320.0

    def elevation_from_down(self, down):
        return self.GROUND - down

    def ground_elevation(self, lon, lat):
        return self.GROUND

    def extent_lonlat(self):
        return BOX


class Checks:
    """Lines in the same shape the other tests print: a label, PASS or FAIL, and why."""

    def __init__(self):
        self.failed = 0

    def __call__(self, label, ok, detail=""):
        self.failed += 0 if ok else 1
        print("%-56s %s  %s" % (label, "PASS" if ok else "FAIL", str(detail)[:110]))
        return ok

    def done(self):
        print("\n%s" % ("all passed" if not self.failed else "%d failed" % self.failed))
        return self.failed


def adsbx_row(address, lon, lat, **more):
    """One aircraft as an ADSBx v2 service or a readsb receiver writes it. INVENTED: the tests
    never hold anything a real service sent."""
    row = {"hex": address, "type": "adsb_icao", "flight": "TEST%s " % address[-2:].upper(),
           "r": "N0TEST", "t": "C172", "lat": lat, "lon": lon, "alt_baro": 3000,
           "alt_geom": 3200, "gs": 100.0, "track": 90.0, "baro_rate": 0, "category": "A1",
           "nic": 8, "nac_p": 9, "rc": 186, "sil": 3, "seen": 0.2, "seen_pos": 1.5,
           "squawk": "1200", "emergency": "none"}
    row.update(more)
    return row


def adsbx_message(now, rows):
    """A whole answer in the API's shape: "now" in milliseconds and the aircraft under "ac"."""
    return {"ac": list(rows), "msg": "No error", "now": int(now * 1000), "total": len(rows),
            "ctime": int(now * 1000), "ptime": 0}


def receiver_message(now, rows):
    """A whole answer in the shape readsb's own API gives: "now" in seconds, the aircraft under
    "aircraft", and on each one the distance and bearing from the point asked about."""
    return {"now": round(now, 3), "resultCount": len(rows), "ptime": 0.03,
            "aircraft": [dict(r, r_dst=4.0, r_dir=177.8, mlat=[], tisb=[], nav_modes=["tcas"],
                              version=2, rssi=-21.4) for r in rows]}


class FakeProvider:
    """Stands where the network would be: answers from a script, and counts what it was asked.

    Each item of `script` is a status, or (status, headers), or an exception to raise; when the
    script runs out every answer is 200. The aircraft are whatever `rows` holds at the time."""

    def __init__(self, rows=None, script=()):
        self.rows = rows if isinstance(rows, bytes) else list(rows or [])
        self.script = list(script)
        self.calls = []               # (url, headers) of every request made
        self.now = 0.0

    def __call__(self, url, headers, timeout):
        import json
        self.calls.append((url, dict(headers)))
        step = self.script.pop(0) if self.script else 200
        if isinstance(step, BaseException):
            raise step
        status, answer_headers = step if isinstance(step, tuple) else (step, {})
        if status != 200:
            return status, answer_headers, b""
        if isinstance(self.rows, bytes):
            return 200, {}, self.rows
        return 200, {}, json.dumps(adsbx_message(self.now, self.rows)).encode("utf-8")
