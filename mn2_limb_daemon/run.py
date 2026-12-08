"""Entry point for the MN2 limb daemon head controller."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="MN2 Limb Daemon — localhost head controller (place / mesh / reputation limbs)."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.json (default: mn2_limb_daemon/config.json)",
    )
    parser.add_argument(
        "--write-example-config",
        action="store_true",
        help="Write config.example.json values into config.json and exit",
    )
    args = parser.parse_args(argv)

    # Ensure repo root is on sys.path when launched as a script file.
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    from mn2_limb_daemon.head.config import DEFAULT_CONFIG, load_config, save_config
    from mn2_limb_daemon.head.controller import run_controller

    if args.write_example_config:
        path = args.config or (Path(__file__).resolve().parent / "config.json")
        save_config(DEFAULT_CONFIG, path)
        print(f"Wrote {path}")
        return 0

    config_path = args.config
    if config_path is None:
        candidate = Path(__file__).resolve().parent / "config.json"
        if not candidate.is_file():
            save_config(DEFAULT_CONFIG, candidate)
            print(f"Created default config at {candidate}")
        config_path = candidate

    _ = load_config(config_path)
    run_controller(config_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
