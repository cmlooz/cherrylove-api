"""Cards wire shapes; their generated schemas must equal the contract (ADR-003 §2, DEC-048)."""

from __future__ import annotations

import datetime
from typing import Any

from django.utils import timezone
from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers


class OffsetDateTimeField(serializers.DateTimeField):
    """RFC 3339 with an offset: a local time without one is ambiguous, so it is `invalid_format`."""

    def enforce_timezone(self, value: datetime.datetime) -> datetime.datetime:
        if timezone.is_naive(value):
            self.fail("invalid", format="RFC 3339 with an offset")
        return super().enforce_timezone(value)


@extend_schema_field({"oneOf": [{"type": "string", "format": "date-time"}]})
class NullableDateTimeField(serializers.DateTimeField):
    """`Timestamp | null` as a `oneOf`, like the contract."""


class CardInputSerializer(serializers.Serializer[Any]):
    body = serializers.CharField(max_length=2000, trim_whitespace=False)
    publish_at = OffsetDateTimeField()
    base_version = serializers.IntegerField(required=False)

    def validate_body(self, value: str) -> str:
        # Stored as typed, but whitespace alone is no text (DEC-060).
        if not value.strip():
            raise serializers.ValidationError("Blank.", code="blank")
        return value


class SyncFieldsSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField(source="id.value")
    author_id = serializers.UUIDField(source="author_id.value", required=False)
    version = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class CardFieldsSerializer(serializers.Serializer[Any]):
    body = serializers.CharField()
    publish_at = serializers.DateTimeField()
    published_at = NullableDateTimeField(required=False, allow_null=True)


class CardSerializer(CardFieldsSerializer, SyncFieldsSerializer):
    pass


class TodayCardsSerializer(serializers.Serializer[Any]):
    mode = serializers.ChoiceField(choices=["today", "random_past"])
    cards = CardSerializer(many=True)


class CardPageSerializer(serializers.Serializer[Any]):
    results = CardSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PendingCountSerializer(serializers.Serializer[Any]):
    count = serializers.IntegerField(min_value=0)


class CardSchema(OpenApiSerializerExtension):  # type: ignore[no-untyped-call]
    """The contract writes `Card` as `allOf` [sync fields, card fields]."""

    target_class = "cherrylove.cards.interfaces.http.serializers.CardSerializer"

    def map_serializer(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        parts = (SyncFieldsSerializer, CardFieldsSerializer)
        return {"allOf": [auto_schema._map_serializer(part, direction) for part in parts]}
