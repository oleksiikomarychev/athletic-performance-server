#!/usr/bin/env python3
"""Validate docker-compose.yml syntax including the observability profile."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    subprocess.run(
        ["docker", "compose", "--profile", "observability", "config", "--quiet"],
        cwd=ROOT,
        check=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
