"""Media routes under /api/v1 (API-001)."""

from __future__ import annotations

from django.urls import path

from cherrylove.media.interfaces.http.views import CompleteUploadView, UploadsView

urlpatterns = [
    path("media/uploads", UploadsView.as_view(), name="media_create_upload"),
    path("media/uploads/<uuid:media_id>/complete", CompleteUploadView.as_view(), name="media_complete_upload"),
]
