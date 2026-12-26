"""Memories, places and songs endpoints (REQ-F-MEM-01/07/08/10, REQ-F-PLACE-01/02/03/05,
REQ-F-SONG-01/03/05/07/08): one use case per method (ADR-010).

Authentication is the project default, so views never import identity (DEC-061).
"""

from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cherrylove.memories import wiring
from cherrylove.memories.application.commands.upsert_memory import UpsertMemoryCommand
from cherrylove.memories.application.commands.upsert_place import UpsertPlaceCommand
from cherrylove.memories.application.commands.upsert_song import UpsertSongCommand
from cherrylove.memories.application.queries.places import PlaceDetail
from cherrylove.memories.interfaces.http.serializers import (
    MemoryInputSerializer,
    MemoryPageSerializer,
    MemorySerializer,
    PlaceInputSerializer,
    PlacePageSerializer,
    PlaceSerializer,
    SongInputSerializer,
    SongPageSerializer,
    SongSerializer,
    memory_body,
    memory_media,
    place_body,
    song_body,
    song_source,
)
from cherrylove.shared.interfaces.http.actor import IsCouplePartner, actor_of
from cherrylove.shared.interfaces.http.contract import error_headers, error_responses
from cherrylove.shared.interfaces.http.pagination import PAGE_PARAMETERS, page_body, parse_page_request


def _detail_body(detail: PlaceDetail) -> object:
    return place_body(detail.place, memory_count=detail.memory_count, memory_ids=detail.memory_ids)


class MemoriesView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_list_memories",
        tags=["memories"],
        parameters=[*PAGE_PARAMETERS, *error_headers("memories_list_memories")],
        responses={200: MemoryPageSerializer, **error_responses("memories_list_memories")},
    )
    def get(self, request: Request) -> Response:
        actor = actor_of(request)
        scope = f"{actor.couple_id}:memories_list_memories"
        page = wiring.list_memories().execute(actor, parse_page_request(request.query_params, scope))
        return Response(page_body(page, scope, memory_body))


class MemoryView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_get_memory",
        tags=["memories"],
        parameters=error_headers("memories_get_memory"),
        responses={200: MemorySerializer, **error_responses("memories_get_memory")},
    )
    def get(self, request: Request, memory_id: uuid.UUID) -> Response:
        return Response(memory_body(wiring.get_memory().execute(actor_of(request), memory_id)))

    @extend_schema(
        operation_id="memories_upsert_memory",
        tags=["memories"],
        request=MemoryInputSerializer,
        parameters=error_headers("memories_upsert_memory"),
        responses={200: MemorySerializer, 201: MemorySerializer, **error_responses("memories_upsert_memory")},
    )
    def put(self, request: Request, memory_id: uuid.UUID) -> Response:
        data = MemoryInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        result = wiring.upsert_memory().execute(
            UpsertMemoryCommand(
                actor=actor_of(request),
                memory_id=memory_id,
                memory_date=fields["memory_date"],
                media=memory_media(fields),
                description=fields.get("description"),
                song_id=fields.get("song_id"),
                place_id=fields.get("place_id"),
                base_version=fields.get("base_version"),
            )
        )
        return Response(memory_body(result.memory), status=201 if result.created else 200)

    @extend_schema(
        operation_id="memories_delete_memory",
        tags=["memories"],
        parameters=error_headers("memories_delete_memory"),
        responses={204: None, **error_responses("memories_delete_memory")},
    )
    def delete(self, request: Request, memory_id: uuid.UUID) -> Response:
        wiring.delete_memory().execute(actor_of(request), memory_id)
        return Response(status=204)


class PlacesView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_list_places",
        tags=["memories"],
        parameters=[*PAGE_PARAMETERS, *error_headers("memories_list_places")],
        responses={200: PlacePageSerializer, **error_responses("memories_list_places")},
    )
    def get(self, request: Request) -> Response:
        actor = actor_of(request)
        scope = f"{actor.couple_id}:memories_list_places"
        page = wiring.list_places().execute(actor, parse_page_request(request.query_params, scope))
        return Response(page_body(page, scope, lambda item: place_body(item.place, memory_count=item.memory_count)))


class PlaceView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_get_place",
        tags=["memories"],
        parameters=error_headers("memories_get_place"),
        responses={200: PlaceSerializer, **error_responses("memories_get_place")},
    )
    def get(self, request: Request, place_id: uuid.UUID) -> Response:
        return Response(_detail_body(wiring.get_place().execute(actor_of(request), place_id)))

    @extend_schema(
        operation_id="memories_upsert_place",
        tags=["memories"],
        request=PlaceInputSerializer,
        parameters=error_headers("memories_upsert_place"),
        responses={200: PlaceSerializer, 201: PlaceSerializer, **error_responses("memories_upsert_place")},
    )
    def put(self, request: Request, place_id: uuid.UUID) -> Response:
        data = PlaceInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        result = wiring.upsert_place().execute(
            UpsertPlaceCommand(
                actor=actor_of(request),
                place_id=place_id,
                name=fields["name"],
                latitude=fields["latitude"],
                longitude=fields["longitude"],
                description=fields.get("description"),
                base_version=fields.get("base_version"),
            )
        )
        return Response(_detail_body(result.detail), status=201 if result.created else 200)

    @extend_schema(
        operation_id="memories_delete_place",
        tags=["memories"],
        parameters=error_headers("memories_delete_place"),
        responses={204: None, **error_responses("memories_delete_place")},
    )
    def delete(self, request: Request, place_id: uuid.UUID) -> Response:
        wiring.delete_place().execute(actor_of(request), place_id)
        return Response(status=204)


class SongsView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_list_songs",
        tags=["memories"],
        parameters=[*PAGE_PARAMETERS, *error_headers("memories_list_songs")],
        responses={200: SongPageSerializer, **error_responses("memories_list_songs")},
    )
    def get(self, request: Request) -> Response:
        actor = actor_of(request)
        scope = f"{actor.couple_id}:memories_list_songs"
        page = wiring.list_songs().execute(actor, parse_page_request(request.query_params, scope))
        return Response(page_body(page, scope, song_body))


class SongView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="memories_get_song",
        tags=["memories"],
        parameters=error_headers("memories_get_song"),
        responses={200: SongSerializer, **error_responses("memories_get_song")},
    )
    def get(self, request: Request, song_id: uuid.UUID) -> Response:
        return Response(song_body(wiring.get_song().execute(actor_of(request), song_id)))

    @extend_schema(
        operation_id="memories_upsert_song",
        tags=["memories"],
        request=SongInputSerializer,
        parameters=error_headers("memories_upsert_song"),
        responses={200: SongSerializer, 201: SongSerializer, **error_responses("memories_upsert_song")},
    )
    def put(self, request: Request, song_id: uuid.UUID) -> Response:
        data = SongInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        result = wiring.upsert_song().execute(
            UpsertSongCommand(
                actor=actor_of(request),
                song_id=song_id,
                title=fields["title"],
                source=song_source(fields["source"]),
                note=fields.get("note"),
                memory_ids=fields.get("memory_ids", []),
                base_version=fields.get("base_version"),
            )
        )
        return Response(song_body(result.detail), status=201 if result.created else 200)

    @extend_schema(
        operation_id="memories_delete_song",
        tags=["memories"],
        parameters=error_headers("memories_delete_song"),
        responses={204: None, **error_responses("memories_delete_song")},
    )
    def delete(self, request: Request, song_id: uuid.UUID) -> Response:
        wiring.delete_song().execute(actor_of(request), song_id)
        return Response(status=204)
