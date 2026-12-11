#!/usr/bin/env python3
"""Validate docker-compose.prod.yml syntax with placeholder required variables."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_VARS = (
    "INTERNAL_GATEWAY_SECRET",
    "PLANS_DATABASE_URL",
    "EXERCISES_DATABASE_URL",
    "USER_MAX_DATABASE_URL",
    "WORKOUTS_DATABASE_URL",
    "ACCOUNTS_DATABASE_URL",
    "REDIS_PASSWORD",
    "FIREBASE_CREDENTIALS_BASE64",
    "FIREBASE_PROJECT_ID",
)


def main() -> int:
    env = dict(os.environ)
    for var in REQUIRED_VARS:
        env.setdefault(var, "placeholder")
    subprocess.run(
        ["docker", "compose", "-f", "docker-compose.prod.yml", "config", "--quiet"],
        cwd=ROOT,
        env=env,
        check=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
