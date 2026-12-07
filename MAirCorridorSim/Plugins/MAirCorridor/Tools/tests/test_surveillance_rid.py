"""test_surveillance_rid.py - the Remote ID receiver contract, and the drones that fill it.

    py -3.10 tests/test_surveillance_rid.py          (from Tools; pytest runs it too)

  the contract   a message survives being written to a file and read back; one that is missing
                 what a broadcast must carry is refused, and says what is wrong
  one a second   every generated drone broadcasts once a simulated second, no more and no less
  the error      what a drone says differs from where it is by the amount asked for, and stays
                 inside what Part 89 allows (100 ft across the ground, 150 ft in height, 95 %)
  the altitude   geodetic altitude is converted to the landscape's datum; pressure altitude is
                 not touched. With the geoid model installed that is checked against the model
                 itself; without it, against a constant.

Needs no landscape and no simulator.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, SCENARIOS, Checks                      # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance import rid_contract as rid                                 # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.mock import geo                                            # noqa: E402
from surveillance.mock.generator import Generator                            # noqa: E402
from surveillance.sources.mock import MockSource, load_scenario              # noqa: E402

DRONES = os.path.join(SCENARIOS, "mcity_drones_rid.json")


def percentile(values, p):
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))]


def errors(scenario, seconds=5400):
    gen = Generator(scenario, box=BOX)
    across, up, times = [], [], {}
    for t in range(1, seconds + 1):
        gen.advance(float(t))
        for said in gen.take_messages():
            true = said["true"]
            across.append(geo.distance(true["lon"], true["lat"], said["lon"], said["lat"]))
            up.append(abs(said["alt"] - true["alt"]))
            times.setdefault(said["uas_id"], []).append(said["t"])
    return across, up, times


def run():
    check = Checks()
    datum = adsb.Datum(offset=34.0)

    # ---- the contract
    good = dict(uas_id="SIM0123456789AB", uas_id_type="serial_number", timestamp=12.0,
                lat=42.3005, lon=-83.6985, geodetic_altitude_m=300.0, pressure_altitude_m=331.0,
                speed_ms=8.0, track_deg=90.0, vertical_speed_ms=0.0, operational_status="airborne",
                operator_lat=42.3001, operator_lon=-83.6990, operator_altitude_m=236.0,
                receiver_id="r1", rssi_dbm=-70.0, received_at=12.1, synthetic=True)
    message = rid.RemoteIdMessage(**good)
    back = rid.RemoteIdMessage.from_json(json.dumps(message.to_json()))
    check("a message survives a file", back.to_json() == message.to_json()
          and message.to_json()["format"] == "maircorridor-rid/1")
    refused = []
    for label, change in (("no id", {"uas_id": None}), ("bad id type", {"uas_id_type": "vin"}),
                          ("no position", {"lat": None}), ("no time", {"timestamp": None}),
                          ("track 400", {"track_deg": 400.0}), ("half an operator",
                                                               {"operator_lon": None}),
                          ("id too long", {"uas_id": "X" * 21})):
        try:
            rid.RemoteIdMessage(**dict(good, **change)).validate()
        except ValueError:
            refused.append(label)
    check("a message that cannot be used is refused", len(refused) == 7, refused)
    try:
        rid.RemoteIdMessage(colour="red")
        unknown = False
    except ValueError:
        unknown = True
    check("a field that is not in the contract is refused", unknown)

    track = message.to_track("mock")
    row = track.as_dict(None, datum, now=13.0)
    check("geodetic altitude goes through the datum", abs(row["altitude_m"] - 334.0) < 1e-6
          and row["altitude_from"].startswith("geometric"), row["altitude_from"])
    baro_only = rid.RemoteIdMessage(**dict(good, geodetic_altitude_m=None)).to_track("mock")
    row = baro_only.as_dict(None, datum, now=13.0)
    check("pressure altitude is left alone", abs(row["altitude_m"] - 331.0) < 1e-6
          and row["altitude_from"].startswith("barometric"), row["altitude_from"])
    check("a Remote ID track is keyed on its UAS ID", track.key == "rid:SIM0123456789AB"
          and track.icao24 == "rid:SIM0123456789AB" and track.kind == "uav"
          and abs(track.age_s(13.0) - 1.0) < 1e-6, track.key)

    # ---- the generated drones
    scenario = load_scenario(DRONES)
    across, up, times = errors(scenario)
    gaps = sorted({round(b - a, 6) for stamps in times.values()
                   for a, b in zip(stamps, stamps[1:])})
    check("one message a second from every drone", gaps == [1.0],
          "%d drones, %d messages, gaps %s" % (len(times), len(across), gaps))
    p_across, p_up = percentile(across, 0.95), percentile(up, 0.95)
    check("position error is what was asked for (10 m, 95 %)", 7.5 <= p_across <= 12.5,
          "95 %% within %.1f m" % p_across)
    check("altitude error is what was asked for (15 m, 95 %)", 11.0 <= p_up <= 19.0,
          "95 %% within %.1f m" % p_up)
    check("both inside the Part 89 bounds", p_across <= rid.PART_89_HORIZONTAL_M
          and p_up <= rid.PART_89_VERTICAL_M,
          "%.1f of %.2f m, %.1f of %.2f m" % (p_across, rid.PART_89_HORIZONTAL_M, p_up,
                                              rid.PART_89_VERTICAL_M))
    worst = dict(scenario, remote_id={"horizontal_accuracy_m_95": rid.PART_89_HORIZONTAL_M,
                                      "vertical_accuracy_m_95": rid.PART_89_VERTICAL_M})
    across, up, _ = errors(worst)
    p_across, p_up = percentile(across, 0.95), percentile(up, 0.95)
    check("set to the bound, the error sits at the bound", 0.85 * rid.PART_89_HORIZONTAL_M
          <= p_across <= 1.1 * rid.PART_89_HORIZONTAL_M
          and 0.85 * rid.PART_89_VERTICAL_M <= p_up <= 1.1 * rid.PART_89_VERTICAL_M,
          "%.1f m across, %.1f m up" % (p_across, p_up))

    # ---- through the source: messages on file are the contract, and tracks land where flown
    source = MockSource(scenario, box=BOX, datum=datum, clock=ManualClock())
    report = source.poll(0.0)
    for _ in range(120):
        source.clock.advance(1.0)
        report = source.poll(source.clock.now())
    states = {s["uas_id"]: s for s in source.generator.states()}
    off = []
    for one in report.tracks:
        said = states[one.ids["uas_id"]]
        off.append(abs(one.altitude(datum) - said["alt"]))
        source._message(said).validate()
    check("a drone's track comes back at the height it said", bool(off) and max(off) < 0.02,
          "%d drones, worst %.3f m" % (len(off), max(off or [0])))

    try:
        import geoid as geoid_module
        model = geoid_module.Geoid.default()
    except Exception as e:
        print("%-56s skipped: %s" % ("the same, with the geoid model", str(e)[:60]))
        return check.done()
    real = adsb.Datum(geoid=model)
    n = model.separation(-83.6985, 42.3005)
    row = message.to_track("mock").as_dict(None, real, now=13.0)
    check("the geoid model converts geodetic altitude", abs(row["altitude_m"] - (300.0 - n)) < 0.01,
          "N = %.2f m" % n)
    row = baro_only.as_dict(None, real, now=13.0)
    check("and still leaves pressure altitude alone", abs(row["altitude_m"] - 331.0) < 1e-6)
    return check.done()


def test_surveillance_rid():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
