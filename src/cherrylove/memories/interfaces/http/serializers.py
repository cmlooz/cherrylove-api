"""Memories wire shapes; their generated schemas must equal the contract (ADR-003 §2, DEC-048)."""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any, ClassVar

from django.core.validators import URLValidator
from drf_spectacular.extensions import OpenApiSerializerExtension, OpenApiSerializerFieldExtension
from drf_spectacular.plumbing import ResolvedComponent
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail

from cherrylove.memories.application.queries.songs import SongDetail
from cherrylove.memories.domain.memory import MediaKind, Memory, MemoryMedia
from cherrylove.memories.domain.place import Place
from cherrylove.memories.domain.song_source import SOURCE_FIELD, SongSource, SourceType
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


def _require_text(value: str) -> str:
    # Stored as typed, but whitespace alone is no text (DEC-060).
    if not value.strip():
        raise serializers.ValidationError("Blank.", code="blank")
    return value


class PlaceInputSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=120, trim_whitespace=False)
    latitude = LatitudeField()
    longitude = LongitudeField()
    description = serializers.CharField(max_length=4000, allow_blank=True, required=False, trim_whitespace=False)
    base_version = serializers.IntegerField(required=False)

    def validate_name(self, value: str) -> str:
        return _require_text(value)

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


URL_MAX_LENGTH = 2048


@extend_schema_field({"type": "string", "format": "uri", "pattern": "^https://"})
class HttpsUrlField(serializers.CharField):
    pass


def _require_url(value: str) -> str:
    # Checked here: a `max_length` would enter the schema, and `URLValidator` also refuses a long one.
    if len(value) > URL_MAX_LENGTH:
        raise serializers.ValidationError("Too long.", code="max_length")
    # The domain then requires https.
    URLValidator()(value)
    return value


class SongSourceUploadSerializer(serializers.Serializer[Any]):
    media_id = serializers.UUIDField()


class SongSourceAudioUrlSerializer(serializers.Serializer[Any]):
    url = HttpsUrlField(trim_whitespace=False)

    def validate_url(self, value: str) -> str:
        return _require_url(value)


class SongSourceSpotifySerializer(serializers.Serializer[Any]):
    provider_ref = serializers.CharField(trim_whitespace=False)


class SongSourceYoutubeSerializer(serializers.Serializer[Any]):
    provider_ref = serializers.CharField(trim_whitespace=False)


# Each serializer holds the one field of its type; `type` itself is handled by `SongSourceField`.
SOURCE_SERIALIZERS: Mapping[SourceType, type[serializers.Serializer[Any]]] = {
    SourceType.UPLOAD: SongSourceUploadSerializer,
    SourceType.AUDIO_URL: SongSourceAudioUrlSerializer,
    SourceType.SPOTIFY: SongSourceSpotifySerializer,
    SourceType.YOUTUBE: SongSourceYoutubeSerializer,
}


def _type_error(code: str) -> serializers.ValidationError:
    return serializers.ValidationError({"type": [ErrorDetail("Invalid type.", code)]})


class SongSourceField(serializers.Field[Any, Any, Any, Any]):
    """The source union, told apart by `type` (ADR-007 §6); keys of other types are ignored."""

    default_error_messages: ClassVar = {"not_a_dict": "Not an object."}

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, Mapping):
            self.fail("not_a_dict")
        if "type" not in data:
            raise _type_error("required")
        kind = data["type"]
        if not isinstance(kind, str) or kind not in SOURCE_SERIALIZERS:
            raise _type_error("invalid_choice")
        source = SOURCE_SERIALIZERS[SourceType(kind)](data=data)
        source.is_valid(raise_exception=True)
        return {"type": SourceType(kind), **source.validated_data}

    def to_representation(self, value: SongSource) -> dict[str, Any]:
        name = SOURCE_FIELD[value.type]
        return {"type": value.type.value, **SOURCE_SERIALIZERS[value.type]({name: getattr(value, name)}).data}


_SOURCE_CONSTRUCTORS: Mapping[SourceType, Callable[[Any], SongSource]] = {
    SourceType.UPLOAD: SongSource.upload,
    SourceType.AUDIO_URL: SongSource.audio_url,
    SourceType.SPOTIFY: SongSource.spotify,
    SourceType.YOUTUBE: SongSource.youtube,
}


def song_source(values: Mapping[str, Any]) -> SongSource:
    """The domain source of a validated body; its `FieldError`s come after every format error."""
    kind: SourceType = values["type"]
    return _SOURCE_CONSTRUCTORS[kind](values[SOURCE_FIELD[kind]])


