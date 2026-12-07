"""build_road_route.py - work out the road route once, from the OpenStreetMap file on disk.

    python -m dispatch.build_road_route                       # Willow Run to U-M Hospital
    python -m dispatch.build_road_route --osm other.osm --out data/other.json \
        --from -83.53 42.238 --to -83.729 42.283

WHAT THIS IS FOR. The dispatcher demo compares a drone with an ambulance, and the ambulance has
to go by road. This reads the drivable roads out of the corridor's own OpenStreetMap extract
(MAirCorridor_Assets/osm_files), finds the quickest way between two points at the posted or
typical speed of each road, and writes the result as a small file the demo ships. The demo then
never needs the 474 MB extract, a routing service or a network connection.

WHY IT IS A ONE-OFF AND NOT PART OF THE DEMO. Reading the extract takes a minute or two, and the
route between two fixed places does not change. A real system would ask a routing service with
live traffic; that is the part roads.py mocks.

WHAT IT NEVER DOES. It does not call any routing or traffic service. It does not know about turn
restrictions, signals or live conditions: one-way streets and road class are all it uses.

The output is derived from OpenStreetMap data, (c) OpenStreetMap contributors, ODbL.
"""
import argparse
import heapq
import io
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

MPH = 0.44704

# Free-flow speed for a road with no posted limit in the data, by class, in m/s.
CLASS_SPEED = {
    "motorway": 70 * MPH, "motorway_link": 40 * MPH,
    "trunk": 55 * MPH, "trunk_link": 35 * MPH,
    "primary": 40 * MPH, "primary_link": 30 * MPH,
    "secondary": 35 * MPH, "secondary_link": 25 * MPH,
    "tertiary": 30 * MPH, "tertiary_link": 25 * MPH,
    "unclassified": 25 * MPH, "residential": 25 * MPH,
    "service": 12 * MPH,
}


def _metres(a, b):
    """Distance between two (lon, lat) points; a flat-earth step is exact enough at road scale."""
    k = math.cos(math.radians(0.5 * (a[1] + b[1])))
    return math.hypot((b[0] - a[0]) * 111320.0 * k, (b[1] - a[1]) * 110540.0)


def _speed(tags):
    kind = tags.get("highway")
    posted = tags.get("maxspeed", "")
    try:
        if posted.endswith("mph"):
            return float(posted[:-3].strip()) * MPH
        if posted.strip().isdigit():
            return float(posted) / 3.6
    except ValueError:
        pass
    return CLASS_SPEED[kind]


def read_roads(path, box):
    """Every drivable way that touches the box: (node ids, tags). And the nodes they use."""
    west, south, east, north = box
    nodes, ways = {}, []
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag == "node":
            lon, lat = float(el.get("lon")), float(el.get("lat"))
            if west <= lon <= east and south <= lat <= north:
                nodes[el.get("id")] = (lon, lat)
            el.clear()
        elif el.tag == "way":
            tags = {t.get("k"): t.get("v") for t in el.findall("tag")}
            if tags.get("highway") in CLASS_SPEED and tags.get("access") not in ("no", "private") \
                    and tags.get("area") != "yes":
                refs = [n.get("ref") for n in el.findall("nd")]
                ways.append((refs, tags))
            el.clear()
        elif el.tag == "relation":
            el.clear()
    return nodes, ways


def build_graph(nodes, ways):
    graph = {}
    for refs, tags in ways:
        speed = _speed(tags)
        oneway = tags.get("oneway")
        forward = oneway != "-1"
        backward = oneway == "-1" or not (oneway in ("yes", "1", "true")
                                          or tags.get("highway") in ("motorway", "motorway_link")
                                          or tags.get("junction") == "roundabout")
        info = (tags.get("highway"), tags.get("name") or tags.get("ref") or "", speed)
        for a, b in zip(refs, refs[1:]):
            if a not in nodes or b not in nodes:
                continue
            d = _metres(nodes[a], nodes[b])
            if forward:
                graph.setdefault(a, []).append((b, d, info))
            if backward:
                graph.setdefault(b, []).append((a, d, info))
    return graph


