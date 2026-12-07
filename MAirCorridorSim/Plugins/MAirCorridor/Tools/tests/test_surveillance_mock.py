"""test_surveillance_mock.py - generated traffic is repeatable, and moves like traffic.

    py -3.10 tests/test_surveillance_mock.py          (from Tools; pytest runs it too)

  the same seed      two runs of a scenario write the same record, byte for byte
  any step           the traffic at a given time is the same however often it was asked for
  another seed       gives different traffic
  limits             no aircraft changes speed, height or heading faster than its type allows
  the edges          traffic crossing the corridor comes in at the edge of the box and goes
  density            the number that turn up is about what the scenario asked for

Needs no landscape, no geoid model and no simulator.
"""
import io
import json
import math
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, SCENARIOS, Checks, FlatTerrain          # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.mock import geo                                            # noqa: E402
from surveillance.mock.generator import TICK_S, Generator                    # noqa: E402
from surveillance.sinks.recorder import Recorder                             # noqa: E402
from surveillance.sources.mock import MockSource, load_scenario              # noqa: E402

BACKGROUND = os.path.join(SCENARIOS, "corridor_background.json")


def record(path, seed=None, seconds=180):
    datum = adsb.Datum(offset=34.0)
    source = MockSource.from_file(BACKGROUND, seed=seed, box=BOX, datum=datum, clock=ManualClock())
    picture = adsb.Picture(source, FlatTerrain(), datum, BOX)
    recorder = Recorder(path, source)
    for _ in range(seconds):
        recorder.write(picture.update())
        source.clock.advance(1.0)
    recorder.close()
    return io.open(path, "rb").read()


def at(seconds, step):
    gen = Generator(load_scenario(BACKGROUND), box=BOX)
    t, said = 0.0, 0
    while t < seconds:
        t = min(seconds, t + step)
        gen.advance(t)
        said += len(gen.take_messages())
    return json.dumps(gen.states(), sort_keys=True), said


def run():
    check = Checks()
    folder = tempfile.mkdtemp(prefix="mock_")
    try:
        a = record(os.path.join(folder, "a.jsonl"))
        b = record(os.path.join(folder, "b.jsonl"))
        c = record(os.path.join(folder, "c.jsonl"), seed=8)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    check("the same seed writes the same record", a == b, "%d bytes" % len(a))
    check("another seed writes a different one", a != c)

    one, said_one = at(300.0, 1.0)
    five, said_five = at(300.0, 5.0)
    jump, said_jump = at(300.0, 300.0)
    odd, _ = at(300.0, 0.7)
    check("the same traffic at any step", one == five == jump == odd,
          "%d aircraft at 300 s" % len(json.loads(one)))
    check("the same Remote ID messages at any step", said_one == said_five == said_jump > 0,
          "%d messages" % said_one)

    # Limits, measured on the aircraft themselves, step by step for an hour.
    gen = Generator(load_scenario(BACKGROUND), box=BOX)
    before, worst, seen = {}, {}, {}
    west, south, east, north = BOX
    off_edge = []
    for step in range(1, int(3600 / TICK_S) + 1):
        gen.advance(step * TICK_S)
        now = {}
        for craft in gen.vehicles:
            spec = craft.spec
            now[craft.serial] = (craft.speed, craft.track, craft.alt)
            if craft.serial not in seen:
                seen[craft.serial] = spec["type"]
                if spec["route"] in ("transit", "to_site") and craft.born > 0:
                    edge = min(abs(craft.lon - west), abs(craft.lon - east)) * 82000.0
                    edge = min(edge, min(abs(craft.lat - south), abs(craft.lat - north)) * 111320.0)
                    if edge > 200.0:
                        off_edge.append((spec["type"], round(edge)))
            if craft.serial in before:
                speed, track, alt = before[craft.serial]
                w = worst.setdefault(spec["type"], [0.0, 0.0, 0.0])
                w[0] = max(w[0], abs(craft.speed - speed) / TICK_S / spec["accel_ms2"])
                w[1] = max(w[1], abs(geo.turn(track, craft.track)) / TICK_S
                           / spec["max_turn_deg_s"])
                rate = (craft.alt - alt) / TICK_S
                w[2] = max(w[2], rate / spec["max_climb_ms"], -rate / spec["max_descent_ms"])
        before = now
    over = {k: [round(x, 3) for x in v] for k, v in worst.items() if max(v) > 1.001}
    check("speed, turn and climb stay inside each type's limits", not over,
          over or "%d types flown" % len(worst))
    check("every type in the scenario was flown", len(set(seen.values())) == 6,
          sorted(set(seen.values())))
    check("crossing traffic appears at the edge of the box", not off_edge, off_edge[:4])
    inside = [c for c in gen.vehicles if not gen._outside(c)]
    check("nothing is left flying outside the box", len(inside) == len(gen.vehicles))

    # Density: 60 an hour for four hours is 240, give or take the spread of a Poisson count.
    scenario = {"format": "maircorridor-scenario/1", "seed": 5, "warmup_s": 0,
                "background": [{"type": "ga_transit", "per_hour": 60}]}
    gen = Generator(scenario, box=BOX)
    gen.advance(4 * 3600.0)
    expected, spread = 240.0, 4.0 * math.sqrt(240.0)
    check("about as many aircraft as were asked for", abs(gen.serial - expected) <= spread,
          "%d in four hours, asked for %d" % (gen.serial, expected))
    check("and they leave again", len(gen.vehicles) < 80, "%d still flying" % len(gen.vehicles))
    return check.done()


def test_surveillance_mock():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
