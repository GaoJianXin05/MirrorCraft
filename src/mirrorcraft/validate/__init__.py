"""On-server validation of rule packs (the paper's integrity and reachability controls).

- :mod:`.outcome`  predicted outcome of one body action in a world, and how results are judged
- :mod:`.probes`   single actions exercising each changed rule, plus unchanged controls
- :mod:`.route`    scripted task routes, on a server or in simulation
- :mod:`.session`  one validation server with the body: resets, placements, load and isolation checks
- :mod:`.suite`    runs Vanilla and every Mirror, pairs the results, writes validation reports
"""