def main_network(graph):
    """The road points that can be driven both to and from the busiest point of the network.

    An extract has loose ends: a road cut at its edge, a one-way ramp whose other end is outside.
    A trip that starts or ends on one of those has no route, so both ends are put on the part of
    the network that everything else is joined to, in both directions."""
    back = {}
    for a, edges in graph.items():
        for b, d, info in edges:
            back.setdefault(b, []).append((a, d, info))

    def reach(start, edges_of):
        seen, stack = {start}, [start]
        while stack:
            for nxt, _, _ in edges_of.get(stack.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    best = set()
    for seed in sorted(graph, key=lambda k: -len(graph[k]))[:20]:
        if seed in best:
            continue
        both = reach(seed, graph) & reach(seed, back)
        if len(both) > len(best):
            best = both
    return best


def nearest(nodes, graph, point, kinds_ok=None, among=None):
    best, best_d = None, 1e18
    for key in graph:
        if among is not None and key not in among:
            continue
        if kinds_ok and not any(info[0] in kinds_ok for _, _, info in graph[key]):
            continue
        d = _metres(nodes[key], point)
        if d < best_d:
            best, best_d = key, d
    return best, best_d


def quickest(graph, start, goal):
    """Dijkstra on free-flow time. Returns [(node, edge info to reach it or None)]."""
    done, came = {}, {}
    heap = [(0.0, start, None, None)]
    while heap:
        t, node, prev, info = heapq.heappop(heap)
        if node in done:
            continue
        done[node] = t
        came[node] = (prev, info)
        if node == goal:
            break
        for nxt, d, edge in graph.get(node, ()):
            if nxt not in done:
                heapq.heappush(heap, (t + d / edge[2], nxt, node, edge))
    if goal not in done:
        return None
    out, node = [], goal
    while node is not None:
        prev, info = came[node]
        out.append((node, info))
        node = prev
    return out[::-1]


def main(argv=None):
    from toolpaths import ASSETS
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--osm", default=os.path.join(ASSETS, "osm_files", "fullcorridor.osm"))
    ap.add_argument("--out", default=os.path.join(HERE, "data", "road_route_yip_umh.json"))
    ap.add_argument("--from", dest="origin", nargs=2, type=float, default=[-83.5385, 42.2420],
                    metavar=("LON", "LAT"))
    ap.add_argument("--to", dest="dest", nargs=2, type=float, default=[-83.7278, 42.2829],
                    metavar=("LON", "LAT"))
    ap.add_argument("--from-name", default="Willow Run Airport (KYIP)")
    ap.add_argument("--to-name", default="University Hospital, emergency entrance")
    args = ap.parse_args(argv)

    a, b = tuple(args.origin), tuple(args.dest)
    pad = 0.03
    box = (min(a[0], b[0]) - pad, min(a[1], b[1]) - pad, max(a[0], b[0]) + pad, max(a[1], b[1]) + pad)
    print("reading %s (this takes a minute or two)" % args.osm, flush=True)
    nodes, ways = read_roads(args.osm, box)
    graph = build_graph(nodes, ways)
    print("%d road points, %d roads" % (len(graph), len(ways)))
    # Start and end on a real street, not a car park aisle that may not connect.
    streets = set(CLASS_SPEED) - {"service", "motorway", "motorway_link"}
    joined = main_network(graph)
    start, d0 = nearest(nodes, graph, a, streets, joined)
    goal, d1 = nearest(nodes, graph, b, streets, joined)
    print("start is %.0f m from the road, end %.0f m" % (d0, d1))
    path = quickest(graph, start, goal)
    if not path:
        raise SystemExit("no road route between those points in this extract")

    # One segment per run of the same road, so the file is small and reads like directions.
    segments = []
    for (node, info), (prev, _) in zip(path[1:], path):
        kind, name, speed = info
        d = _metres(nodes[prev], nodes[node])
        seg = segments[-1] if segments else None
        if seg is None or seg["name"] != name or seg["class"] != kind \
                or abs(seg["speed_ms"] - speed) > 0.01:
            seg = {"name": name, "class": kind, "speed_ms": round(speed, 2), "length_m": 0.0,
                   "points": [[round(nodes[prev][0], 6), round(nodes[prev][1], 6)]]}
            segments.append(seg)
        seg["length_m"] += d
        seg["points"].append([round(nodes[node][0], 6), round(nodes[node][1], 6)])
    for seg in segments:
        seg["length_m"] = round(seg["length_m"], 1)
    length = sum(s["length_m"] for s in segments)
    free = sum(s["length_m"] / s["speed_ms"] for s in segments)
    out = {"format": "maircorridor-road-route/1",
           "from": {"name": args.from_name, "lon": a[0], "lat": a[1]},
           "to": {"name": args.to_name, "lon": b[0], "lat": b[1]},
           "length_m": round(length, 1), "free_flow_s": round(free, 1),
           "source": "OpenStreetMap extract %s" % os.path.basename(args.osm),
           "attribution": "(c) OpenStreetMap contributors, ODbL",
           "NOTE": "Quickest route at posted or typical speeds, worked out offline by "
                   "build_road_route.py. No turn restrictions, signals or live traffic.",
           "segments": segments}
    with io.open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"))
        f.write("\n")
    print("%.1f km, %.1f min at free flow, %d segments -> %s"
          % (length / 1000.0, free / 60.0, len(segments), args.out))
    names = []
    for s in segments:
        if s["name"] and (not names or names[-1] != s["name"]):
            names.append(s["name"])
    print("via " + ", ".join(names))


if __name__ == "__main__":
    main()
