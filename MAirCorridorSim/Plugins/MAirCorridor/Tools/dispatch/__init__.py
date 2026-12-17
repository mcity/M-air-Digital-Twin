"""dispatch - the dispatcher demo: which vehicle should carry an urgent delivery today?

    scenario.py     one delivery request and the day's conditions, read from a file
    wind.py         the wind along a route (a stand-in for the JOULES forecast)
    energy.py       how long a drone takes and how much battery it lands with
    roads.py        the road route, congestion on it, and how long an ambulance takes
    nodes.py        the corridor's observation nodes and what they can and cannot see
    advisor.py      the planning advisor: what a dispatcher should be warned about
    challenges.py   adverse conditions added on purpose
    compare.py      both trips, the reserve policy, and the verdict

EVERYTHING HERE THAT STANDS FOR A REAL SYSTEM IS A STAND-IN AND SAYS SO. The wind forecast, the
road congestion, the observation nodes and the vehicle figures are invented for a demonstration,
carry "synthetic": true, and sit behind small interfaces so that a real source can take the
place of each. Nothing in this package contacts any outside service.
"""

FORMAT = "maircorridor-dispatch/1"
