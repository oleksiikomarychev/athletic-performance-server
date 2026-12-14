from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping

logger = logging.getLogger(__name__)

ENV_USER_LINKS_KEY = "TG_USER_LINKS"


def _parse_env_links(raw: str | None) -> dict[int, str]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Invalid JSON in %s; ignoring env user links", ENV_USER_LINKS_KEY)
        return {}
    if not isinstance(parsed, Mapping):
        logger.warning("%s must be a JSON object mapping telegram_id -> user_id", ENV_USER_LINKS_KEY)
        return {}

    links: dict[int, str] = {}
    for key, value in parsed.items():
        if not isinstance(value, str) or not value.strip():
            continue
        raw_key = str(key).strip()
        if raw_key.startswith("tg:"):
            raw_key = raw_key[3:]
        try:
            tg_id = int(raw_key)
        except ValueError:
            logger.warning("Skipping non-integer telegram_id key %r in %s", key, ENV_USER_LINKS_KEY)
            continue
        links[tg_id] = value.strip()
    return links


class AccountLinkStore:
    """Resolves Telegram numeric IDs to WorkoutApp user IDs.

    Resolution order:
    1. Runtime binding created via `/link <uid>` (`link_user`).
    2. Static JSON map from the `TG_USER_LINKS` environment variable.
    3. Default fallback `f"tg:{telegram_id}"`.
    """

    def __init__(self, initial_links: Mapping[int, str] | None = None) -> None:
        self._runtime_links: dict[int, str] = {}
        if initial_links:
            for tg_id, uid in initial_links.items():
                self.link_user(tg_id, uid)

    def link_user(self, telegram_id: int, user_id: str) -> str:
        cleaned = (user_id or "").strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("user_id must be a non-empty string without whitespace")
        if len(cleaned) > 128:
            raise ValueError("user_id must be at most 128 characters")
        self._runtime_links[int(telegram_id)] = cleaned
        return cleaned

    def unlink_user(self, telegram_id: int) -> bool:
        return self._runtime_links.pop(int(telegram_id), None) is not None

    def clear_links(self) -> None:
        self._runtime_links.clear()

    def resolve_user_id(self, telegram_id: int) -> str:
        tg_id = int(telegram_id)
        if tg_id in self._runtime_links:
            return self._runtime_links[tg_id]

        env_links = _parse_env_links(os.getenv(ENV_USER_LINKS_KEY))
        if tg_id in env_links:
            return env_links[tg_id]

        return f"tg:{tg_id}"

    def is_linked(self, telegram_id: int) -> bool:
        tg_id = int(telegram_id)
        if tg_id in self._runtime_links:
            return True
        return tg_id in _parse_env_links(os.getenv(ENV_USER_LINKS_KEY))


_default_store = AccountLinkStore()


def get_account_link_store() -> AccountLinkStore:
    return _default_store


def resolve_user_id(telegram_id: int) -> str:
    return _default_store.resolve_user_id(telegram_id)


def link_user(telegram_id: int, user_id: str) -> str:
    return _default_store.link_user(telegram_id, user_id)


def unlink_user(telegram_id: int) -> bool:
    return _default_store.unlink_user(telegram_id)


def clear_links() -> None:
    _default_store.clear_links()
