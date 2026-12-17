"""dispatch_server.py - the dispatcher's dashboard, served to a browser on this machine.

    python dispatch_server.py                          # then open http://127.0.0.1:8765
    python dispatch_server.py --scenario dispatch/scenarios/kidney_calm_day.json --port 8800
    python dispatch_server.py --api-url http://HOST:PORT/...     real aircraft beside the generated

WHAT THIS IS FOR. A demonstration of the twin as a dispatcher's tool: one page with a map of the
route, the live picture around it (road traffic, ADS-B, Remote ID, the observation nodes), the
wind along the path, the planning advisor's warnings, and a button that runs the trip as a drone
and as an ambulance and says which should go under the battery reserve policy. Adverse
conditions can be added on purpose, and the drone's trip can then be flown in the simulator.

WHAT IS REAL AND WHAT IS A STAND-IN. The map, the landscape, the road route and the flight in the
simulator are real. The wind forecast, the road congestion, the traffic, the observation nodes
and the vehicles' figures are stand-ins made by the dispatch package, and every one is labelled
on the page. With --api-url, real aircraft from that ADS-B receiver or service are shown as well,
marked live. See DISPATCH_DEMO.md.

HOW IT IS PUT TOGETHER. This file is only the web server: it holds the current scenario, asks
the dispatch package for answers, and hands them to the page as JSON. It uses Python's own HTTP
server, so there is nothing to install.

IT NEVER CONNECTS TO THE SIMULATOR. The simulator serves one client, and that client is the
flight. "Fly in simulator" starts fly_mission.py as a separate program, the way the planner
does, and reads the TRACK, STATE and ENERGY lines it prints.

WHAT IT NEVER DOES. It listens on this machine only (127.0.0.1) and has no accounts, so it must
not be put on a network as it is. It contacts no outside service except OpenStreetMap's tile
server for the map background, through the same cache and with the same manners as the planner.
"""
import argparse
import io
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from toolpaths import HERE, tool_command

import adsb
from dispatch import advisor, challenges, compare
from dispatch.scenario import Scenario, SCENARIOS
from surveillance.clock import PacedClock
from surveillance.mock.encounters import MissionTimeline
from surveillance.sources.mock import MockSource

WEB = os.path.join(HERE, "dispatch", "web")
RUN_DIR = os.path.join(HERE, "dispatch", ".run")
LOG_LINES = 300
TRACK_KEEP = 4000


