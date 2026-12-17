# Traffic from any source: the surveillance layer

`adsb.py` was written around one source, the OpenSky Network. The [`surveillance/`](surveillance)
package puts every kind of cooperative traffic behind one small interface and into one track
record, so the level, the planner and the recorder take generated aircraft, Remote ID drones and
recordings exactly as they take live ADS-B.

This is milestones M1 and M2 of Layer 1 in the M-Air simulation layer roadmap. It extends the
tools in MAirCorridor, the environment created by **Sean Rice, University of Michigan**; the
frame, datum and snapshot design it builds on are his.

```
SOURCES                        ONE PICTURE                    SINKS
OpenSky Network          \                                  / snapshot file -> the level, the planner
an ADS-B API (ADSBx v2)   |->  tracks, "maircorridor-      |
generated traffic (mock)  |    traffic/2", health           \ JSON lines record
a recording (replay)     /
```

| What | State |
| --- | --- |
| Generated traffic: ADS-B aircraft and Remote ID drones, seeded, on simulated time | Built |
| Scripted encounters placed relative to the drone | Built |
| OpenSky, on the same interface | Built (kept and maintained) |
| Replay of a recording, `/1` or `/2` | Built |
| An ADS-B API in the ADSBx v2 format (airplanes.live is the example), with terms notice, health and backoff | Built; not yet run against a live provider |
| Several sources in one picture (live and generated together) | Built |
| A readsb receiver of your own, by its link (`--api-url`), in the planner, the dispatcher and the level | Built |
| Receivers: GDL90, Pierce YR1 Remote ID | Not yet (M4, needs access to the data) |
| MAVLink, SBS, GDL90 and OpenDroneID output; simulator actors sensors can see | Not yet (M3) |

## Rules this layer keeps

- **Nothing is transmitted.** Generated traffic goes to files on this computer. It is never put on
  1090 MHz, 978 MHz, Bluetooth or Wi-Fi, and never sent to anything that would pass it on as real.
- **Generated traffic says so.** Every generated track has `"synthetic": true` and
  `"source": "mock"`, and so does every update that holds one. Identifiers cannot be mistaken for
  real ones: `~f0002a` where an ICAO address would be, call signs and UAS IDs that begin `SIM`. The
  planner draws generated aircraft in a different colour and labels them `(sim)`.
- **A failure is not an empty sky.** A source that could not answer says why; the last good picture
  is kept and aged, and the `health` block says how far to trust it.
- **Altitude goes through the geoid, once.** ADS-B geometric altitude and Remote ID geodetic
  altitude are heights above the WGS84 ellipsoid and are converted by `geoid.py` at each aircraft's
  position. Barometric altitude is never geoid corrected.
- **No credentials** in code, configuration, test data or logs, and no data captured from a
  third-party feed in the repository, a release or the dataset. The tests use generated data only.

## Live traffic from an ADS-B API