class SongSourceSchema(OpenApiSerializerFieldExtension):  # type: ignore[no-untyped-call]
    """The contract's `oneOf` with a discriminator, over four components with fixed names.

    drf-spectacular writes no `const` and would rename request components, and the drift check compares
    the mapping as text. The components are registered here, so `include_contract_components` cannot
    fill them from the contract and compare it with itself.
    """

    target_class = "cherrylove.memories.interfaces.http.serializers.SongSourceField"

    def map_serializer_field(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        mapping: dict[str, str] = {}
        for kind, serializer in SOURCE_SERIALIZERS.items():
            # Always the response mapping: the request one adds `minLength`, and one component serves both.
            schema = auto_schema._map_serializer(serializer, "response")
            schema["properties"]["type"] = {"const": kind.value}
            schema["required"] = sorted([*schema["required"], "type"])
            component = ResolvedComponent(  # type: ignore[no-untyped-call]
                name=serializer.__name__.removesuffix("Serializer"),
                type=ResolvedComponent.SCHEMA,
                schema=schema,
                object=serializer,
            )
            auto_schema.registry.register_on_missing(component)
            mapping[kind.value] = component.ref["$ref"]
        return {
            "oneOf": [{"$ref": ref} for ref in mapping.values()],
            "discriminator": {"propertyName": "type", "mapping": mapping},
        }


class SongInputSerializer(serializers.Serializer[Any]):
    title = serializers.CharField(max_length=120, trim_whitespace=False)
    source = SongSourceField()  # type: ignore[assignment]  # the contract's name, not DRF's `Field.source`
    note = serializers.CharField(max_length=4000, allow_blank=True, required=False, trim_whitespace=False)
    memory_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    base_version = serializers.IntegerField(required=False)

    def validate_title(self, value: str) -> str:
        return _require_text(value)


class SongFieldsSerializer(serializers.Serializer[Any]):
    title = serializers.CharField()
    source = SongSourceField()  # type: ignore[assignment]  # the contract's name, not DRF's `Field.source`
    note = serializers.CharField(required=False, allow_null=True)
    memory_ids = serializers.ListField(child=serializers.UUIDField())


class SongSerializer(SongFieldsSerializer, SyncFieldsSerializer):
    pass


class SongPageSerializer(serializers.Serializer[Any]):
    results = SongSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class SongSchema(OpenApiSerializerExtension):  # type: ignore[no-untyped-call]
    """The contract writes `Song` as `allOf` [sync fields, song fields]."""

    target_class = "cherrylove.memories.interfaces.http.serializers.SongSerializer"

    def map_serializer(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        return all_of(auto_schema, direction, SyncFieldsSerializer, SongFieldsSerializer)


def song_body(detail: SongDetail) -> Any:
    song = detail.song
    values: dict[str, Any] = {field.name: getattr(song, field.name) for field in dataclasses.fields(song)}
    values["memory_ids"] = detail.memory_ids
    return SongSerializer(values).data


# drf-spectacular appends `{type: null}` to a `oneOf` of an allow_null field: the contract's `Uuid | null`.
@extend_schema_field({"oneOf": [{"type": "string", "format": "uuid"}]})
class NullableUuidField(serializers.UUIDField):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(allow_null=True, **kwargs)


MEDIA_KINDS = [kind.value for kind in MediaKind]


class MemoryInputSerializer(serializers.Serializer[Any]):
    memory_date = serializers.DateField()
    media_kind = serializers.ChoiceField(choices=MEDIA_KINDS)
    media_id = serializers.UUIDField(required=False)
    external_url = HttpsUrlField(required=False, trim_whitespace=False)
    description = serializers.CharField(max_length=4000, allow_blank=True, required=False, trim_whitespace=False)
    song_id = NullableUuidField(required=False)
    place_id = NullableUuidField(required=False)
    base_version = serializers.IntegerField(required=False)

    def validate_external_url(self, value: str) -> str:
        return _require_url(value)


class MemoryInputSchema(OpenApiSerializerExtension):  # type: ignore[no-untyped-call]
    """drf-spectacular adds `minLength` to a request text; the contract has only the pattern, which says more."""

    target_class = "cherrylove.memories.interfaces.http.serializers.MemoryInputSerializer"

    def map_serializer(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        schema: dict[str, Any] = auto_schema._map_serializer(self.target, direction, bypass_extensions=True)
        schema["properties"]["external_url"].pop("minLength", None)
        return schema


def memory_media(values: Mapping[str, Any]) -> MemoryMedia:
    """The domain media of a validated body; its `FieldError`s come after every format error."""
    return MemoryMedia(MediaKind(values["media_kind"]), values.get("media_id"), values.get("external_url"))


class MemoryFieldsSerializer(serializers.Serializer[Any]):
    memory_date = serializers.DateField()
    media_kind = serializers.ChoiceField(choices=MEDIA_KINDS)
    media_id = NullableUuidField(required=False)
    external_url = serializers.CharField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_null=True)
    song_id = NullableUuidField(required=False)
    place_id = NullableUuidField(required=False)


class MemorySerializer(MemoryFieldsSerializer, SyncFieldsSerializer):
    pass


class MemoryPageSerializer(serializers.Serializer[Any]):
    results = MemorySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class MemorySchema(OpenApiSerializerExtension):  # type: ignore[no-untyped-call]
    """The contract writes `Memory` as `allOf` [sync fields, memory fields]."""

    target_class = "cherrylove.memories.interfaces.http.serializers.MemorySerializer"

    def map_serializer(self, auto_schema: Any, direction: Any) -> dict[str, Any]:
        return all_of(auto_schema, direction, SyncFieldsSerializer, MemoryFieldsSerializer)


def memory_body(memory: Memory) -> Any:
    values: dict[str, Any] = {field.name: getattr(memory, field.name) for field in dataclasses.fields(memory)}
    values["media_kind"] = memory.media.kind.value
    values["media_id"] = memory.media.media_id
    values["external_url"] = memory.media.external_url
    values["song_id"] = None if memory.song_id is None else memory.song_id.value
    values["place_id"] = None if memory.place_id is None else memory.place_id.value
    return MemorySerializer(values).data
