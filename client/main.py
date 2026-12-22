"""GUI client entry point: ``python client/main.py --host 127.0.0.1 --port 5050 --name Ali``."""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from client.gui import launch  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Catan GUI client")
    parser.add_argument("--host", default="127.0.0.1", help="server address")
    parser.add_argument("--port", type=int, default=5050, help="server port")
    parser.add_argument("--name", default="Player", help="display name")
    args = parser.parse_args(argv)
    launch(host=args.host, port=args.port, name=args.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
