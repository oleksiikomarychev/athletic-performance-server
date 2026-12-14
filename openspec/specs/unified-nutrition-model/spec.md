# unified-nutrition-model Specification

## Purpose

Defines unified personal nutrition targets (`nutrition_targets`), daily target-vs-actual intake overview (`GET /workouts/supplements/overview`), and idempotent PostgreSQL schema migration for `session_data.user_id` (`VARCHAR(128)`).

## Requirements

### Requirement: Unified personal nutrition targets and daily intake overview
`workouts-service/supplements` and `gateway` SHALL expose principal-scoped `GET`/`PUT /workouts/supplements/target` and `GET /workouts/supplements/overview?date=YYYY-MM-DD` combining personal targets, actual daily macro totals across `session_data.entries`, remaining macro deltas, and day sessions without exposing other users' data.

#### Scenario: User upserts personal nutrition target and reads unified daily overview
- **GIVEN** Actor A saves a personal nutrition target (`2400 kcal`, `180g P`, `70g F`, `260g C`) and logs a session on `2026-12-13` with food entries totaling `800 kcal`, `60g P`, `20g F`, `95g C`
- **WHEN** Actor A calls `GET /workouts/supplements/overview?date=2026-12-13`
- **THEN** the response returns Actor A's `target`, `actual_totals` (`800/60/20/95`), `remaining` (`1600/120/50/165`), and only Actor A's sessions for that date
- **AND** Actor B calling `GET /workouts/supplements/overview?date=2026-12-13` sees `target: null`, zero totals, and an empty sessions list

### Requirement: Idempotent PostgreSQL migration upgrades session_data.user_id to VARCHAR(128)
`supplements/migrate_supplements_pg.py` SHALL idempotently alter `session_data.user_id` to `VARCHAR(128)` (preserving existing rows), create `ix_session_data_user_id`, and ensure `nutrition_targets` exists in PostgreSQL without falling back to SQLite.

#### Scenario: Migration applies cleanly to PostgreSQL workout_supplements and supports string UIDs
- **GIVEN** PostgreSQL database `workout_supplements` has `session_data.user_id` as `integer`
- **WHEN** `migrate_supplements_pg` runs twice (idempotency check)
- **THEN** `session_data.user_id` has type `character varying(128)`, `nutrition_targets` exists, and inserting/reading a string UID session and target succeeds on PostgreSQL
