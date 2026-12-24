"""Media wire shapes; their generated schemas must equal the contract (ADR-003 §2, DEC-048)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from cherrylove.media.domain.asset import CONTENT_TYPES, MediaKind, MediaStatus

KINDS = [kind.value for kind in MediaKind]
STATUSES = [status.value for status in MediaStatus]
ALL_CONTENT_TYPES = sorted(set[str]().union(*CONTENT_TYPES.values()))
# What the size column can hold; kept out of the schema, which states no maximum.
MAX_STORABLE_BYTES = 2**63 - 1


class UploadInputSerializer(serializers.Serializer[Any]):
    media_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=KINDS)
    content_type = serializers.ChoiceField(choices=ALL_CONTENT_TYPES)
    size_bytes = serializers.IntegerField(min_value=1)

    def validate_size_bytes(self, value: int) -> int:
        if value > MAX_STORABLE_BYTES:
            raise serializers.ValidationError("Too large.", code="max_value")
        return value


class PresignedPostSerializer(serializers.Serializer[Any]):
    url = serializers.URLField()
    # The metaclass takes the declaration out of the class, so DRF's `fields` property stays.
    fields = serializers.DictField(child=serializers.CharField())  # type: ignore[assignment]
    expires_at = serializers.DateTimeField()


class UrlRequestSerializer(serializers.Serializer[Any]):
    media_id = serializers.UUIDField()
    # Any string: an unknown variant is left out of the answer, not a 400.
    variant = serializers.CharField(allow_blank=True, trim_whitespace=False)


class SignedUrlsInputSerializer(serializers.Serializer[Any]):
    items = serializers.ListField(child=UrlRequestSerializer(), max_length=100)


class SignedUrlSerializer(serializers.Serializer[Any]):
    media_id = serializers.UUIDField()
    variant = serializers.CharField()
    url = serializers.URLField()
    expires_at = serializers.DateTimeField()


class SignedUrlsSerializer(serializers.Serializer[Any]):
    urls = serializers.ListField(child=SignedUrlSerializer())


class MediaAssetSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField(source="id.value")
    kind = serializers.ChoiceField(choices=KINDS)
    status = serializers.ChoiceField(choices=STATUSES)
    variants = serializers.ListField(child=serializers.CharField(), required=False)
    rejection_code = serializers.CharField(required=False, allow_null=True)
