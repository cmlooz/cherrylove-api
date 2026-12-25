"""Memories wire shapes; their generated schemas must equal the contract (ADR-003 §2, DEC-048)."""

from __future__ import annotations

import dataclasses
import uuid
from decimal import Decimal
from typing import Any

from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from cherrylove.memories.domain.place import Place
from cherrylove.shared.interfaces.http.serializers import SyncFieldsSerializer, all_of


# A FloatField would add `format: double`, which the contract does not have. It already rejects nan and inf.
@extend_schema_field({"type": "number"})
class NumberField(serializers.FloatField):
    pass


class _JsonNumberField(serializers.FloatField):
    """Only a JSON number, as the contract says: FloatField also takes `true` and `"3.4"`."""

    def to_internal_value(self, data: Any) -> float:
        if isinstance(data, bool) or not isinstance(data, int | float):
            self.fail("invalid")
        return super().to_internal_value(data)


@extend_schema_field({"type": "number", "minimum": -90, "maximum": 90})
class LatitudeField(_JsonNumberField):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(min_value=-90, max_value=90, **kwargs)


@extend_schema_field({"type": "number", "minimum": -180, "maximum": 180})
class LongitudeField(_JsonNumberField):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(min_value=-180, max_value=180, **kwargs)


class PlaceInputSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=120, trim_whitespace=False)
    latitude = LatitudeField()
    longitude = LongitudeField()
    description = serializers.CharField(max_length=4000, allow_blank=True, required=False, trim_whitespace=False)
    base_version = serializers.IntegerField(required=False)

    def validate_name(self, value: str) -> str:
        # Stored as typed, but whitespace alone is no text (DEC-060).
        if not value.strip():
            raise serializers.ValidationError("Blank.", code="blank")
        return value

    def validate_latitude(self, value: float) -> Decimal:
        return Decimal(str(value))

    def validate_longitude(self, value: float) -> Decimal:
        return Decimal(str(value))


class PlaceFieldsSerializer(serializers.Serializer[Any]):
    name = serializers.CharField()
    latitude = NumberField()
    longitude = NumberField()
    description = serializers.CharField(required=False, allow_null=True)
    memory_count = serializers.IntegerField(min_value=0)
    # Detail only: a body without the key leaves it out.
    memory_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class PlaceSerializer(PlaceFieldsSerializer, SyncFieldsSerializer):
    pass


class PlacePageSerializer(serializers.Serializer[Any]):
    results = PlaceSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PlaceSchema(OpenApiSerializerExtension):  # type: ignore[no-untyped-call]
    """The contract writes `Place` as `allOf` [sync fields, place fields]."""

    target_class = "cherrylove.memories.interfaces.http.serializers.PlaceSerializer"

    def map_serializer(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        return all_of(auto_schema, direction, SyncFieldsSerializer, PlaceFieldsSerializer)


def place_body(place: Place, *, memory_count: int, memory_ids: list[uuid.UUID] | None = None) -> Any:
    """`memory_ids` is None in list items, which do not carry the key."""
    values: dict[str, Any] = {field.name: getattr(place, field.name) for field in dataclasses.fields(place)}
    values["memory_count"] = memory_count
    if memory_ids is not None:
        values["memory_ids"] = memory_ids
    return PlaceSerializer(values).data
