"""Models available to the signed-in ChatGPT account."""

from __future__ import annotations

from collections.abc import Iterable
import logging
import re
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

from .const import DEFAULT_MODEL, MODELS

_LOGGER = logging.getLogger(__name__)

CATALOG_ENDPOINT = "https://chatgpt.com/backend-api/codex/models"
CATALOG_CLIENT_VERSION = "1.1.0"

_SLUG = re.compile(r"gpt-(\d+(?:\.\d+)*)-(.+)")


def parse_catalog(payload: Any) -> list[dict[str, str]]:
    """Return the selectable models of a catalog response as select options."""
    return [
        {"value": model["slug"], "label": model.get("display_name") or model["slug"]}
        for model in payload["models"]
        if model.get("visibility") == "list" and model.get("slug")
    ]


async def async_get_models(
    hass: HomeAssistant, oauth_session: OAuth2Session
) -> list[dict[str, str]]:
    """Return the models of the signed-in account, or the built-in list."""
    try:
        await oauth_session.async_ensure_token_valid()
        token = oauth_session.token
        headers = {
            "Authorization": f"Bearer {token['access_token']}",
            "Accept": "application/json",
        }
        if account_id := token.get("account_id"):
            headers["ChatGPT-Account-Id"] = account_id
        async with async_get_clientsession(hass).get(
            CATALOG_ENDPOINT,
            params={"client_version": CATALOG_CLIENT_VERSION},
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            resp.raise_for_status()
            if models := parse_catalog(await resp.json()):
                return models
    except Exception as err:  # noqa: BLE001 - the built-in list is always usable
        _LOGGER.warning("Could not fetch the Codex model catalog: %r", err)
    return [{"value": model, "label": model} for model in MODELS]


def _split(model: str) -> tuple[tuple[int, ...], str]:
    """Split a model name into its version and family."""
    if match := _SLUG.fullmatch(model):
        return tuple(int(part) for part in match[1].split(".")), match[2]
    return (), model


def find_replacement(model: str, available: Iterable[str]) -> str | None:
    """Return the closest available replacement for a retired model.

    Prefers the newest model of the same family (``gpt-6-luna`` -> ``gpt-7-luna``),
    then the newest one of the default model's family, then the first in the catalog.
    """
    candidates = [name for name in available if name != model]
    for family in (_split(model)[1], _split(DEFAULT_MODEL)[1]):
        if same_family := [name for name in candidates if _split(name)[1] == family]:
            return max(same_family, key=_split)
    return candidates[0] if candidates else None
