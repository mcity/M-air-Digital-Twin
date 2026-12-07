"""Proves the advisor, the observation nodes and the injected challenges do what they claim.

    python tests/test_dispatch_advisor.py

No simulator, no network and no landscape plan.

WHAT IS PROVED:
  * on the windy day the advisor warns of the headwind and of the battery reserve, and on the
    calm day it does not;
  * a failed observation node opens a gap in Remote ID coverage on the route, the advisor says
    where, and a drone in the gap is marked as not observed;
  * every challenge changes the scenario it is applied to and leaves the original alone;
  * stronger wind costs battery; a wind shift to a tailwind saves it;
  * a swarm and a helicopter become generated traffic with identifiers that cannot be real,
    and the advisor reports traffic near the route;
  * a jammer is flagged and says its effect is not simulated;
  * the ambulance is put on the road as a ground vehicle and gets there in about its time.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surveillance_checks import BOX, Checks, FlatTerrain             # noqa: E402

import adsb                                                          # noqa: E402
from dispatch import advisor, challenges, compare                    # noqa: E402
from dispatch.scenario import Scenario, SCENARIOS                    # noqa: E402
from surveillance.clock import ManualClock                           # noqa: E402
from surveillance.mock import geo                                    # noqa: E402
from surveillance.sources.mock import MockSource                     # noqa: E402


def ids(findings):
    return {f["id"]: f for f in findings}


def run():
    check = Checks()
    terrain = FlatTerrain()
    windy = Scenario.load(os.path.join(SCENARIOS, "kidney_windy_day.json"))
    calm = Scenario.load(os.path.join(SCENARIOS, "kidney_calm_day.json"))

    # ---- the advisor on the two days ---------------------------------------------------------
    found = advisor.advise(windy, terrain, compare.run(windy, terrain))
    by = ids(found)
    check("windy: warns of the headwind", by.get("headwind", {}).get("severity") == "warning",
          by.get("headwind", {}).get("text"))
    check("windy: warns the reserve is not met", by.get("battery", {}).get("severity") == "warning",
          by.get("battery", {}).get("text"))
    check("windy: flags turbulence", "turbulence" in by)
    check("most serious first", [f["severity"] for f in found]
          == sorted((f["severity"] for f in found), key=advisor.ORDER.get))
    check("every finding has its evidence", all("evidence" in f and f["text"] for f in found))
    by = ids(advisor.advise(windy, terrain))
    check("before a run it warns of wind, not battery", "headwind" in by and "battery" not in by)
    by = ids(advisor.advise(calm, terrain, compare.run(calm, terrain)))
    check("calm: no headwind warning", "headwind" not in by and "turbulence" not in by,
          sorted(by))
    check("calm: no battery warning", by.get("battery", {}).get("severity") != "warning")

    # ---- observation nodes -------------------------------------------------------------------
    route = advisor.sampled_route(windy.mission(), terrain)
    network = windy.nodes()
    check("with every node up the route is covered", network.gaps(route, "rid") == [],
          network.gaps(route, "rid"))
    failed = challenges.apply(windy, "node_down", {"ids": "N2"})
    gaps = failed.nodes().gaps(route, "rid")
    check("a failed node opens a gap", len(gaps) == 1 and gaps[0]["to_km"] - gaps[0]["from_km"] > 1.0,
          [(g["from_km"], g["to_km"]) for g in gaps])
    middle = gaps[0]["points"][len(gaps[0]["points"]) // 2] if gaps else (0, 0)
    drone = {"lon": middle[0], "lat": middle[1], "surveillance": "rid-standard"}
    seen = network.observe([drone])[0]
    unseen = failed.nodes().observe([drone])[0]
    check("a drone there is seen before and not after", seen["observed"] and not unseen["observed"],
          "%s -> %s" % (seen["seen_by"], unseen["seen_by"]))
    airliner = dict(drone, surveillance="adsb")
    check("ADS-B still reaches another node", failed.nodes().observe([airliner])[0]["observed"])
    by = ids(advisor.advise(failed, terrain))
    check("the advisor says where the gap is",
          by.get("nodes_down", {}).get("severity") == "warning"
          and by["nodes_down"]["evidence"]["gaps_km"], by.get("nodes_down", {}).get("text"))
    try:
        challenges.apply(windy, "node_down", {"ids": "N99"})
        check("an unknown node is refused", False)
    except ValueError as e:
        check("an unknown node is refused", True, e)

    # ---- challenges --------------------------------------------------------------------------
    before = compare.run(windy, terrain)["drone"]["battery_end_pct"]
    stronger = challenges.apply(windy, "wind_stronger", {"scale": 1.2})
    check("the original scenario is left alone",
          windy.challenges == [] and windy.data["wind"]["surface"]["speed_ms"] == 7.5)
    check("a challenge is listed on the copy",
          [c["type"] for c in stronger.challenges] == ["wind_stronger"])
    after = compare.run(stronger, terrain)["drone"]
    check("stronger wind costs battery",
          not after["arrived"] or after["battery_end_pct"] < before - 5.0,
          "%.1f%% -> %.1f%%" % (before, after["battery_end_pct"]))
    turned = challenges.apply(windy, "wind_shift", {"at_min": 3, "from_deg": 106,
                                                   "speed_scale": 1.0})
    after = compare.run(turned, terrain)["drone"]
    check("a shift to a tailwind saves battery", after["battery_end_pct"] > before + 20.0,
          "%.1f%% -> %.1f%%" % (before, after["battery_end_pct"]))
    check("and the advisor mentions the shift", "wind_shift" in ids(advisor.advise(turned, terrain)))

    jammed = challenges.apply(windy, "jammer", {"at_km": 10, "radius_m": 1000})
    hit = [f for f in advisor.advise(jammed, terrain) if f["id"].startswith("jammer")]
    check("a jammer on the route is flagged",
          len(hit) == 1 and hit[0]["evidence"]["simulated_effect"] is False
          and "not simulated" in hit[0]["text"], hit and hit[0]["text"])

    crowded = challenges.apply(windy, "rogue_swarm", {"count": 5, "at_km": 8}, terrain)
    crowded = challenges.apply(crowded, "crewed_aircraft", {}, terrain)
    check("challenges stack", [c["type"] for c in crowded.challenges]
          == ["rogue_swarm", "crewed_aircraft"])
    traffic = challenges.traffic_scenario(crowded, challenges.ambulance_entry(
        crowded.road(), crowded.data["ambulance"], terrain))
    check("the traffic file itself is not changed",
          len(challenges.traffic_scenario(windy).get("aircraft") or []) == 0)
    kinds = [a["type"] for a in traffic["aircraft"]]
    check("swarm, helicopter and ambulance are in the traffic",
          kinds.count("drone_part107") == 5 and "helicopter_medevac" in kinds
          and "ground_vehicle" in kinds, kinds)
    traffic["background"] = []
    datum = adsb.Datum(offset=34.0)
    clock = ManualClock()
    source = MockSource(traffic, box=BOX, datum=datum, clock=clock)
    picture = adsb.Picture(source, terrain, datum, BOX)
    seen_ids, near, ambulance_gone, last = set(), False, None, None
    for second in range(1300):
        clock.advance(1.0)
        payload = picture.update()
        for craft in payload["aircraft"]:
            seen_ids.add(craft.get("callsign") or craft["icao24"])
        if second == 60:
            near = any(f["id"].startswith("traffic_")
                       for f in advisor.advise(crowded, terrain, None, picture.tracks, datum))
        amb = [c for c in payload["aircraft"] if c.get("callsign") == "SIMAMB1"]
        if amb:
            last = amb[0]
        elif last is not None and ambulance_gone is None:
            ambulance_gone = second
    check("everything generated is marked synthetic and named SIM",
          all(c["synthetic"] for c in payload["aircraft"])
          and all(str(name).replace("rid:", "").startswith("SIM") for name in seen_ids),
          sorted(seen_ids)[:6])
    check("the advisor reports the swarm near the route", near)
    check("the ambulance is drawn as a ground vehicle", last is not None and last["class"] == "vehicle",
          last and last["class"])
    end = crowded.road().pieces[-1]["b"]
    planned = compare.run(crowded, terrain)["ambulance"]["duration_s"]
    check("and reaches the hospital in about its time",
          ambulance_gone is not None and abs(ambulance_gone - planned) < 90.0
          and geo.distance(last["lon"], last["lat"], end[0], end[1]) < 150.0,
          "gone at %s s, planned %.0f s" % (ambulance_gone, planned))
    try:
        challenges.apply(windy, "meteor")
        check("an unknown challenge is refused", False)
    except ValueError as e:
        check("an unknown challenge is refused", True, e)
    return check.done()


def test_dispatch_advisor():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
