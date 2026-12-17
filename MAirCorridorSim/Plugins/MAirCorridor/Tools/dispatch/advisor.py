"""advisor.py - the planning advisor: what a dispatcher should be told before choosing.

    Used by the dashboard and by `python -m dispatch.advisor`.

WHAT THIS IS FOR. A dispatcher under time pressure should not have to read a wind chart, a
traffic list and a coverage map and put them together. The advisor reads them and says the few
things that matter, most serious first, each in a sentence with the numbers behind it: the
headwind at flight height is high, the battery will be below the reserve, there is a helicopter
near the route, nobody can see Remote ID between kilometres 4 and 8.

EVERY FINDING HAS A SEVERITY ("warning", "caution" or "info"), a short title, a sentence, and
the evidence as plain numbers, so the screen can show it and a test can check it.

IT ADVISES AND DOES NOT DECIDE. Which vehicle goes is compare.py's verdict under the policy. A
warning here does not forbid a flight; it says what to look at.

THE THRESHOLDS ARE ILLUSTRATIVE and are written below where they can be seen and changed.

WHAT IT NEVER DOES. It makes no forecast and reads no live data: it judges the stand-in sources
it is handed.
"""
from surveillance.mock import geo

from dispatch import wind as wind_module
from dispatch.energy import route_points

ORDER = {"warning": 0, "caution": 1, "info": 2}

LIMITS = {
    "headwind_caution_ms": 6.0, "headwind_warning_ms": 10.0,
    "gust_excess_caution_ms": 3.0, "gust_excess_warning_ms": 5.0,
    "site_gust_caution_ms": 9.0, "site_gust_warning_ms": 13.0, "site_height_m": 10.0,
    "traffic_horizontal_m": 1500.0, "traffic_vertical_m": 300.0,
    "reserve_caution_margin_pct": 10.0,
}


def finding(key, severity, title, text, **evidence):
    return {"id": key, "severity": severity, "title": title, "text": text, "evidence": evidence}


