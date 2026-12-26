"""Cross-couple harness, generated from the URL conf (ADR-005 §7, ADR-014 §5, REQ-N-SEC-02).

Every `/api/v1` route with a path parameter must be listed here: either with a `ResourceFactory` (the
integration suite then sends couple B's token to couple A's resource on every method and expects 404), or
in `PUBLIC_ROUTES` with the reason it is not couple-scoped. A new route in neither list fails the
architecture test, so no endpoint can skip the check. Each content module adds its factories (F3+).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from django.urls import URLPattern, URLResolver, get_resolver

from cherrylove.media.infrastructure.repositories import DjangoMediaAssetRepository
from tests.integration.cards.factories import make_card
from tests.integration.media.media_factories import new_asset
from tests.integration.memories.memories_factories import make_memory_row, make_place_row, make_song_row


@dataclass(frozen=True, slots=True)
class Route:
    name: str
    path: str
    parameters: tuple[str, ...]
    callback: Any


@dataclass(frozen=True, slots=True)
class ResourceFactory:
    """`create(couple, author)` stores a resource of `couple` and returns the URL kwargs addressing it.

    `bodies` gives a method a valid body, so the request reaches the lookup instead of failing validation.
    """

    create: Callable[[Any, Any], dict[str, str]]
    methods: tuple[str, ...]
    bodies: Mapping[str, Mapping[str, object]] = field(default_factory=dict)


def _card(couple: Any, author: Any) -> dict[str, str]:
    return {"card_id": str(make_card(couple, author).id)}


def _pending_upload(couple: Any, author: Any) -> dict[str, str]:
    asset = new_asset(couple, author)
    DjangoMediaAssetRepository().add(asset)
    return {"media_id": str(asset.id)}


def _memory(couple: Any, author: Any) -> dict[str, str]:
    return {"memory_id": str(make_memory_row(couple, author).id)}


def _place(couple: Any, author: Any) -> dict[str, str]:
    return {"place_id": str(make_place_row(couple, author).id)}


def _song(couple: Any, author: Any) -> dict[str, str]:
    return {"song_id": str(make_song_row(couple, author).id)}


FACTORIES: dict[str, ResourceFactory] = {
    "cards_card": ResourceFactory(
        create=_card,
        methods=("GET", "PUT", "DELETE"),
        bodies={"PUT": {"body": "not yours", "publish_at": "2027-01-01T12:00:00Z"}},
    ),
    "media_complete_upload": ResourceFactory(create=_pending_upload, methods=("POST",)),
    "media_get_asset": ResourceFactory(create=_pending_upload, methods=("GET",)),
    "memories_memory": ResourceFactory(
        create=_memory,
        methods=("GET", "PUT", "DELETE"),
        bodies={
            "PUT": {"memory_date": "2026-10-31", "media_kind": "photo", "external_url": "https://example.com/x.jpg"}
        },
    ),
    "memories_place": ResourceFactory(
        create=_place,
        methods=("GET", "PUT", "DELETE"),
        bodies={"PUT": {"name": "not yours", "latitude": 1, "longitude": 1}},
    ),
    "memories_song": ResourceFactory(
        create=_song,
        methods=("GET", "PUT", "DELETE"),
        bodies={"PUT": {"title": "not yours", "source": {"type": "youtube", "provider_ref": "dQw4w9WgXcQ"}}},
    ),
}

PUBLIC_ROUTES: dict[str, str] = {
    "identity_get_invite": "anonymous; addressed by a secret invite token, not by a couple-owned ID (ADR-004 §5)",
    "identity_accept_invite": "anonymous; addressed by a secret invite token, not by a couple-owned ID (ADR-004 §5)",
}


def _walk(patterns: list[Any], prefix: str = "") -> Iterator[Route]:
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _walk(entry.url_patterns, prefix + str(entry.pattern))
        elif isinstance(entry, URLPattern):
            converters = getattr(entry.pattern, "converters", {})
            yield Route(entry.name or "", prefix + str(entry.pattern), tuple(converters), entry.callback)


def api_routes() -> list[Route]:
    return [route for route in _walk(get_resolver().url_patterns) if route.path.startswith("api/v1/")]
