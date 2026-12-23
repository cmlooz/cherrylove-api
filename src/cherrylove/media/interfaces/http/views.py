"""Media endpoints (REQ-F-MEM-09/10, ADR-007): one use case per method (ADR-010).

Authentication is the project default, so views never import identity (DEC-061).
"""

from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cherrylove.media import wiring
from cherrylove.media.application.commands.create_upload import CreateUploadCommand
from cherrylove.media.domain.asset import MediaKind
from cherrylove.media.interfaces.http.serializers import (
    MediaAssetSerializer,
    PresignedPostSerializer,
    UploadInputSerializer,
)
from cherrylove.shared.interfaces.http.actor import IsCouplePartner, actor_of
from cherrylove.shared.interfaces.http.contract import error_headers, error_responses


class UploadsView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="media_create_upload",
        tags=["media"],
        request=UploadInputSerializer,
        parameters=error_headers("media_create_upload"),
        responses={201: PresignedPostSerializer, **error_responses("media_create_upload")},
    )
    def post(self, request: Request) -> Response:
        data = UploadInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        upload = wiring.create_upload().execute(
            CreateUploadCommand(
                actor=actor_of(request),
                media_id=fields["media_id"],
                kind=MediaKind(fields["kind"]),
                content_type=fields["content_type"],
                size_bytes=fields["size_bytes"],
            )
        )
        body = {"url": upload.post.url, "fields": upload.post.fields, "expires_at": upload.expires_at}
        return Response(PresignedPostSerializer(body).data, status=201)


class CompleteUploadView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="media_complete_upload",
        tags=["media"],
        request=None,
        parameters=error_headers("media_complete_upload"),
        responses={202: MediaAssetSerializer, **error_responses("media_complete_upload")},
    )
    def post(self, request: Request, media_id: uuid.UUID) -> Response:
        asset = wiring.complete_upload().execute(actor_of(request), media_id)
        return Response(MediaAssetSerializer(asset).data, status=202)