def sampled_route(mission, terrain, every_m=200.0):
    """The drone's route as points every so often: [(lon, lat, agl_m)]."""
    points = route_points(mission, terrain)
    out = []
    for a, b in zip(points, points[1:]):
        length = geo.distance(a[0], a[1], b[0], b[1])
        track = geo.bearing(a[0], a[1], b[0], b[1])
        steps = max(1, int(length // every_m))
        for i in range(steps):
            part = i / steps
            lon, lat = geo.move(a[0], a[1], track, length * part)
            agl = (a[2] - a[3]) + ((b[2] - b[3]) - (a[2] - a[3])) * part
            out.append((lon, lat, agl))
    last = points[-1]
    out.append((last[0], last[1], last[2] - last[3]))
    return out


def wind_profile(scenario, terrain, mission=None, every_m=200.0):
    """The wind along the drone's route at the height it flies, for a chart."""
    mission = mission or scenario.mission()
    return wind_module.along_path(sampled_route(mission, terrain, every_m), scenario.wind())


def advise(scenario, terrain, result=None, aircraft=None, datum=None, limits=None):
    """Every finding for a scenario, most serious first.

    `result` is compare.run()'s, when the trips have been run. `aircraft` is the current traffic
    as adsb.Aircraft objects (surveillance tracks), with `datum` the adsb.Datum to place them."""
    lim = dict(LIMITS, **(limits or {}))
    mission = scenario.mission()
    source = scenario.wind()
    route = sampled_route(mission, terrain)
    profile = wind_module.along_path(route, source)
    reserve = float(scenario.policy["min_reserve_pct"])
    out = []

    # ---- wind at flight height ---------------------------------------------------------------
    if profile:
        heads = [row["headwind_ms"] for row in profile]
        mean, worst = sum(heads) / len(heads), max(heads)
        agl = sum(p[2] for p in route) / len(route)
        if mean >= lim["headwind_caution_ms"]:
            severe = mean >= lim["headwind_warning_ms"]
            out.append(finding(
                "headwind", "warning" if severe else "caution",
                "High headwind at flight altitude" if severe else "Headwind at flight altitude",
                "The forecast puts a %.0f m/s headwind on the route at %.0f m above ground "
                "(up to %.0f m/s). Expect a much higher battery drain than in still air."
                % (mean, agl, worst),
                mean_headwind_ms=round(mean, 1), max_headwind_ms=round(worst, 1),
                flight_agl_m=round(agl), source=source.name))
        elif mean <= -lim["headwind_caution_ms"]:
            out.append(finding(
                "tailwind", "info", "Tailwind at flight altitude",
                "The forecast puts a %.0f m/s tailwind on the route." % -mean,
                mean_tailwind_ms=round(-mean, 1), source=source.name))
        excess = max(row["gust_ms"] - row["speed_ms"] for row in profile)
        if excess >= lim["gust_excess_caution_ms"]:
            out.append(finding(
                "turbulence", "warning" if excess >= lim["gust_excess_warning_ms"] else "caution",
                "Gusts and turbulence along the route",
                "Gusts run up to %.0f m/s above the mean wind at flight altitude. Turbulence "
                "adds to battery drain and may exceed the airframe's wind limits." % excess,
                gust_excess_ms=round(excess, 1), source=source.name))

    # ---- wind where it takes off and lands ---------------------------------------------------
    for label, place in (("launch", scenario.request["from"]), ("landing", scenario.request["to"])):
        here = source.at(float(place["lon"]), float(place["lat"]), lim["site_height_m"])
        if here.gust_ms >= lim["site_gust_caution_ms"]:
            out.append(finding(
                "site_wind_" + label,
                "warning" if here.gust_ms >= lim["site_gust_warning_ms"] else "caution",
                "Gusty at the %s site" % label,
                "Surface wind at %s is %.0f m/s gusting %.0f from %03.0f degrees."
                % (place.get("name", label), here.speed_ms, here.gust_ms, here.from_deg),
                **here.as_dict()))

    if getattr(source, "shifts", None):
        first = source.shifts[0]
        out.append(finding(
            "wind_shift", "caution", "Wind shift forecast during the flight",
            "The wind is forecast to change about %d min after launch. The battery estimate "
            "depends on when the drone meets it." % round(float(first.get("at_s", 0)) / 60.0),
            at_s=float(first.get("at_s", 0))))

    # ---- the battery, once the trip has been run ---------------------------------------------
    if result:
        drone = result["drone"]
        if not drone["arrived"]:
            out.append(finding(
                "battery", "warning", "The drone does not complete the trip",
                "In this wind the simulated drone %s."
                % ("cannot make headway" if drone["could_not_make_headway"]
                   else "runs out of battery before it arrives"),
                battery_end_pct=drone["battery_end_pct"]))
        elif drone["battery_end_pct"] < reserve:
            out.append(finding(
                "battery", "warning", "Battery reserve not met",
                "The simulated drone lands with %.0f%% battery; the policy requires %.0f%%. "
                "Excess headwind drains the battery past the required reserve."
                % (drone["battery_end_pct"], reserve),
                battery_end_pct=drone["battery_end_pct"], min_reserve_pct=reserve))
        elif drone["battery_end_pct"] < reserve + lim["reserve_caution_margin_pct"]:
            out.append(finding(
                "battery", "caution", "Battery reserve is close",
                "The simulated drone lands with %.0f%% battery, only %.0f points above the "
                "%.0f%% reserve." % (drone["battery_end_pct"],
                                     drone["battery_end_pct"] - reserve, reserve),
                battery_end_pct=drone["battery_end_pct"], min_reserve_pct=reserve))
        if drone.get("slowed_by_wind"):
            out.append(finding(
                "slowed", "caution", "The drone cannot hold its planned speed",
                "The headwind is more than the airframe can fly its planned ground speed "
                "into, so the trip takes longer than planned."))

    # ---- traffic near the route --------------------------------------------------------------
    if aircraft:
        import adsb
        airborne = [a for a in aircraft if adsb.CATEGORY_CLASS.get(a.category) != "vehicle"]
        offset = datum if datum is not None else 0.0
        near = adsb.conflicts(mission, terrain, airborne, lim["traffic_horizontal_m"],
                              lim["traffic_vertical_m"], offset)
        drones = [h for h in near if adsb.CATEGORY_CLASS.get(h["aircraft"].category) == "uav"]
        if len(drones) > 2:
            # A swarm is one thing to be told about, not a line for each drone in it.
            near = [h for h in near if h not in drones]
            first = drones[0]
            out.append(finding(
                "traffic_drones", "warning", "%d drones near the route" % len(drones),
                "%d drones broadcasting Remote ID are within %.0f m of the route near %s; the "
                "nearest is %.0f m from it and %+.0f m in height."
                % (len(drones), lim["traffic_horizontal_m"], first["leg_name"],
                   first["horizontal_m"], first["vertical_m"]),
                count=len(drones), nearest_m=first["horizontal_m"],
                ids=[h["aircraft"].icao24 for h in drones]))
        for hit in near[:4]:
            craft = hit["aircraft"]
            live = not getattr(craft, "synthetic", True)      # a real one, from a receiver
            rid = str(getattr(craft, "surveillance", "")).startswith("rid")
            crewed = adsb.CATEGORY_CLASS.get(craft.category) not in ("uav",)
            out.append(finding(
                "traffic_%s" % craft.icao24, "warning" if crewed else "caution",
                ("Crewed aircraft near the route" if crewed else "Drone near the route"),
                "%s (%s) is %.0f m from the route and %+.0f m in height from it, near %s."
                % (craft.callsign or craft.icao24,
                   ("live " if live else "") + ("Remote ID" if rid else "ADS-B"),
                   hit["horizontal_m"], hit["vertical_m"], hit["leg_name"]),
                icao24=craft.icao24, callsign=craft.callsign, horizontal_m=hit["horizontal_m"],
                vertical_m=hit["vertical_m"], synthetic=bool(getattr(craft, "synthetic", False))))

    # ---- what the team can see ---------------------------------------------------------------
    network = scenario.nodes()
    if network.nodes:
        gaps = network.gaps(route, "rid")
        failed = network.down()
        lost = network.lost_by_failures(route, "rid")
        if failed:
            out.append(finding(
                "nodes_down", "warning" if lost else "caution",
                "%d observation node%s down" % (len(failed), "" if len(failed) == 1 else "s"),
                "%s %s not reporting.%s"
                % (", ".join(n["name"] for n in failed), "is" if len(failed) == 1 else "are",
                   "" if not lost else " Drones broadcasting Remote ID would not be seen along "
                   + " and ".join("km %.1f to %.1f" % (g["from_km"], g["to_km"]) for g in lost)
                   + " of the route."),
                nodes=[n["id"] for n in failed],
                gaps_km=[[g["from_km"], g["to_km"]] for g in lost]))
        elif gaps:
            out.append(finding(
                "coverage", "caution", "Remote ID coverage gap on the route",
                "No node covers " + " and ".join(
                    "km %.1f to %.1f" % (g["from_km"], g["to_km"]) for g in gaps) + ".",
                gaps_km=[[g["from_km"], g["to_km"]] for g in gaps]))

    # ---- jammers -----------------------------------------------------------------------------
    for zone in scenario.data.get("jammers") or []:
        inside = [i for i, p in enumerate(route)
                  if geo.distance(zone["lon"], zone["lat"], p[0], p[1]) <= float(zone["radius_m"])]
        if inside:
            out.append(finding(
                "jammer_%s" % zone.get("id", "zone"), "warning",
                "Reported GNSS interference on the route",
                "%s covers about %.1f km of the route. Position and Remote ID quality would be "
                "degraded there. (Shown as a zone only: its effect is not simulated.)"
                % (zone.get("name", "An interference zone"), len(inside) * 0.2),
                radius_m=float(zone["radius_m"]), simulated_effect=False))

    # ---- the road ----------------------------------------------------------------------------
    road = scenario.road()
    heavy = [r for r in road.coloured() if r["level"] in ("heavy", "stopped")]
    if heavy:
        out.append(finding(
            "road_traffic", "info", "Heavy road traffic on the ambulance route",
            "Slow traffic on %s (%.1f km in all)."
            % (", ".join(sorted({r["road"] or "an unnamed road" for r in heavy})),
               sum(r["length_m"] for r in heavy) / 1000.0),
            source=road.describe()["source"]))

    # ---- declared airspace and geofences -----------------------------------------------------
    try:
        import os
        import airspace
        import geofences
        from toolpaths import PLUGIN
        spawn = airspace.start_of(mission, terrain, os.path.join(PLUGIN, "AirSim", "sim_config"))
        intent = airspace.OperationalIntent.from_mission(mission, terrain, spawn_ned=spawn)
        verdict = geofences.check(intent, mission, terrain,
                                  fences=geofences.load_geofences(terrain))
        for text in verdict.rejections[:3]:
            out.append(finding("airspace", "warning", "The route would be rejected", str(text)))
        for text in verdict.advisories[:3]:
            out.append(finding("airspace_advisory", "info", "Airspace advisory", str(text)))
    except Exception as e:           # a stand-in landscape in a test has no airspace to check
        out.append(finding("airspace_unchecked", "info", "Airspace was not checked",
                           "The strategic airspace check could not run here (%s)."
                           % (str(e) or e.__class__.__name__)))

    out.sort(key=lambda f: ORDER.get(f["severity"], 9))
    return out


def main(argv=None):
    import argparse
    from dispatch import compare
    from dispatch.scenario import Scenario
    from flightplan import Terrain
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("scenario", nargs="?")
    args = ap.parse_args(argv)
    scenario = Scenario.load(args.scenario)
    terrain = Terrain(scenario.mission().plan)
    for f in advise(scenario, terrain, compare.run(scenario, terrain)):
        print("%-8s %s\n         %s" % (f["severity"].upper(), f["title"], f["text"]))


if __name__ == "__main__":
    main()