class Flight:
    """fly_mission.py as a separate program, and what it has printed so far."""

    def __init__(self, terrain):
        self.terrain = terrain
        self.process = None
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.track = []               # [lon, lat] as flown
        self.energy = []              # ENERGY rows, thinned
        self.latest = None
        self.state = None
        self.end = None
        self.log = []
        self.started_at = None
        self.exit_code = None
        self.rate = None

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self, argv):
        if self.running:
            raise ValueError("a flight is already running")
        with self.lock:
            self.reset()
            self.started_at = time.time()
        self.process = subprocess.Popen(
            argv, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
        threading.Thread(target=self._read, args=(self.process,), daemon=True).start()

    def stop(self):
        """Ask it to finish and close its files, as the planner's Stop does."""
        p = self.process
        if not p or p.poll() is not None:
            return
        try:
            p.stdin.write("stop\n")
            p.stdin.flush()
            p.stdin.close()
        except (OSError, ValueError):
            pass

    def _read(self, process):
        for line in process.stdout:
            line = line.rstrip("\n")
            try:
                self._line(line)
            except Exception:            # one odd line must not end the reading
                pass
        code = process.wait()
        with self.lock:
            self.exit_code = code
            self.log.append("(the flight program ended with code %s)" % code)

    def _line(self, line):
        with self.lock:
            if line.startswith("TRACK "):
                row = json.loads(line[6:])
                lon, lat = self.terrain.lonlat_from_ned(row["north"], row["east"])
                if not self.track or len(self.track) < TRACK_KEEP:
                    self.track.append([round(lon, 6), round(lat, 6)])
                else:
                    self.track[-1] = [round(lon, 6), round(lat, 6)]
                self.latest = dict(self.latest or {}, lon=lon, lat=lat,
                                   elevation_m=round(self.terrain.elevation_from_down(row["down"]), 1),
                                   deviation_m=row.get("deviation"),
                                   conformance=(row.get("conformance") or {}).get("text"))
                return
            if line.startswith("ENERGY_END "):
                self.end = json.loads(line[11:])
            elif line.startswith("ENERGY "):
                row = json.loads(line[7:])
                self.latest = dict(self.latest or {}, **{k: row[k] for k in (
                    "t", "battery_pct", "headwind_ms", "airspeed_ms", "ground_ms", "power_w",
                    "wind_ms", "wind_from_deg", "agl_m")})
                if not self.energy or row["t"] - self.energy[-1]["t"] >= 5.0:
                    self.energy.append({"t": row["t"], "battery_pct": row["battery_pct"],
                                        "headwind_ms": row["headwind_ms"]})
                return
            elif line.startswith("STATE "):
                self.state = json.loads(line[6:])
            elif line.startswith("speed:"):
                self.rate = line
            self.log.append(line[:300])
            del self.log[:-LOG_LINES]

    def status(self):
        with self.lock:
            return {"running": self.running, "started_at": self.started_at,
                    "exit_code": self.exit_code, "state": self.state, "latest": self.latest,
                    "end": self.end, "track": list(self.track), "energy": list(self.energy),
                    "rate": self.rate, "log": self.log[-40:]}


class Demo:
    """The current scenario and everything worked out from it."""

    def __init__(self, scenario_path=None, api_url=None, accept_terms=False):
        from flightplan import Terrain
        self.lock = threading.RLock()
        self.base = Scenario.load(scenario_path)
        self.scenario = self.base.copy()
        self.terrain = Terrain(self.scenario.mission().plan)
        self.result = None
        self.result_stale = False
        self.flight = Flight(self.terrain)
        self.datum = adsb.Datum.default(None)
        self.box = adsb.box_for(self.terrain)
        self.picture = None
        self.payload = None
        self.stopping = threading.Event()
        # REAL AIRCRAFT, from a link. Their own feed with its own thread, never _traffic_loop:
        # that one holds the lock while it asks, which is nothing for the generator and would
        # freeze the page for as long as a slow receiver took to answer. Challenges and reset
        # change what is generated and leave this alone. It writes no snapshot, because a flight
        # started from the page writes the level's file itself.
        self.live = None
        if api_url:
            from surveillance.sources.adsbx_api import AdsbxApiSource
            source = AdsbxApiSource.from_url(api_url, self.box, accept_terms=accept_terms,
                                             quiet=True)
            source.open()
            self.live = adsb.Feed(self.terrain, box=self.box, offset=self.datum, source=source)
            self.live.start()
        self._restart_traffic()
        threading.Thread(target=self._traffic_loop, daemon=True).start()

    # ---- traffic -----------------------------------------------------------------------------
    def _restart_traffic(self):
        """A new picture from the scenario's traffic and whatever challenges have added."""
        with self.lock:
            mission = self.scenario.mission()
            source = MockSource(challenges.traffic_scenario(self.scenario), box=self.box,
                                datum=self.datum, clock=PacedClock(),
                                ownship=MissionTimeline(mission, self.terrain))
            self.picture = adsb.Picture(source, self.terrain, self.datum, self.box)
            self.payload = None

    def _traffic_loop(self):
        while not self.stopping.wait(1.0):
            with self.lock:
                try:
                    self.payload = self.picture.update()
                except Exception as e:
                    self.payload = {"aircraft": [], "health": {"state": "failed", "reason": str(e)}}

    def traffic(self):
        with self.lock:
            payload = self.payload or {"aircraft": [], "health": {"state": "starting"}}
            seen = self.scenario.nodes().observe(payload.get("aircraft") or [])
        live = None
        if self.live:
            # The receiver heard it, so it is observed whatever the mocked nodes cover.
            name = self.live.source_name
            rows = [dict(a, observed=True, seen_by=[name], live=True) for a in self.live.now()]
            seen = seen + rows
            live = {"source": name, "count": len(rows), "health": self.live.status()}
        keep = ("icao24", "callsign", "lon", "lat", "altitude_m", "agl_m", "speed_ms",
                "track_deg", "climb_ms", "class", "surveillance", "synthetic", "source",
                "observed", "seen_by", "ids", "live", "on_ground")
        return {"aircraft": [{k: a.get(k) for k in keep} for a in seen],
                "health": payload.get("health"), "source": payload.get("source"), "live": live,
                "synthetic": True, "sim_time": payload.get("sim_time")}

    # ---- the page's whole state --------------------------------------------------------------
    def scenarios(self):
        out = []
        for name in sorted(os.listdir(SCENARIOS)):
            if name.endswith(".json"):
                try:
                    out.append({"file": name,
                                "name": Scenario.load(os.path.join(SCENARIOS, name)).name})
                except Exception:
                    pass
        return out

    def state(self):
        with self.lock:
            s, terrain = self.scenario, self.terrain
            mission = s.mission()
            route = advisor.sampled_route(mission, terrain)
            road = s.road()
            network = s.nodes()
            source = s.wind()
            sites = {}
            for key in ("from", "to"):
                place = s.request[key]
                sites[key] = dict(source.at(float(place["lon"]), float(place["lat"]), 10.0).as_dict(),
                                  name=place.get("name"))
            tracks = list(self.picture.tracks) if self.picture else []
            if self.live:
                # Not those on the ground: the route starts at an airport, and a parked aircraft
                # is not traffic in its way.
                tracks += [a for a in self.live.live_aircraft() if not a.on_ground]
            return {
                "scenario": {"name": s.name, "file": os.path.basename(self.base.path),
                             "request": s.request, "policy": s.policy,
                             "drone": s.data["drone"], "ambulance": s.data["ambulance"],
                             "challenges": s.challenges, "synthetic": True},
                "scenarios": self.scenarios(),
                "live": self.live.source_name if self.live else None,
                "catalog": challenges.CATALOG,
                "route": {"waypoints": [{"name": w.name, "lon": w.lon, "lat": w.lat,
                                         "height": w.height, "speed": w.speed}
                                        for w in mission.waypoints],
                          "length_m": mission.distance_m(terrain)},
                "road": {"runs": road.coloured(), "length_m": round(road.length_m, 1),
                         "free_flow_s": round(road.free_flow_s(), 1),
                         "ordinary_traffic_s": round(road.traffic_s(), 1), **road.describe()},
                "nodes": {"list": network.as_dicts(), "gaps": network.gaps(route, "rid"),
                          "synthetic": True},
                "jammers": s.data.get("jammers") or [],
                "wind": {"profile": advisor.wind_profile(s, terrain, mission, 400.0),
                         "sites": sites, **source.describe()},
                "advisor": advisor.advise(s, terrain, self.result if not self.result_stale else None,
                                          tracks, self.datum),
                "result": self.result, "result_stale": self.result_stale,
                "flight": self.flight.status(),
            }

    # ---- actions -----------------------------------------------------------------------------
    def run(self):
        with self.lock:
            self.result = compare.run(self.scenario, self.terrain)
            self.result_stale = False
        return self.state()

    def _changed(self, traffic=False):
        self.result_stale = self.result is not None
        if traffic:
            self._restart_traffic()
        if self.flight.running:
            self._write_conditions()         # the flight reads the file again and takes it up

    def challenge(self, kind, params):
        with self.lock:
            self.scenario = challenges.apply(self.scenario, kind, params, self.terrain)
            self._changed(traffic=kind in ("rogue_swarm", "crewed_aircraft"))
        return self.state()

    def reset(self, scenario_file=None):
        with self.lock:
            if scenario_file:
                path = os.path.join(SCENARIOS, os.path.basename(scenario_file))
                self.base = Scenario.load(path)
                self.result = None
            self.scenario = self.base.copy()
            self._changed(traffic=True)
        return self.state()

    # ---- the flight in the simulator ---------------------------------------------------------
    def _write_conditions(self):
        """The current scenario, challenges and all, as a file the flight can read: names made
        whole paths, because the file is not where the scenario's own was."""
        os.makedirs(RUN_DIR, exist_ok=True)
        s = self.scenario
        data = json.loads(json.dumps(s.data))
        data["mission"] = s.mission_path
        data["road"]["route"] = s.resolve(s.data["road"]["route"])
        data["traffic"] = s.traffic_path
        data["nodes"] = s.resolve(s.data.get("nodes"))
        path = os.path.join(RUN_DIR, "conditions.json")
        with io.open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=1)
        os.replace(path + ".tmp", path)
        return path

    def fly(self, time_scale=1.0, dry_run=False):
        with self.lock:
            s = self.scenario
            conditions = self._write_conditions()
            entry = challenges.ambulance_entry(s.road(), s.data["ambulance"], self.terrain)
            traffic = os.path.join(RUN_DIR, "traffic.json")
            with io.open(traffic, "w", encoding="utf-8", newline="\n") as f:
                json.dump(challenges.traffic_scenario(s, entry), f, indent=1)
            argv = tool_command("fly_mission.py", s.mission_path, "--stop-on-stdin",
                                "--conditions", conditions, "--traffic", traffic,
                                "--no-video",
                                "--time-scale", "%g" % max(0.1, min(16.0, float(time_scale))))
            if dry_run:
                argv.append("--dry-run")
            self.flight.start(argv)
        return self.flight.status()


