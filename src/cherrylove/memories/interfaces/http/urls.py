"""Memories routes under /api/v1 (API-001)."""

from __future__ import annotations

from django.urls import path

from cherrylove.memories.interfaces.http.views import PlacesView, PlaceView, SongsView, SongView

urlpatterns = [
    path("songs", SongsView.as_view(), name="memories_songs"),
    path("songs/<uuid:song_id>", SongView.as_view(), name="memories_song"),
    path("places", PlacesView.as_view(), name="memories_places"),
    path("places/<uuid:place_id>", PlaceView.as_view(), name="memories_place"),
]
