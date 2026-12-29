#!/usr/bin/env python3
"""Select safe local checks; never discover/import arbitrary service test suites."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = {
    "workflow": [
        sys.executable,
        "-m",
        "unittest",
        "scripts.tests.test_check_changed",
        "scripts.tests.test_hooks",
        "-v",
    ],
    "exercises-catalog-pipeline": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, "
        "DATABASE_URL='sqlite+aiosqlite:///:memory:', "
        "EXERCISES_DATABASE_URL='sqlite+aiosqlite:///:memory:'); "
        "sys.exit(subprocess.call(['uv', 'run', '--no-sync', 'pytest', "
        "'scripts/tests/test_exercises_catalog_pipeline.py', '-q', '--tb=short'], env=env))",
    ],
    "clickhouse-ddl": [
        "uv",
        "run",
        "--no-sync",
        "pytest",
        "scripts/tests/test_clickhouse_exercises_ddl.py",
        "-q",
        "--tb=short",
    ],
    "plan-contracts": [sys.executable, "scripts/test_plan_contracts.py"],
    "coaching-contracts": [sys.executable, "scripts/test_coaching_contracts.py"],
    "rpe": [sys.executable, "scripts/test_rpe_contracts.py"],
    "exercises": [sys.executable, "scripts/test_exercises_contracts.py"],
    "accounts": [
        "uv",
        "run",
        "--no-sync",
        "pytest",
        "services/accounts-service/tests",
        "services/plans-service/tests/test_coach_eligibility.py",
        "tests/integration/test_public_training_visibility.py",
        "-q",
        "--tb=short",
    ],
    "agent": ["uv", "run", "--no-sync", "pytest", "services/agent-service/tests", "-q", "--tb=short"],
    "compose-prod": [sys.executable, "scripts/test_compose_prod.py"],
    "compose-observability": [sys.executable, "scripts/test_compose_observability.py"],
    "nginx-edge": [sys.executable, "scripts/test_nginx_edge.py"],
    "user-max": [
        "uv",
        "run",
        "--no-sync",
        "pytest",
        "services/user-max-service/tests",
        "-k",
        "not test_bulk_create_returns_both_updated_and_created_records",
        "-q",
        "--tb=short",
    ],
    "social": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='social-service'); "
        "py = '.venv/bin/python' if os.path.exists('.venv/bin/python') else sys.executable; "
        "sys.exit(subprocess.call([py, '-m', 'pytest', "
        "'social-service/test_post_mutations.py', 'social-service/test_posts_api.py', "
        "'social-service/test_comments_reactions.py', 'social-service/test_feed.py', "
        "'social-service/test_subscriptions.py', '-q', '--tb=short'], env=env))",
    ],
    "tg-bot": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='tg_bot'); "
        "py = '.venv/bin/python' if os.path.exists('.venv/bin/python') else sys.executable; "
        "sys.exit(subprocess.call([py, '-m', 'pytest', "
        "'tg_bot/tests/test_api_integration.py', '-q', '--tb=short'], env=env))",
    ],
    "gateway-perimeter": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='gateway/proto_gen:gateway'); "
        "sys.exit(subprocess.call(['uv', 'run', '--package', 'api-gateway', '--no-sync', 'pytest', "
        "'gateway/tests/test_perimeter_security.py', 'gateway/tests/test_exercises_routing.py', "
        "'-q', '--tb=short'], env=env))",
    ],
    "gateway-subscriptions": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='gateway/proto_gen:gateway'); "
        "sys.exit(subprocess.call(['uv', 'run', '--package', 'api-gateway', '--no-sync', 'pytest', "
        "'gateway/tests/test_subscriptions_routing.py', '-q', '--tb=short'], env=env))",
    ],
    "social-webhooks": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='social-service'); "
        "py = '.venv/bin/python' if os.path.exists('.venv/bin/python') else sys.executable; "
        "sys.exit(subprocess.call([py, '-m', 'pytest', 'social-service/test_webhooks.py', '-q', '--tb=short'], env=env))",
    ],
    "webhook-dispatcher": [
        sys.executable,
        "-c",
        "import os, subprocess, sys; env = dict(os.environ, PYTHONPATH='webhook-dispatcher'); "
        "py = '.venv/bin/python' if os.path.exists('.venv/bin/python') else sys.executable; "
        "sys.exit(subprocess.call([py, '-m', 'pytest', "
        "'webhook-dispatcher/tests/test_webhook_dispatcher.py', '-q', '--tb=short'], env=env))",
    ],
}
RUNTIME_ROOTS = (
    "services/",
    "gateway/",
    "nginx/",
    "libs/",
    "proto/",
    "scripts/",
    "tests/",
    "analytics/",
    "social-service/",
    "messaging-service/",
    "webhook-dispatcher/",
    "tg_bot/",
)


def git(root, *args):
    # A hook exports repository-local variables; cwd must remain authoritative,
    # including when regression tests create their own disposable repositories.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.check_output(["git", *args], cwd=root, env=env)


def paths_from(data):
    return {p.decode("utf-8", errors="surrogateescape") for p in data.split(b"\0") if p}


def changed_paths(root, *, worktree=False, staged=False, from_ref=None, to_ref=None):
    if staged:
        return paths_from(git(root, "diff", "--cached", "--name-only", "--no-renames", "-z"))
    if worktree:
        return paths_from(git(root, "diff", "HEAD", "--name-only", "--no-renames", "-z")) | paths_from(
            git(root, "ls-files", "--others", "--exclude-standard", "-z")
        )
    if not to_ref:
        raise ValueError("Push revision is missing; use --worktree for an explicit manual run.")
    head = git(root, "rev-parse", "HEAD").strip()
    target = git(root, "rev-parse", "--verify", f"{to_ref}^{{commit}}").strip()
    if head != target:
        raise ValueError("Checkout HEAD differs from pushed revision; check out the pushed commit first.")
    if git(root, "status", "--porcelain", "--untracked-files=normal").strip():
        raise ValueError("Push checks require a clean checkout; commit changes or run --worktree manually.")
    if from_ref and set(from_ref) != {"0"}:
        return paths_from(git(root, "diff", "--name-only", "--no-renames", "-z", from_ref, to_ref, "--"))
    # First push with no comparable remote commit: conservatively inspect the tree.
    return paths_from(git(root, "ls-tree", "-r", "--name-only", "-z", to_ref))


def needs_specs(paths):
    return any(
        p == "AGENTS.md"
        or p.startswith(("openspec/", "docs/development/", "docs/architecture/", "docs/decisions/"))
        or p in {".pre-commit-config.yaml", "scripts/check_changed.py"}
        for p in paths
    )


def select_checks(paths):
    selected, unknown = set(), []
    for p in sorted(paths):
        if p == "scripts/tests/test_exercises_catalog_pipeline.py" or p.startswith("scripts/exercises_catalog/"):
            selected.add("exercises-catalog-pipeline")
        elif p in {
            "scripts/tests/test_clickhouse_exercises_ddl.py",
            "analytics/clickhouse/init/05_raw_exercises.sql",
            "analytics/clickhouse/init/10_analytics_views.sql",
            "analytics/clickhouse/init/11_refresh_views.sql",
            "analytics/clickhouse/migrations/2026_12_24_expand_exercise_list.sql",
            "analytics/debezium/connectors/exercises-connector.json",
        }:
            selected.add("clickhouse-ddl")
        elif p in {".pre-commit-config.yaml", "scripts/check_changed.py"} or p.startswith("scripts/tests/"):
            selected.add("workflow")
        elif p in {"scripts/test_plan_contracts.py", "tests/integration/test_plan_operation_pipeline.py"}:
            selected.add("plan-contracts")
        elif p in {
            "scripts/test_coaching_contracts.py",
            "tests/integration/test_coaching_contracts.py",
            "tests/e2e/test_crm.py",
            "gateway/gateway_app/routes/crm.py",
            "gateway/gateway_app/routes/messaging.py",
        }:
            selected.add("coaching-contracts")
        elif p == "scripts/test_rpe_contracts.py":
            selected.add("rpe")
        elif p == "scripts/test_exercises_contracts.py":
            selected.add("exercises")
        elif p in {"scripts/test_compose_prod.py", "docker-compose.prod.yml"}:
            selected.add("compose-prod")
        elif p in {"scripts/test_compose_observability.py", "docker-compose.yml"} or p.startswith(
            "analytics/langfuse/"
        ):
            selected.add("compose-observability")
            if p == "docker-compose.yml":
                selected.add("nginx-edge")
        elif (
            p == "scripts/test_nginx_edge.py"
            or p.startswith("nginx/")
            or any(f"/specs/{cap}/" in p for cap in ("edge-reverse-proxy", "edge-media-delivery"))
        ):
            selected.add("nginx-edge")
        elif any(
            f"/specs/{cap}/" in p
            for cap in (
                "plan-application",
                "plan-schedule-changes",
                "applied-plan-mass-edit",
                "applied-plan-set-macros",
            )
        ):
            selected.add("plan-contracts")
        elif any(
            f"/specs/{cap}/" in p
            for cap in ("coaching-relationships", "coaching-entitlements", "coach-reputation-and-reviews")
        ):
            selected.add("coaching-contracts")
        elif any(f"/specs/{cap}/" in p for cap in ("exercise-catalog", "exercise-media-serving")):
            selected.update(("exercises", "gateway-perimeter"))
        elif "/specs/change-verification/" in p or p == "openspec/config.yaml":
            selected.add("workflow")
        elif p.endswith((".md", ".rst")):
            continue
        elif p == "services/agent-service/agent_service/services/macros_manager.py":
            selected.update(("plan-contracts", "agent"))
        elif p.startswith("services/agent-service/"):
            selected.add("agent")
        elif p.startswith(("services/crm-service/", "messaging-service/")):
            selected.add("coaching-contracts")
        elif p in {"social-service/posts.py", "social-service/test_post_mutations.py"}:
            selected.add("social")
        elif p in {
            "social-service/webhooks.py",
            "social-service/models.py",
            "social-service/ssrf_validator.py",
            "social-service/test_webhooks.py",
            "social-service/alembic/versions/005_add_webhook_owner_id.py",
        }:
            selected.add("social-webhooks")
        elif p.startswith("webhook-dispatcher/"):
            selected.add("webhook-dispatcher")
        elif p in {
            "gateway/gateway_app/security.py",
            "gateway/tests/test_perimeter_security.py",
            "gateway/tests/test_exercises_routing.py",
            "gateway/gateway_app/routes/account.py",
            "gateway/gateway_app/routes/exercises.py",
            "gateway/gateway_app/routes/sessions.py",
            "gateway/gateway_app/routes/social.py",
            "gateway/gateway_app/routes/user_max.py",
        }:
            selected.add("gateway-perimeter")
        elif p in {
            "gateway/gateway_app/routes/subscriptions.py",
            "gateway/tests/test_subscriptions_routing.py",
        }:
            selected.add("gateway-subscriptions")
        elif p.startswith("tg_bot/"):
            selected.add("tg-bot")
        elif p.startswith(("services/plans-service/", "services/workouts-service/")):
            selected.add("plan-contracts")
        elif p.startswith("services/exercises-service/"):
            selected.add("exercises")
        elif p.startswith("services/rpe-service/") or p == "gateway/gateway_app/routes/rpe.py":
            selected.add("rpe")
        elif (
            p
            in {
                "gateway/gateway_app/routes/analytics.py",
                "tests/integration/test_public_training_visibility.py",
                "services/plans-service/tests/test_coach_eligibility.py",
            }
            or any(f"/specs/{cap}/" in p for cap in ("public-training-visibility", "coach-marketplace-discovery"))
            or p.startswith("services/accounts-service/")
        ):
            selected.add("accounts")
        elif p in {
            "services/user-max-service/Dockerfile",
            "services/user-max-service/user_max_service/services/analysis_service.py",
            "services/user-max-service/user_max_service/services/exercise_service.py",
            "services/user-max-service/tests/test_exercise_catalog_scaling.py",
        }:
            selected.add("user-max")
        elif p in {"gateway/gateway_app/routes/plans.py", "gateway/gateway_app/routes/workouts.py"}:
            selected.add("plan-contracts")
        elif p.startswith(("proto/", "libs/backend-common/")) or p in {
            "pyproject.toml",
            "uv.lock",
            "gateway/Dockerfile",
            "gateway/gateway_app/main.py",
        }:
            selected.update(("plan-contracts", "rpe"))
            if p == "gateway/gateway_app/main.py":
                selected.add("gateway-perimeter")
        elif p.startswith(RUNTIME_ROOTS) or p.startswith("docker-compose") or p.endswith("requirements.txt"):
            unknown.append(p)
    return sorted(selected), unknown


def run_checks(paths, *, specs_only=False, list_only=False, root=ROOT):
    selected, unknown = ([], []) if specs_only else select_checks(paths)
    validate = needs_specs(paths) or (not specs_only and bool(paths))
    print("OpenSpec:", "validate --all --strict --no-interactive" if validate else "not affected", flush=True)
    print("Selected checks:", ", ".join(selected) or "none (no mapped behavior changed)", flush=True)
    if unknown:
        raise ValueError(
            "No safe check configured for:\n  "
            + "\n  ".join(unknown)
            + "\nRead fixtures, add a safe check to scripts/check_changed.py and record evidence in the change."
        )
    if list_only:
        return
    if validate:
        subprocess.run(["openspec", "validate", "--all", "--strict", "--no-interactive"], cwd=root, check=True)
    for name in selected:
        print(f"Running {name}", flush=True)
        subprocess.run(COMMANDS[name], cwd=root, check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--worktree", action="store_true")
    source.add_argument("--staged", action="store_true")
    source.add_argument("--pre-push", action="store_true")
    source.add_argument("--files", nargs="+", metavar="PATH")
    parser.add_argument("--specs-only", action="store_true")
    parser.add_argument("--list", action="store_true", dest="list_only")
    args = parser.parse_args(argv)
    try:
        paths = (
            set(args.files)
            if args.files
            else changed_paths(
                ROOT,
                worktree=args.worktree,
                staged=args.staged,
                from_ref=os.environ.get("PRE_COMMIT_FROM_REF"),
                to_ref=os.environ.get("PRE_COMMIT_TO_REF"),
            )
        )
        run_checks(paths, specs_only=args.specs_only, list_only=args.list_only)
    except (ValueError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return exc.returncode or 1 if isinstance(exc, subprocess.CalledProcessError) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
