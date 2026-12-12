#!/usr/bin/env python3
"""Run coaching relationships and entitlements contract tests against disposable local Docker PostgreSQL."""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, text=True, **kwargs)


def main() -> int:
    suffix = uuid.uuid4().hex[:10]
    pg = f"workout-coaching-pg-{suffix}"
    started = False
    try:
        run(
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            pg,
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD=contract-test",
            "-e",
            "POSTGRES_DB=contract_test",
            "postgres:16-alpine",
            stdout=subprocess.DEVNULL,
        )
        started = True
        deadline = time.monotonic() + 30
        while True:
            result = subprocess.run(["docker", "exec", pg, "pg_isready", "-U", "postgres"], capture_output=True)
            if result.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError(f"Test container {pg} did not become ready")
            time.sleep(0.2)

        pg_port = run("docker", "port", pg, "5432", capture_output=True).stdout.strip().rsplit(":", 1)[1]
        pg_url = f"postgresql+asyncpg://postgres:contract-test@127.0.0.1:{pg_port}/contract_test"
        env = dict(
            os.environ,
            CONTRACT_TEST_POSTGRES_URL=pg_url,
            CRM_DATABASE_URL=pg_url,
            DATABASE_URL=pg_url.replace("postgresql+asyncpg://", "postgresql://"),
            MESSAGING_DATABASE_URL=pg_url.replace("postgresql+asyncpg://", "postgresql://"),
        )
        run(
            "uv",
            "run",
            "--no-sync",
            "pytest",
            "services/crm-service/tests/test_crm_service.py",
            "tests/integration/test_coaching_contracts.py",
            "-q",
            "--tb=short",
            env=env,
        )
        return 0
    finally:
        if started:
            subprocess.run(["docker", "rm", "-f", pg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    sys.exit(main())
