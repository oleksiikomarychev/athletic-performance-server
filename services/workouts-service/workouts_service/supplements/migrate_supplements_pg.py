"""Idempotent PostgreSQL migration for workouts-service supplements storage.

Upgrades `session_data.user_id` to `VARCHAR(128)` (preserving existing rows),
ensures index `ix_session_data_user_id`, and ensures `nutrition_targets` exists.
Strictly rejects SQLite and non-PostgreSQL URLs.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from sqlalchemy import create_engine, text

from .models import _UNSET, SupplementsBase, _resolve_supplements_postgres_url


def migrate_supplements_pg(url: str | None | object = _UNSET) -> dict[str, Any]:
    """Run idempotent PostgreSQL migration for supplements tables.

    Raises:
        ValueError: if URL is missing, SQLite, or not a PostgreSQL URL.
    """
    resolved_url, error_reason = _resolve_supplements_postgres_url(url)
    if resolved_url is None:
        raise ValueError(error_reason or "PostgreSQL database URL is required")

    engine = create_engine(resolved_url, echo=False, pool_pre_ping=True)
    altered_user_id = False
    try:
        with engine.begin() as conn:
            col_row = conn.execute(
                text(
                    """
                    SELECT data_type, character_maximum_length
                    FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'session_data'
                      AND column_name = 'user_id'
                    """
                )
            ).fetchone()

            if col_row is not None:
                data_type, max_len = col_row[0], col_row[1]
                if data_type != "character varying":
                    conn.execute(
                        text("ALTER TABLE session_data " "ALTER COLUMN user_id TYPE VARCHAR(128) USING user_id::text;")
                    )
                    altered_user_id = True
                elif max_len is not None and max_len < 128:
                    conn.execute(text("ALTER TABLE session_data ALTER COLUMN user_id TYPE VARCHAR(128);"))
                    altered_user_id = True

                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_session_data_user_id ON session_data (user_id);"))

        SupplementsBase.metadata.create_all(engine)

        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_session_data_user_id ON session_data (user_id);"))

            after_col = conn.execute(
                text(
                    """
                    SELECT data_type, character_maximum_length
                    FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'session_data'
                      AND column_name = 'user_id'
                    """
                )
            ).fetchone()
            index_exists = bool(
                conn.execute(
                    text(
                        """
                        SELECT 1
                        FROM pg_indexes
                        WHERE schemaname = current_schema()
                          AND tablename = 'session_data'
                          AND indexname = 'ix_session_data_user_id'
                        """
                    )
                ).fetchone()
            )
            targets_exists = bool(
                conn.execute(
                    text(
                        """
                        SELECT 1
                        FROM information_schema.tables
                        WHERE table_schema = current_schema()
                          AND table_name = 'nutrition_targets'
                        """
                    )
                ).fetchone()
            )

        return {
            "altered_user_id": altered_user_id,
            "session_data_user_id_type": after_col[0] if after_col else None,
            "session_data_user_id_max_length": after_col[1] if after_col else None,
            "index_exists": index_exists,
            "nutrition_targets_exists": targets_exists,
        }
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently migrate PostgreSQL workout_supplements schema.",
    )
    parser.add_argument(
        "--url",
        default=None,
        help="PostgreSQL database URL (defaults to SUPPLEMENTS_DATABASE_URL / WORKOUTS_DATABASE_URL / DATABASE_URL).",
    )
    args = parser.parse_args(argv)
    target_url: str | object = args.url if args.url is not None else _UNSET
    result = migrate_supplements_pg(target_url)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