class Handler(BaseHTTPRequestHandler):
    demo = None
    server_version = "MAirDispatch/1"

    def log_message(self, fmt, *args):            # quiet: the page polls once a second
        pass

    def _send(self, code, body, kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if kind == "image/png" else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(min(length, 1 << 20)).decode("utf-8") or "{}")

    def _tile(self, parts):
        from mapview import CACHE, TILE_URL, USER_AGENT
        try:
            z, x, y = int(parts[0]), int(parts[1]), int(parts[2].split(".")[0])
        except (IndexError, ValueError):
            return self._send(404, b"", "text/plain")
        path = os.path.join(CACHE, str(z), str(x), "%d.png" % y)
        if not os.path.isfile(path):
            try:
                import requests
                r = requests.get(TILE_URL.format(z=z, x=x, y=y),
                                 headers={"User-Agent": USER_AGENT}, timeout=20)
                if r.status_code != 200:
                    return self._send(404, b"", "text/plain")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(r.content)
            except Exception:
                return self._send(404, b"", "text/plain")
        with open(path, "rb") as f:
            return self._send(200, f.read(), "image/png")

    def do_GET(self):
        path = urlparse(self.path).path
        demo = self.demo
        try:
            if path == "/api/state":
                return self._send(200, demo.state())
            if path == "/api/traffic":
                return self._send(200, demo.traffic())
            if path == "/api/flight":
                return self._send(200, demo.flight.status())
            if path.startswith("/tiles/"):
                return self._tile(path[7:].split("/"))
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            full = os.path.normpath(os.path.join(WEB, name))
            if not full.startswith(WEB + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not found"})
            with open(full, "rb") as f:
                kind = mimetypes.guess_type(full)[0] or "application/octet-stream"
                return self._send(200, f.read(), kind)
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (e.__class__.__name__, e)})

    def do_POST(self):
        path = urlparse(self.path).path
        demo = self.demo
        # Only this machine's own page may ask for anything to be done.
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
            return self._send(403, {"error": "this dashboard only takes requests from its own page"})
        try:
            body = self._body()
            if path == "/api/run":
                return self._send(200, demo.run())
            if path == "/api/challenge":
                return self._send(200, demo.challenge(body.get("type"), body.get("params")))
            if path == "/api/reset":
                return self._send(200, demo.reset(body.get("scenario")))
            if path == "/api/fly":
                return self._send(200, demo.fly(body.get("time_scale", 1.0),
                                                bool(body.get("dry_run"))))
            if path == "/api/fly/stop":
                demo.flight.stop()
                return self._send(200, demo.flight.status())
            return self._send(404, {"error": "not found"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (e.__class__.__name__, e)})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scenario", help="a scenario file (default: the windy-day kidney delivery)")
    ap.add_argument("--port", type=int, default=8765)
    adsb.add_api_url_arguments(ap)
    args = ap.parse_args(argv)
    try:
        Handler.demo = Demo(args.scenario, args.api_url, args.accept_terms)
    except ValueError as e:
        sys.exit(str(e))
    if Handler.demo.live:
        print(Handler.demo.live.source.notice(), flush=True)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("dispatcher dashboard: http://127.0.0.1:%d   (%s; Ctrl-C to stop)"
          % (args.port, Handler.demo.scenario.name), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        Handler.demo.stopping.set()
        if Handler.demo.live:
            Handler.demo.live.stop()
        Handler.demo.flight.stop()
        server.server_close()


if __name__ == "__main__":
    main()
