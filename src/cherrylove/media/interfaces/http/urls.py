"""Media routes under /api/v1 (API-001)."""

from __future__ import annotations

from django.urls import path

from cherrylove.media.interfaces.http.views import AssetView, CompleteUploadView, SignedUrlsView, UploadsView

urlpatterns = [
    path("media/urls", SignedUrlsView.as_view(), name="media_create_signed_urls"),
    path("media/<uuid:media_id>", AssetView.as_view(), name="media_get_asset"),
    path("media/uploads", UploadsView.as_view(), name="media_create_upload"),
    path("media/uploads/<uuid:media_id>/complete", CompleteUploadView.as_view(), name="media_complete_upload"),
]
