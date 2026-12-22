"""Command line entry point for the game server."""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server.app import CatanServer  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Catan authoritative server")
    parser.add_argument("--host", default="0.0.0.0", help="bind address (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=5050, help="TCP port (default 5050)")
    parser.add_argument("--players", type=int, default=4, choices=(3, 4),
                        help="number of human players (3 or 4)")
    parser.add_argument("--data-dir", default=os.path.join(ROOT, "data"),
                        help="folder for profiles.json / matches.json")
    parser.add_argument("--seed", type=int, default=None, help="deterministic board seed")
    parser.add_argument("--pause-timeout", type=float, default=180.0,
                        help="seconds to wait for a disconnected player before aborting (default 180)")
    parser.add_argument("--quiet", action="store_true", help="disable server logging")
    args = parser.parse_args(argv)

    server = CatanServer(
        host=args.host,
        port=args.port,
        num_players=args.players,
        data_dir=args.data_dir,
        seed=args.seed,
        verbose=not args.quiet,
        pause_timeout=args.pause_timeout,
    )
    try:
        server.start()
    except KeyboardInterrupt:
        print("\n[server] shutting down")
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
