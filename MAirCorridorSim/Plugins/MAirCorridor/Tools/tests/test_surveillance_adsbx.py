"""test_surveillance_adsbx.py - the ADSBx v2 parser reads what the format says, and no more.

    py -3.10 tests/test_surveillance_adsbx.py          (from Tools; pytest runs it too)

One parser reads every ADS-B API in this format and will read a receiver's aircraft.json, so
what it gets wrong, everything gets wrong. This checks:

  units             feet, knots and feet a minute become metres and metres a second
  position age      seen_pos dates the POSITION, which is what the aircraft is aged from
  altitude          alt_geom is above the ellipsoid and goes through the datum; alt_baro does
                    not, and is used only when there is no geometric altitude
  on the ground     alt_baro "ground"
  identity          a "~" address is kept and marked; the category picks the right class
  bad input         an aircraft with no position or a broken field is passed over and counted;
                    something that is not this format is an error, never an empty sky
  both shapes       "ac" with now in milliseconds (an API), "aircraft" with now in seconds
                    (a receiver)

Every aircraft here is invented. Needs no landscape, no network and no simulator.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, Checks, FlatTerrain, adsbx_message, adsbx_row   # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance.sources import adsbx_v2                                    # noqa: E402

NOW = 1_800_000_000.0


def close(a, b, tolerance=0.06):
    return a is not None and abs(a - b) <= tolerance


def run():
    check = Checks()
    datum = adsb.Datum(offset=34.0)
    rows = [
        adsbx_row("a00001", -83.70, 42.30),
        adsbx_row("a00002", -83.60, 42.25, alt_geom=None, alt_baro=5000, category="A7"),
        adsbx_row("a00003", -83.50, 42.20, alt_baro="ground", alt_geom=None, gs=8.0),
        adsbx_row("~2f0a1b", -83.40, 42.22, type="tisb_other", category="A0"),
        adsbx_row("a00005", None, None),                       # heard, but no position
        adsbx_row("a00006", -83.3, 42.2, alt_geom="high"),     # a field of the wrong kind
        adsbx_row("a00007", -83.3, 95.0),                      # not a latitude
        "not an aircraft at all",
        adsbx_row("a00008", -83.20, 42.21, seen_pos=None, seen=4.0, baro_rate=None,
                  geom_rate=-600, type="mlat", category="B6"),
    ]
    for row in rows:
        if isinstance(row, dict):
            for key in [k for k, v in row.items() if v is None]:
                del row[key]                                  # a missing field is simply absent
    tracks, skipped = adsbx_v2.parse(adsbx_message(NOW, rows), NOW, "a provider")
    by = {t.icao24: t for t in tracks}
    check("aircraft with a position are read", sorted(by) == ["a00001", "a00002", "a00003",
                                                             "a00006", "a00008", "~2f0a1b"],
          sorted(by))
    check("the ones that cannot be read are counted", skipped == 3, skipped)

    one = by["a00001"]
    check("feet become metres", close(one.geo_m, 3200 * 0.3048) and close(one.baro_m, 914.4),
          (one.geo_m, one.baro_m))
    check("knots become metres a second", close(one.speed_ms, 51.44), one.speed_ms)
    check("the position is dated by seen_pos", close(one.time_position, NOW - 1.5)
          and close(one.age_s(NOW), 1.5), one.age_s(NOW))
    check("the last message is dated by seen", close(one.last_contact, NOW - 0.2))
    check("callsign, registration and type are kept",
          one.callsign == "TEST01" and one.ids["registration"] == "N0TEST"
          and one.ids["type_code"] == "C172", one.ids)
    check("quality carries nic, nac_p, rc and sil",
          (one.quality["nic"], one.quality["nac_p"], one.quality["rc"]) == (8, 9, 186),
          one.quality)
    check("it says whose it is and that it is real",
          one.source == "a provider" and one.synthetic is False and one.surveillance == "adsb")

    height, how = datum.height(one)
    check("geometric altitude goes through the datum", close(height, 3200 * 0.3048 + 34.0, 0.2),
          (height, how))
    two = by["a00002"]
    height, how = datum.height(two)
    check("barometric altitude is used only when alone, uncorrected",
          two.geo_m is None and close(height, 5000 * 0.3048, 0.2), (height, how))
    check("category A7 is a rotorcraft", adsb.CATEGORY_CLASS.get(two.category) == "rotorcraft",
          two.category)
    three = by["a00003"]
    check("alt_baro \"ground\" is on the ground", three.on_ground is True and three.baro_m is None)
    check("an airborne aircraft is not", one.on_ground is False)
    four = by["~2f0a1b"]
    check("a non-ICAO address keeps its mark", four.quality["non_icao_address"] is True
          and four.ids["icao24"] is None and four.surveillance == "tisb", four.ids)
    check("a field of the wrong kind is dropped, not the aircraft", by["a00006"].geo_m is None)
    eight = by["a00008"]
    check("without seen_pos, seen stands in", close(eight.age_s(NOW), 4.0), eight.age_s(NOW))
    check("geom_rate stands in for baro_rate", close(eight.climb_ms, -3.05), eight.climb_ms)
    check("multilateration is called that, B6 a drone",
          eight.surveillance == "mlat" and adsb.CATEGORY_CLASS.get(eight.category) == "uav",
          (eight.surveillance, adsb.CATEGORY_CLASS.get(eight.category)))

    # A receiver's aircraft.json: the same rows under another name, now in seconds.
    tracks, skipped = adsbx_v2.parse({"now": NOW, "messages": 1, "aircraft": rows[:2]}, NOW, "rx")
    _rows, stamp = adsbx_v2.aircraft_list({"now": NOW, "aircraft": []})
    _rows, stamp_ms = adsbx_v2.aircraft_list(adsbx_message(NOW, []))
    check("a receiver's aircraft.json reads the same", len(tracks) == 2 and skipped == 0)
    check("now is taken in seconds or milliseconds", stamp == NOW and close(stamp_ms, NOW, 0.01),
          (stamp, stamp_ms))
    tracks, skipped = adsbx_v2.parse(adsbx_message(NOW, []), NOW, "p")
    check("an empty sky is an empty list", tracks == [] and skipped == 0)
    for label, bad in (("an error message", {"msg": "rate limit exceeded"}),
                       ("a list", []), ("nothing", None)):
        try:
            adsbx_v2.parse(bad, NOW, "p")
            ok = False
        except ValueError:
            ok = True
        check("%s is an error, not an empty sky" % label, ok)

    # And all the way to an update, as the level and the planner get it.
    class Once:
        name, kind, interval, synthetic, clock = "a provider", "adsb-api", 2.0, False, None

        def poll(self, now):
            from surveillance.source import Report
            return Report(adsbx_v2.parse(adsbx_message(now, rows), now, "a provider")[0])

    payload = adsb.Picture(Once(), FlatTerrain(), datum, BOX).update()
    first = [a for a in payload["aircraft"] if a["icao24"] == "a00001"][0]
    check("the update is /2 and names the provider",
          payload["format"] == "maircorridor-traffic/2" and payload["sources"] == ["a provider"]
          and payload["synthetic"] is False, payload["sources"])
    check("each aircraft keeps every /1 key the level reads",
          all(k in first for k in ("icao24", "lon", "lat", "altitude_m", "unreal_cm", "class",
                                   "on_ground", "over_landscape", "age_s")), sorted(first)[:6])
    check("and its age is the position's", close(first["age_s"], 1.5, 0.3), first["age_s"])
    return check.done()


def test_adsbx_parser():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
