"""Tests for the model catalog and the replacement of retired models."""

from __future__ import annotations

from types import MappingProxyType
from unittest.mock import patch

from homeassistant.components.conversation import UserContent
from homeassistant.config_entries import ConfigSubentry
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.codex_conversation.codex_api import (
    CodexApiError,
    CodexRequest,
    OutputTextDelta,
)
from custom_components.codex_conversation.const import CONF_MODEL, MODELS
from custom_components.codex_conversation.conversation import (
    async_find_replacement,
    async_run_chat_log,
    async_store_model,
)
from custom_components.codex_conversation.model_catalog import (
    CATALOG_ENDPOINT,
    async_get_models,
    find_replacement,
)

from .conftest import make_chat_log

RETIRED = CodexApiError(400, '{"error":{"code":"model_not_found"}}')
CATALOG = {
    "models": [
        {"slug": "gpt-7-sol", "display_name": "GPT-7 Sol", "visibility": "list"},
        {"slug": "gpt-7-luna", "visibility": "list"},
        {"slug": "gpt-hidden", "visibility": "hide"},
    ]
}


@pytest.mark.parametrize(
    ("model", "available", "expected"),
    [
        ("gpt-6-luna", ["gpt-7-sol", "gpt-6.5-luna", "gpt-6.10-luna"], "gpt-6.10-luna"),
        ("gpt-5.1-codex", ["gpt-7-sol", "gpt-6-luna", "gpt-7-luna"], "gpt-7-luna"),
        ("gpt-6-luna", ["gpt-6-luna", "nova", "gpt-7-sol"], "nova"),
        ("gpt-6-luna", ["gpt-6-luna"], None),
    ],
)
def test_find_replacement(model, available, expected):
    assert find_replacement(model, available) == expected


async def test_get_models_from_account(hass, aioclient_mock, mock_oauth_session):
    aioclient_mock.get(CATALOG_ENDPOINT, json=CATALOG)
    assert await async_get_models(hass, mock_oauth_session) == [
        {"value": "gpt-7-sol", "label": "GPT-7 Sol"},
        {"value": "gpt-7-luna", "label": "gpt-7-luna"},
    ]


@pytest.mark.parametrize("response", [{"status": 500}, {"json": {}}, {"text": "x"}])
async def test_get_models_falls_back(
    hass, aioclient_mock, mock_oauth_session, response
):
    aioclient_mock.get(CATALOG_ENDPOINT, **response)
    models = await async_get_models(hass, mock_oauth_session)
    assert [model["value"] for model in models] == MODELS


async def _run(stream, replace):
    with patch(
        "custom_components.codex_conversation.codex_api.CodexClient"
    ) as client_cls:
        client = client_cls.return_value
        client.stream = stream
        return await async_run_chat_log(
            chat_log=make_chat_log([UserContent(content="Hi")]),
            client=client,
            model="gpt-6-luna",
            entity_id="conversation.codex",
            reasoning_effort="low",
            reasoning_summary="auto",
            text_verbosity="low",
            async_replace_model=replace,
        )


async def test_retired_model_is_replaced(hass, aioclient_mock, mock_oauth_session):
    aioclient_mock.get(CATALOG_ENDPOINT, json=CATALOG)
    sent = []

    async def stream(request):
        sent.append(request.model)
        if request.model == "gpt-6-luna":
            raise RETIRED
        yield OutputTextDelta(delta="Hello", content_index=0)

    used = await _run(
        stream, lambda old: async_find_replacement(hass, mock_oauth_session, old)
    )
    assert used == "gpt-7-luna"
    assert sent == ["gpt-6-luna", "gpt-7-luna"]


@pytest.mark.parametrize(
    ("error", "attempts"), [(RETIRED, 2), (CodexApiError(400, "bad input"), 1)]
)
async def test_errors_do_not_loop(error, attempts):
    sent = []

    async def stream(request):
        sent.append(request.model)
        raise error
        yield

    async def replace(old):
        return "gpt-7-luna"

    with pytest.raises(HomeAssistantError):
        await _run(stream, replace)
    assert len(sent) == attempts


async def test_store_model(hass, mock_config_entry):
    subentry = ConfigSubentry(
        data=MappingProxyType({CONF_MODEL: "gpt-6-luna", "prompt": "Hi"}),
        subentry_type="conversation",
        title="Codex (gpt-6-luna)",
        unique_id=None,
    )
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_add_subentry(mock_config_entry, subentry)

    async_store_model(hass, mock_config_entry, subentry, "gpt-6-luna", "gpt-7-luna")

    stored = mock_config_entry.subentries[subentry.subentry_id]
    assert stored.title == "Codex (gpt-7-luna)"
    assert stored.data == {CONF_MODEL: "gpt-7-luna", "prompt": "Hi"}


@pytest.mark.parametrize(
    ("model", "reasoning"),
    [("gpt-6-luna", True), ("gpt-10-sol", True), ("gpt-4o", False)],
)
def test_reasoning_options(model, reasoning):
    assert ("reasoning" in CodexRequest(model=model, input=[]).to_body()) is reasoning
