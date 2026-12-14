# tg-bot-api-integration Specification

## Purpose

Defines Telegram bot (`tg_bot`) integration with the main WorkoutApp `gateway` REST API via `WorkoutApiClient`, optional `/link <uid>` account mapping, and explicit service-unavailable error reporting without local SQLite storage.

## Requirements

### Requirement: Telegram bot communicates exclusively with main WorkoutApp REST API without local SQLite domain storage
All `tg_bot` domain commands (`/maxes`, `/add_max`, `/plans`, `/workout`, `/export`) SHALL operate against the main `gateway` REST API using `WorkoutApiClient` with `X-User-Id` and `X-Internal-Secret`, SHALL support optional `/link <uid>` account mapping, and SHALL report a clear service-unavailable error instead of falling back to local SQLite when the gateway is unreachable.

#### Scenario: /maxes and /add_max read and persist 1RM records via main REST API
- **GIVEN** a Telegram user `12345` linked to `uid_alpha` (or default `tg:12345`) and a reachable `gateway` API
- **WHEN** the user runs `/maxes` and adds a 1RM via `WorkoutApiClient.create_user_max`
- **THEN** requests hit `/api/v1/user-max/...` with `X-User-Id: uid_alpha` and `X-Internal-Secret`, and no local SQLite `bot.db` session is opened

#### Scenario: /plans, /workout, and /export use live main API data and surface explicit errors on gateway failure
- **GIVEN** the gateway API returns active plan, next workout, and maxes (or fails with a connection/5xx error)
- **WHEN** the user invokes `/plans`, `/workout`, or `/export`
- **THEN** on success live gateway data is formatted/exported for the user
- **AND** on gateway failure the bot replies with an explicit unavailability message without writing to local SQLite
