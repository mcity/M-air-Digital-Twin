"""compare.py - run the trip both ways, apply the reserve rule, and say which vehicle goes.

    python -m dispatch.compare                              # the windy-day kidney delivery
    python -m dispatch.compare scenarios/kidney_calm_day.json
    python -m dispatch.compare --json > result.json

WHAT THIS IS FOR. The dispatcher's decision in one place. The drone is flown on paper through
the day's wind (energy.py) and the ambulance driven on paper through the day's roads (roads.py).
Then the policy is applied exactly as it is written: the drone may be used only if it arrives,
and arrives with at least the reserve. If it may be used and is quicker, it goes; otherwise the
ambulance does. The reason is given in words a dispatcher would use.

WHY THE RULE IS APPLIED HERE AND NOWHERE ELSE. The models report; they do not judge. Keeping the
rule in one function means the dashboard, the command line and the tests cannot disagree about
what "passes" means.

WHAT IT NEVER DOES. It does not dispatch anything, and it is not advice for a real delivery:
every input is a stand-in.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from dispatch.energy import simulate_drone_trip                                    # noqa: E402
from dispatch.roads import simulate_ground_trip                                    # noqa: E402
from dispatch.scenario import Scenario                                             # noqa: E402


def minutes(seconds):
    return "%d min %02d s" % (int(seconds // 60), int(round(seconds % 60)) % 60)


def decide(drone, ambulance, policy):
    """The verdict: {"vehicle", "drone_allowed", "reason", "margin_pct", "time_difference_s"}."""
    reserve = float(policy["min_reserve_pct"])
    margin = drone["battery_end_pct"] - reserve
    difference = ambulance["duration_s"] - drone["duration_s"]      # positive: drone is quicker
    if not drone["arrived"]:
        allowed = False
        why = ("The drone does not complete the trip: %s."
               % ("it cannot make headway against the wind" if drone["could_not_make_headway"]
                  else "its battery is empty %s into the flight"
                       % minutes(drone["battery_empty_at_s"] or 0.0)))
    elif margin < 0.0:
        allowed = False
        why = ("The drone would land with %.0f%% battery, below the %.0f%% reserve the policy "
               "requires." % (drone["battery_end_pct"], reserve))
    else:
        allowed = True
        why = ("The drone lands with %.0f%% battery, which meets the %.0f%% reserve."
               % (drone["battery_end_pct"], reserve))
    if allowed and difference >= 0.0:
        vehicle = "drone"
        why += " It is also %s quicker than the ambulance." % minutes(difference)
    elif allowed:
        vehicle = "ambulance"
        why += " But the ambulance is %s quicker." % minutes(-difference)
    else:
        vehicle = "ambulance"
        if drone["arrived"] and difference > 0.0:
            why += " The ambulance is %s slower and not at risk." % minutes(difference)
    return {"vehicle": vehicle, "drone_allowed": allowed, "reason": why,
            "margin_pct": round(margin, 1), "time_difference_s": round(difference, 1),
            "min_reserve_pct": reserve}


def run(scenario, terrain):
    """Both trips and the verdict for a scenario."""
    drone = simulate_drone_trip(scenario.mission(), terrain, scenario.wind(),
                                scenario.data["drone"])
    ambulance = simulate_ground_trip(scenario.road(), scenario.data["ambulance"])
    return {"scenario": scenario.name, "synthetic": True, "policy": scenario.policy,
            "drone": drone, "ambulance": ambulance,
            "verdict": decide(drone, ambulance, scenario.policy)}


def summary(result):
    d, a, v = result["drone"], result["ambulance"], result["verdict"]
    lines = ["%s" % result["scenario"],
             "  drone      %-14s %s   (mean headwind %.1f m/s, %.1f km)"
             % (minutes(d["duration_s"]) if d["arrived"] else "does not arrive",
                "lands with %5.1f%% battery" % d["battery_end_pct"] if d["arrived"]
                else "battery empty in flight   ",
                d["mean_headwind_ms"], d["distance_m"] / 1000.0),
             "  ambulance  %-14s                             (%.1f km by road)"
             % (minutes(a["duration_s"]), a["distance_m"] / 1000.0),
             "  policy     drone only with at least %.0f%% battery in reserve"
             % v["min_reserve_pct"],
             "  SEND THE %s. %s" % (v["vehicle"].upper(), v["reason"])]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("scenario", nargs="?", help="a scenario file (default: the windy day)")
    ap.add_argument("--json", action="store_true", help="print the whole result as JSON")
    args = ap.parse_args(argv)
    from flightplan import Terrain
    scenario = Scenario.load(args.scenario)
    result = run(scenario, Terrain(scenario.mission().plan))
    print(json.dumps(result) if args.json else summary(result))


if __name__ == "__main__":
    main()
