"""Wire shapes shared by the modules (ADR-001 §3, ADR-003 §2)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class SyncFieldsSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField(source="id.value")
    author_id = serializers.UUIDField(source="author_id.value", required=False)
    version = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


def all_of(auto_schema: Any, direction: Any, *parts: type[serializers.Serializer[Any]]) -> dict[str, Any]:
    return {"allOf": [auto_schema._map_serializer(part, direction) for part in parts]}