Several services answer "what is within so many nautical miles of this point" in the same format,
the ADS-B Exchange v2 JSON (readsb's `aircraft.json` field names). `--source api` asks one of
them. **No provider is built in**: there is no default address anywhere in the tools. You choose
a provider, read its terms, and say so in a configuration file of your own.

1. Copy [`surveillance/adsb_api.sample.jsonc`](surveillance/adsb_api.sample.jsonc) to
   `adsb_api.json` beside `adsb.py` (git ignores that name), or anywhere else and name it with
   `--api-config FILE` or the `MAIRCORRIDOR_ADSB_API` environment variable.
2. Put in the provider's name and address.
3. Read the provider's terms. Then set `"accept_terms": true`. Until it is, nothing is asked and
   the tools stop with a notice saying whose service it is and what you are agreeing to.

```jsonc
{"adsb": {"api": {
    "provider_name": "airplanes.live",
    "url_template": "https://api.airplanes.live/v2/point/{lat}/{lon}/{radius_nm}",
    "accept_terms": true,
    "poll_interval_s": 2
}}}
```

```
py -3.10 adsb.py --once  --source api                       one look
py -3.10 adsb.py --watch --source api --snapshot /var/tmp/maircorridor_traffic.json
py -3.10 adsb.py --watch --source api,mock --scenario surveillance/scenarios/mcity_drones_rid.json \
                 --snapshot /var/tmp/maircorridor_traffic.json     live and generated together
```

In the planner: **Source**, *ADS-B API* or *ADS-B API + generated*. The readout begins
`Traffic: <provider>` for as long as that provider's aircraft are on the map.

| Setting (under `adsb.api`) | Meaning | Default |
| --- | --- | --- |
| `provider_name` | Shown with the traffic, and written into each track's `source` | none: required |
| `url_template` | `{lat}`, `{lon}` and `{radius_nm}` are filled in. `https`, or plain `http` to this computer | none: required |
| `accept_terms` | Must be `true` before anything is asked | false |
| `poll_interval_s` | Seconds between requests | 2 |
| `rate_limit_s` | The provider's published least time between requests. A shorter interval is raised to it, with a note | 1 |
| `radius_nm`, `lat`, `lon` | What is asked about | enough to cover the landscape's box, from its middle |
| `max_radius_nm` | The provider's largest radius | 250 |
| `timeout_s` | How long to wait for an answer | 10 |
| `headers` | For a provider that wants a key: `{"name": "env:VARIABLE"}` or `"file:/path"`. The key itself is refused | none |

**airplanes.live, as the example.** Its [terms of use](https://airplanes.live/terms-of-use/) and
[API guide](https://airplanes.live/api-guide/), as published on 2026-12-01 (check them yourself;
they can change, and going on using the service is taken as accepting the change):

- Non-commercial use only. M-Air has industry members: settle this before using it in their work.
- One request a second, a radius up to 250 NM, no key. The default here is one every two seconds.
- No promise of availability. Access can be limited, blocked or ended without notice.
- Users must be 18 or older.
- What it sends is not yours to redistribute. The guide asks API users to contribute by feeding
  the network, and says that may become a requirement.

**When the provider says no.** After "too many requests" (429), a server error, a timeout or an
answer in the wrong format, the source waits and then waits twice as long after each failure in a
row, up to five minutes, or as long as the provider's `Retry-After` asks. "Forbidden" (401, 403)
waits five minutes at once, because that is a quota or a block. Nothing is asked during a wait,
there is one address and one key and no way round a limit is tried, and the `health` block says
which it was: `degraded` with "rate limited by ..." and then `stale`, with the last good aircraft
kept, aged and finally forgotten. A free service may also have a daily allowance its guide does
not state; if it has, it shows up here as 429 or 403 and is handled the same way.

**Recording.** Nothing from an API is recorded unless you ask (`--record`). The file is marked
with the provider's name and must stay on your computer: data received from a third-party API is
never put in the repository, a release or the dataset. Every aircraft in the tests is invented.

**More than one source.** `--source api,mock` (or `opensky,mock`) puts them in one picture. Each
source keeps its own pace and its own health (`source_health` in each update). When one fails the
others carry on, the picture is `degraded`, and the reason names the source. The same address
from two sources is one aircraft, the newer position. Beside live traffic the generator runs on
the computer's clock, so that run is not repeatable to the byte.

## A receiver of your own, by its link

A readsb receiver answers in the same format, so it needs no configuration file: give its link.

```
py -3.10 adsb.py --once --api-url "http://HOST:PORT/..."                  one look
py -3.10 adsb.py --watch --snapshot --api-url "http://HOST:PORT/..."      into the level
py -3.10 flightplan_ui.py --api-url "http://HOST:PORT/..."                the planner, and the level
py -3.10 dispatch_server.py --api-url "http://HOST:PORT/..."              the dispatcher's page
```

`--snapshot` with no file named is the file the level reads. In the planner the link can also be
typed into **Link** under *Traffic overhead*; blank means the configuration file. Keep the quotes:
links hold `&` and `?`. The link is used as given, and `{lat}`, `{lon}` and `{radius_nm}` are filled
in if it has them, so `"http://HOST:PORT/?circle={lat},{lon},{radius_nm}"` asks readsb's own API
for the whole landscape.

A link is taken to be your own receiver: asked every second, no terms to accept, plain `http` or
`https`, and tried again within 15 seconds after a failure. A link to a public service the tools
know by name (airplanes.live, adsb.lol and others, `PUBLIC_SERVICES` in
`surveillance/sources/adsbx_api.py`) stops until `--accept-terms` says you have read its terms. The
list is a reminder and not complete: if the link is somebody else's service, its terms still apply.

**A receiver with a certificate of its own (self-signed).** Python refuses it until it is told to
trust it. Save the certificate in a file and name it in `SSL_CERT_FILE`. The certificate has to list
the address used in the link.

If the receiver keeps answering but the time in its answer has not moved for 15 seconds, that is
reported as a failure: otherwise a receiver that had stopped would look fresh for ever.

**One writer at a time.** The level reads one file. Run either `adsb.py --snapshot` or the planner
with its snapshot switched on, not both. A flight with `--traffic`, which the dispatcher's is, writes
generated traffic there every second, so the level shows that and not the live aircraft.

## Generated traffic

```
py -3.10 adsb.py --once  --source mock --scenario surveillance/scenarios/corridor_background.json
py -3.10 adsb.py --watch --source mock --scenario surveillance/scenarios/corridor_background.json \
                 --snapshot /var/tmp/maircorridor_traffic.json      show it in the level (Linux)
py -3.10 adsb.py --watch --source mock --scenario ... --seed 7 --speed 0 --duration 600 \
                 --record traffic.jsonl                             ten minutes, as fast as it goes
py -3.10 adsb.py --replay traffic.jsonl --speed 4                   play that back
py -3.10 fly_mission.py missions/mcity_circle.json --traffic head_on_encounter
```

The level's *M-Air Live Traffic* actor reads `maircorridor_traffic.json` from Unreal's temporary
folder: `%TEMP%` on Windows, and on Linux `$TMPDIR` or else `/var/tmp` (not `/tmp`). The planner
and `fly_mission.py --traffic` write there by default.

In the planner: **Traffic overhead**, set **Source** to *Generated traffic*, and tick the box.
**File...** chooses another scenario.

**The same seed gives the same traffic.** On the command line the generator runs on its own clock,
moved on by exactly one interval a step, so two runs with the same scenario and seed write the same
record byte for byte. `--speed` only changes how long the program waits between steps.

**During a flight it keeps the simulator's time.** `fly_mission.py --traffic` reads the simulated
time off every position report, so traffic slows, stops and speeds up with the scene. It writes the
snapshot for the level, and `traffic.jsonl` and `remote_id.jsonl` into the flight folder.

### Scenarios

A scenario is a JSON file (comments allowed). Heights are metres above the landscape's datum.

```jsonc
{
  "format": "maircorridor-scenario/1",
  "name": "corridor background",
  "seed": 7,
  "warmup_s": 1800,              // run this long before t = 0, so the sky starts populated
  "sites": {                     // the places traffic is about; approximate, for traffic only
    "KARB": {"lon": -83.7456, "lat": 42.2230, "elevation_m": 256.0, "runway_true_deg": 57.0}
  },
  "remote_id": {"horizontal_accuracy_m_95": 10.0, "vertical_accuracy_m_95": 15.0},
  "background": [                // steady traffic: so many an hour, in and out at the box's edge
    {"type": "ga_transit", "per_hour": 14},
    {"type": "ga_pattern", "per_hour": 4, "site": "KARB"}
  ],
  "aircraft": [                  // one aircraft on a written route: [lon, lat, height_m]
    {"type": "ga_transit", "start_s": 60, "speed_ms": 55,
     "route": [[-83.80, 42.25, 900], [-83.60, 42.33, 900]]}
  ],
  "encounters": [                // an intruder placed relative to the drone being flown
    {"id": "head-on-1", "start_s": 30, "type": "ga_transit", "relative_bearing_deg": 0,
     "range_m": 1000, "above_m": 30.48, "speed_ms": 50, "aim": "intercept", "duration_s": 120}
  ]
}
```

| Type | What it flies | Seen as |
| --- | --- | --- |
| `ga_transit` | A light aircraft crossing the box, 90 to 140 kt | ADS-B |
| `ga_pattern` | Left-hand circuits at a site with a runway heading, then a full stop | ADS-B |
| `helicopter_medevac` | In from the edge to a helipad | ADS-B |
| `airliner_arrival`, `airliner_departure` | Into or out of an airport, descending or climbing | ADS-B |
| `drone_part107` | A small drone wandering within 400 m of its operator, under 400 ft | Remote ID |

Any number in a type (`speed_ms`, `cruise_m`, `max_climb_ms`, ...) can be replaced on one line of a
scenario; a range takes one number or `[low, high]`. The numbers are typical, not measured, and
there are no aerodynamics, wind or pilot: a route, and limits on how fast speed, height and heading
may change.

An encounter's `relative_bearing_deg` is measured clockwise from the drone's own track (0 is dead
ahead). `aim` is `"intercept"` (the course that meets the drone if neither turns), `"reciprocal"`,
or a true track in degrees. With nothing reporting where the drone is, an encounter waits, and the
update lists it under `encounters_waiting_for_ownship`.

Shipped scenarios: `corridor_background`, `karb_pattern`, `mcity_drones_rid`, `head_on_encounter`.

## The track format, `maircorridor-traffic/2`

`/2` only adds to `/1`. The level's reader (`AMAirTrafficActor`) is unchanged and reads `/2` files
as it read `/1`; a `/1` recording still replays.

Added to each update:

| Key | Meaning |
| --- | --- |
| `sources` | Every kind of source with a track in this update |
| `synthetic` | True when any track in it was generated |
| `clock` | `"wall"`: `fetched` is seconds since 1970. `"sim"`: seconds since the traffic started |
| `sim_time` | Simulated seconds, for a source that runs on them |
| `clock_time` | Only in the level's file: the simulated `fetched`, which is replaced there by wall time |
| `replayed`, `recorded_at`, `recorded_source` | On a replay |
| `provider`, `aircraft_not_read` | From an API: whose data it is, and how many aircraft in the answer could not be read |
| `source_health` | With several sources: the health of each, by name |
| `scenario`, `seed` | On generated traffic |

Added to each aircraft:

| Key | Meaning |
| --- | --- |
| `source` | `opensky`, `mock`, `replay`, or an API provider's name |
| `surveillance` | `adsb`, `adsr`, `tisb`, `mlat`, `mode-s`, `flarm`, `asterix`, `rid-standard`, `rid-module` |
| `key` | Unique across sources: `adsb:<address>` or `rid:<uas id>` |
| `ids` | `icao24`, `callsign`, `registration`, `type_code`, `uas_id`, `uas_id_type`, `session_id` |
| `quality` | What is known about the position: `position_source`, `type`, `nac_p`, `nic`, `rc`, `sil`, Remote ID accuracies |
| `position_source` | OpenSky's own number for how the position was got |
| `synthetic` | True when the aircraft does not exist |
| `sim_time` | Simulated seconds the position was true at |
| `encounter_id` | The scripted encounter it belongs to |
| `operator_position` | Remote ID: `lat`, `lon`, `geodetic_altitude_m`, and the landscape frame |

`icao24` is still present and unique on every aircraft, because the level keys on it. For a track
with no ICAO address it holds `rid:<uas id>` or a `~` address.

`age_s` is now the age of the **position**. OpenSky's `time_position` used to be dropped and
aircraft were aged from the last message of any kind and dead reckoned from the moment of the
request, which drew them up to 15 s (900 m at 60 m/s) behind.

## The Remote ID receiver contract, `maircorridor-rid/1`

[`surveillance/rid_contract.py`](surveillance/rid_contract.py) is the record a Remote ID receiver
adapter has to produce: one `RemoteIdMessage` per message heard, with the ASTM F3411 fields (UAS ID
and its type, position, geodetic and pressure altitude, speed, track, vertical rate, operator
location, timestamp, status, receiver ID, RSSI). The generator writes it now (`remote_id.jsonl`),
one message a second per drone with a position error inside the Part 89 bound. An adapter for the
Pierce Aerospace YR1, or an OpenDroneID receiver, will be a translation into this record and nothing
after it changes. The file lists every field.

## Adding a source

A source is a class with `open()`, `poll(now)` and `close()`
([`surveillance/source.py`](surveillance/source.py)). `poll` returns `Report(tracks)`, or
`Report(None, error="why")` when it could not answer. Give it to `adsb.Feed(terrain, source=...)` or
`adsb.Picture(...)`; keeping the last good picture, ageing, health, the snapshot and the record are
already done. A source that reads the ADSBx v2 format (a readsb receiver's `aircraft.json` is the
same) should use the shared parser, [`surveillance/sources/adsbx_v2.py`](surveillance/sources/adsbx_v2.py).

## Tests

```
py -3.10 tests/test_surveillance_model.py       /2 still reads as /1
py -3.10 tests/test_surveillance_mock.py        repeatable; limits; edges; density
py -3.10 tests/test_surveillance_rid.py         the contract; 1 Hz; error inside Part 89; altitude
py -3.10 tests/test_surveillance_encounter.py   intruders placed and closing as scripted
py -3.10 tests/test_surveillance_replay.py      one replay, paced and marked
py -3.10 tests/test_surveillance_adsbx.py       the ADSBx v2 parser: units, position age, altitude
py -3.10 tests/test_surveillance_api.py         the terms, no secrets, the pace, backoff, health
py -3.10 tests/test_surveillance_combined.py    live and generated together; one source failing
py -3.10 tests/test_position_age.py             aged and flown from the position's own time
py -3.10 tests/test_fly_mission_traffic.py      a flight with traffic, on the simulator's clock
```

None needs Unreal, and none sends a request off this computer: the API tests use a stand-in
provider and a server on 127.0.0.1. `test_fly_mission_traffic.py` and the command line part of
`test_surveillance_api.py` use the landscape plan and are skipped without it.

## Not done yet, and known limits

- The level still moves traffic on the computer's clock and its aircraft have no collision, so
  lidar and radar do not see them and a paused scene does not pause them. Both need a change to the
  Unreal reader, which this milestone leaves alone.
- The planner's conflict check still compares where an aircraft is now with the whole route, with
  no time in it.
- Barometric altitude is not corrected for the day's pressure.
- The API source and `--api-url` have been tested against stand-ins only, not yet against a live
  receiver or service.
- The level labels an aircraft with its call sign and height, not with the provider's name; the
  planner and the update say whose traffic it is.
- Two sources reporting the same aircraft under different identifiers are not recognised as one.
- `fly_mission.py --traffic` flies with generated traffic only.
- In the planner, generated traffic keeps pace with the room, not the simulator, and its scripted
  encounters are placed against the mission's planned position.
- The frozen Windows builds include this package but have not been built or run with it.
