"""test_surveillance_replay.py - a recording plays back as it was recorded, and says it is one.

    py -3.10 tests/test_surveillance_replay.py          (from Tools; pytest runs it too)

There used to be two replays that disagreed. There is one, and this checks it:

  the same traffic   every update comes back with the same aircraft in the same places
  marked             each update and each track says "replayed"; generated traffic is still
                     "synthetic"; the health is there, where it used to be missing
  paced              the wait between updates is the recorded gap, divided by the speed
  the end            a recording ends once, or goes round again when asked to
  through the Feed   the planner's Feed plays the same file by the same code
  an old recording   a /1 file from before any of this still plays

Needs no landscape and no simulator.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, SCENARIOS, Checks, FlatTerrain          # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.sinks.recorder import Recorder                             # noqa: E402
from surveillance.sources.mock import MockSource                             # noqa: E402
from surveillance.sources.replay import ReplaySource                         # noqa: E402


def places(payload):
    return sorted((a["icao24"], a["lon"], a["lat"], a["altitude_m"], a["synthetic"],
                   a["surveillance"]) for a in payload["aircraft"])


def run():
    check = Checks()
    terrain, datum = FlatTerrain(), adsb.Datum(offset=34.0)
    folder = tempfile.mkdtemp(prefix="replay_")
    try:
        path = os.path.join(folder, "traffic.jsonl")
        source = MockSource.from_file(os.path.join(SCENARIOS, "corridor_background.json"),
                                      box=BOX, datum=datum, clock=ManualClock())
        picture = adsb.Picture(source, terrain, datum, BOX)
        recorder = Recorder(path, source)
        recorded = []
        for _ in range(30):
            payload = picture.update()
            recorder.write(payload)
            recorded.append(places(payload))
            source.clock.advance(2.0)
        recorder.close()
        first = json.loads(io.open(path, encoding="utf-8").readline())
        check("the record starts by saying where it came from",
              first.get("seed") == 7 and first.get("synthetic") is True
              and first.get("scenario") == "corridor background", first)

        replay = ReplaySource(path, speed=4.0)
        picture = adsb.Picture(replay, terrain, datum, BOX)
        played, waits, marked, healthy = [], [], True, True
        while True:
            payload = picture.update()
            played.append(places(payload))
            waits.append(picture.wait)
            marked = marked and payload.get("replayed") is True and payload["synthetic"] is True \
                and all(a.get("replayed") is True for a in payload["aircraft"])
            healthy = healthy and (payload.get("health") or {}).get("state") == "healthy"
            if picture.done:
                break
        check("the same aircraft in the same places", played == recorded,
              "%d updates of %d" % (len(played), len(recorded)))
        check("every update and track says replayed, and still synthetic", marked)
        check("the health is reported", healthy)
        check("paced at the recorded gap over the speed", waits[:-1] == [0.5] * 29
              and waits[-1] == 0.0, sorted(set(waits)))
        after = picture.update()
        check("past the end there is nothing more, and no failure", picture.done
              and after["health"]["failures_total"] == 0 and len(after["aircraft"]) > 0)

        loop = ReplaySource(path, loop=True)
        picture = adsb.Picture(loop, terrain, datum, BOX)
        rounds = [places(picture.update()) for _ in range(31)]
        check("asked to, it goes round again", rounds[30] == rounds[0] and not picture.done)

        # The planner's Feed, playing the same file.
        feed = adsb.Feed(terrain, box=BOX, offset=34.0, replay=path,
                         snapshot=os.path.join(folder, "level.json"))
        feed.source.speed = 0.0                     # as fast as it will go
        feed.start()
        deadline = time.time() + 10.0
        while feed.updates < 5 and time.time() < deadline:
            time.sleep(0.02)
        rows = feed.now()
        feed.stop()
        level = json.load(io.open(os.path.join(folder, "level.json"), encoding="utf-8"))
        check("the Feed plays it too", feed.updates >= 5 and bool(rows)
              and all(r["synthetic"] and "unreal_cm" in r for r in rows)
              and feed.status()["state"] == "healthy" and feed.synthetic,
              "%d updates, %d aircraft, %s" % (feed.updates, len(rows), feed.source_name))
        check("and writes the level's file as a replay", level.get("replayed") is True
              and level["format"] == "maircorridor-traffic/2")

        # A recording from before /2, with the TRAFFIC prefix the command line prints.
        old = os.path.join(folder, "old.jsonl")
        with io.open(old, "w", encoding="utf-8") as f:
            for n in range(3):
                f.write("TRAFFIC " + json.dumps({
                    "format": "maircorridor-traffic/1", "source": "OpenSky Network",
                    "fetched": 1000.0 + 20.0 * n, "server_time": 999 + 20 * n,
                    "aircraft": [{"icao24": "c0ffee", "callsign": "N123AB", "lon": -83.7 + 0.01 * n,
                                  "lat": 42.3, "geo_m": 700.0, "baro_m": 690.0, "on_ground": False,
                                  "speed_ms": 50.0, "track_deg": 90.0, "climb_ms": 0.0,
                                  "age_s": 3.0, "category": 2}]}) + "\n")
        picture = adsb.Picture(ReplaySource(old), terrain, datum, BOX)
        payload = picture.update()
        row = payload["aircraft"][0]
        check("a /1 recording still plays", row["icao24"] == "c0ffee" and row["source"] == "opensky"
              and row["synthetic"] is False and payload["replayed"] is True
              and picture.wait == 20.0 and abs(row["age_s"] - 3.0) < 0.1,
              "%s from %s, next in %s s" % (row["icao24"], row["source"], picture.wait))

        try:
            ReplaySource(os.path.join(folder, "nothing.jsonl")).open()
            refused = False
        except OSError:
            refused = True
        check("a file that is not there is said to be not there", refused)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return check.done()


def test_surveillance_replay():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
