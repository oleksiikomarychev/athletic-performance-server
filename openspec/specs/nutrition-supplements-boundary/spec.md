# nutrition-supplements-boundary Specification

## Purpose

Defines the gateway-to-workouts routing alignment (`/workouts/supplements/...`), PostgreSQL-only persistence without SQLite fallback (explicit HTTP `503`), and principal-scoped personal `session_data` isolation alongside a shared food catalog.

## Requirements

### Requirement: Gateway proxies supplements routes to workouts-service under /workouts/supplements
All supplements handlers in `gateway/gateway_app/routes/workouts.py` SHALL forward requests to `{WORKOUTS_SERVICE_URL}/workouts/supplements/...` matching `workouts_service/main.py`, and `GET /supplements/session/user/{user_id}` SHALL accept a string principal `user_id`.

#### Scenario: Gateway supplements upstream paths match workouts-service mounted routes
- **GIVEN** `workouts_service/main.py` mounts `supplements_router` under prefix `/workouts`
- **WHEN** `gateway/gateway_app/routes/workouts.py` forwards any `/supplements/*` endpoint (`food`, `supplement`, `medication`, `session`)
- **THEN** the upstream URL targets `{WORKOUTS_SERVICE_URL}/workouts/supplements/...` and `GET /supplements/session/user/{user_id}` accepts string UIDs

### Requirement: Supplements storage rejects SQLite fallback and surfaces explicit unavailability
`workouts_service/supplements/models.py` SHALL NOT fall back to SQLite or in-memory databases when `SUPPLEMENTS_DATABASE_URL` is missing, non-PostgreSQL, or unreachable; instead, supplements endpoints SHALL fail explicitly with HTTP `503 Service Unavailable` without affecting non-supplements routes in `workouts-service`.

#### Scenario: Missing or unreachable PostgreSQL URL fails explicitly without SQLite fallback
- **GIVEN** no PostgreSQL URL is configured for supplements (or PostgreSQL connection fails)
- **WHEN** `supplements` initializes and a client calls a supplements endpoint
- **THEN** no SQLite engine is created, `workouts-service` remains importable for other endpoints, and the supplements endpoint returns HTTP `503`

### Requirement: Personal nutrition session isolation with shared food catalog
All `session_data` routes SHALL derive ownership exclusively from the trusted principal (`get_current_user_id`), store `user_id` as a string UID, and restrict read, list, update, and delete operations to the owning user, while keeping `food` catalog entries shared and unaffected by personal session edits.

#### Scenario: Actor A cannot read, modify, or delete Actor B sessions and cannot spoof user_id
- **GIVEN** Actor A and Actor B each create a nutrition session via `POST /workouts/supplements/session`
- **WHEN** Actor A sends a payload with `user_id` set to Actor B, lists `GET /workouts/supplements/session`, or requests `GET`/`PUT`/`DELETE` on Actor B's session or `GET /workouts/supplements/session/user/{actor_b}`
- **THEN** `POST` persists Actor A's trusted `user_id`, `GET /session` returns only Actor A's sessions, `GET /session/user/{actor_b}` returns `403`, and direct read/update/delete of Actor B's session returns `404`

#### Scenario: Editing or deleting a food entry in Actor A session preserves Actor B session and shared food item
- **GIVEN** a shared `food` item referenced in both Actor A's and Actor B's nutrition sessions
- **WHEN** Actor A updates entry dosage or deletes their session
- **THEN** Actor B's session entries and the shared `food` record remain unchanged
