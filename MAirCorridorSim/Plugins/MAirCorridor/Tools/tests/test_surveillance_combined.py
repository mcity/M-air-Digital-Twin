"""test_surveillance_combined.py - live and generated traffic in one picture, each at its pace.

    py -3.10 tests/test_surveillance_combined.py          (from Tools; pytest runs it too)

The provider is a stand-in function and every aircraft is invented. It checks:

  together          an API's aircraft and the generator's are in the same update, each marked
                    with where it came from, and the update says it holds synthetic tracks
  each at its pace  the API is asked every two seconds and the generator every one
  one fails         when the API is rate limited the generated traffic carries on, the API's
                    last aircraft stay, the picture is "degraded" and says which source and
                    why, and the API is left alone for as long as it asked
  it comes back     and the picture is healthy again
  all fail          no source answering is a failure, never an empty sky
  one aircraft      the same address from two sources is one aircraft, the newer position

Needs no landscape, no network and no simulator.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import (BOX, SCENARIOS, Checks, FakeProvider, FlatTerrain,  # noqa: E402
                                 adsbx_row)

import adsb                                                                  # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.source import Report, Source                               # noqa: E402
from surveillance.sources.adsbx_api import AdsbxApiSource                    # noqa: E402
from surveillance.sources.combined import CombinedSource                     # noqa: E402
from surveillance.sources.mock import MockSource                             # noqa: E402

NOW = 1_800_000_000.0
CONFIG = {"provider_name": "example provider", "accept_terms": True,
          "url_template": "https://api.example.invalid/v2/point/{lat}/{lon}/{radius_nm}"}
ROWS = [adsbx_row("a00001", -83.70, 42.30), adsbx_row("a00002", -83.60, 42.25)]


class Fixed(Source):
    """A source that says what it is told to."""
    kind, interval = "fixed", 1.0

    def __init__(self, name, tracks=None, error=None):
        self.name, self.tracks, self.error = name, tracks, error

    def poll(self, now):
        return Report(self.tracks, error=self.error)


def run():
    check = Checks()
    terrain, datum = FlatTerrain(), adsb.Datum(offset=34.0)
    provider = FakeProvider(ROWS, script=[200, 200, 429, 429, 200])
    api = AdsbxApiSource(CONFIG, BOX, fetch=provider)
    mock = MockSource.from_file(os.path.join(SCENARIOS, "corridor_background.json"), box=BOX,
                                datum=datum)
    both = CombinedSource([api, mock])
    clock = ManualClock(NOW)
    clock.kind = "wall"
    both.clock = clock
    picture = adsb.Picture(both, terrain, datum, BOX)

    def step(seconds=0.0):
        clock.advance(seconds)
        provider.now = clock.now()
        return picture.update()

    def count(payload, source):
        return sum(1 for a in payload["aircraft"] if a["source"] == source)

    payload = step()
    generated = count(payload, "mock")
    check("live and generated aircraft are in one update",
          count(payload, "example provider") == 2 and generated > 3,
          (count(payload, "example provider"), generated))
    check("the update names both and says it holds synthetic tracks",
          payload["source"] == "example provider + mock: corridor background"
          and {"example provider", "mock"} <= set(payload["sources"])
          and payload["synthetic"] is True, payload["sources"])
    real = [a for a in payload["aircraft"] if a["source"] == "example provider"]
    check("a live aircraft is not marked synthetic, a generated one is",
          all(a["synthetic"] is False for a in real)
          and all(a["synthetic"] for a in payload["aircraft"] if a["source"] == "mock"))
    check("every aircraft has its own icao24, for the level",
          len({a["icao24"] for a in payload["aircraft"]}) == len(payload["aircraft"]))
    check("each source's health is in the update",
          sorted(payload["source_health"]) == ["example provider", "mock: corridor background"]
          and payload["health"]["state"] == "healthy", payload["health"])
    check("it asks to be polled when the next source is due", picture.wait == 1.0, picture.wait)

    payload = step(1.0)
    check("a second later the generator has moved and the API was not asked",
          len(provider.calls) == 1 and payload["sim_time"] == 1.0, (len(provider.calls),
                                                                    payload["sim_time"]))
    payload = step(1.0)
    check("at two seconds the API is asked again", len(provider.calls) == 2)

    # ---- the API is rate limited ---------------------------------------------------------------
    step(1.0)
    payload = step(1.0)                           # the third request: 429
    health = payload["health"]
    check("one source failing leaves the picture degraded, and says which and why",
          health["state"] == "degraded" and "example provider" in health["reason"]
          and "rate limited" in health["reason"] and health["trust_an_empty_sky"] is False,
          health)
    check("the generated traffic carries on", count(payload, "mock") > 3
          and payload["sim_time"] == 4.0, payload["sim_time"])
    check("the API's last aircraft are still shown, older",
          count(payload, "example provider") == 2
          and min(a["age_s"] for a in payload["aircraft"]
                  if a["source"] == "example provider") >= 3.0)
    check("its own health says it failed, the generator's says it is well",
          payload["source_health"]["example provider"]["state"] == "degraded"
          and payload["source_health"]["mock: corridor background"]["state"] == "healthy",
          payload["source_health"]["example provider"])
    asked = len(provider.calls)
    for _ in range(4):
        payload = step(1.0)
    check("the API is left alone while it asked to be",
          len(provider.calls) == asked and payload["health"]["state"] == "degraded",
          len(provider.calls) - asked)
    payload = step(1.0)                           # five seconds on: asked again, 429 again
    check("then asked once more, and refused once more", len(provider.calls) == asked + 1)
    for _ in range(9):
        payload = step(1.0)
    check("and left alone for twice as long", len(provider.calls) == asked + 1)
    payload = step(1.0)
    check("when it answers the picture is healthy again",
          len(provider.calls) == asked + 2 and payload["health"]["state"] == "healthy"
          and payload["health"]["failures_total"] == 1, payload["health"])

    # ---- nobody answers ------------------------------------------------------------------------
    report = CombinedSource([Fixed("one", error="no network"), Fixed("two", error="asleep")]
                            ).poll(NOW)
    check("no source answering is a failure that names them all",
          report.tracks is None and "one: no network" in report.error
          and "two: asleep" in report.error, report.error)

    # ---- the same aircraft from two sources ----------------------------------------------------
    from surveillance.model import Track

    def track(source, at, lon):
        return Track(icao24="a00001", lon=lon, lat=42.3, geo_m=900.0, time_position=at,
                     last_contact=at, seen_at=at, source=source, surveillance="adsb")

    report = CombinedSource([Fixed("older", [track("older", NOW - 9.0, -83.70)]),
                             Fixed("newer", [track("newer", NOW - 1.0, -83.69)])]).poll(NOW)
    check("the same address twice is one aircraft, the newer position",
          len(report.tracks) == 1 and report.tracks[0].source == "newer",
          [t.source for t in report.tracks])
    return check.done()


def test_combined_sources():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
