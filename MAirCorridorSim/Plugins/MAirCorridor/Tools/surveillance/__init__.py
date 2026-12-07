"""surveillance - every kind of cooperative traffic, behind one interface and in one track model.

    Used by adsb.py, the planner and fly_mission.py; not run on its own. SURVEILLANCE.md is the
    guide for people.

WHAT THIS IS FOR. adsb.py was written around one source, the OpenSky Network. A flight over the
M-Air corridor also wants traffic that never came from OpenSky: aircraft generated on purpose so
that a test can be repeated, a recording played back, Remote ID from drones, and later a
receiver on the roof. This package is the seam they all meet at:

    SOURCES   something that is asked "what is up there?" and answers with tracks, or says why it
              cannot (source.py; sources/opensky.py, sources/replay.py, sources/mock.py)
    TRACKS    one record for any aircraft from any source (model.py), written out as the
              "maircorridor-traffic/2" format; Remote ID arrives as its own record first
              (rid_contract.py) and becomes a track like the rest
    SINKS     where the picture goes: the snapshot file the level reads (sinks/snapshot.py) and
              a JSON lines record (sinks/recorder.py)

WHY IT EXTENDS adsb.py INSTEAD OF REPLACING IT. The decisions in adsb.py are the right ones and
are kept: the frame, the datum and the projection are worked out here in Python and nowhere else;
a failed request is never an empty sky; the snapshot is replaced in one step. A Track IS an
adsb.Aircraft with more fields, so everything that took an Aircraft still does.

WHAT IT NEVER DOES. It never transmits. Generated traffic goes to files and to this computer
only, never to a radio on 1090 MHz, 978 MHz, Bluetooth or Wi-Fi, and never to anything that
would pass it on as real. Everything generated says so: "synthetic": true on every track and on
every update that holds one.

The environment this runs in, MAirCorridor, is by Sean Rice, University of Michigan.
"""

FORMAT = "maircorridor-traffic/2"
