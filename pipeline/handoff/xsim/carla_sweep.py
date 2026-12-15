"""Empty the CARLA world the runner uses: python -m handoff.xsim.carla_sweep [--reload]

The CARLA runner calls this before and after every job (runner/carla_runner.py), so a run that crashed, timed
out or was killed never leaves cars or sensors behind for the next job. Prints one JSON line with what it removed.
Connects to CARLA_HOST:CARLA_PORT (the runner sets both). --reload also reloads the current map.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reload", action="store_true", help="reload the current map after removing leftovers")
    args = ap.parse_args(argv)
    import carla  # type: ignore

    from handoff.xsim.carla_world import sweep

    client = carla.Client(os.environ.get("CARLA_HOST", "127.0.0.1"), int(os.environ.get("CARLA_PORT", "2000")))
    client.set_timeout(30.0)
    world = client.get_world()
    out = sweep(world, client)
    if args.reload:
        world = client.reload_world()
        out["reloaded"] = world.get_map().name
    out["map"] = world.get_map().name
    print(json.dumps(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
