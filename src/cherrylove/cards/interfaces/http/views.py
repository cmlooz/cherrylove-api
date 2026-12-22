"""Cards endpoints (REQ-F-CARD-01..07): one use case per method (ADR-010).

Authentication is the project default, so views never import identity (DEC-061).
"""

from __future__ import annotations

import uuid

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from cherrylove.cards import wiring
from cherrylove.cards.application.commands.upsert_card import UpsertCardCommand
from cherrylove.cards.interfaces.http.serializers import (
    CardInputSerializer,
    CardPageSerializer,
    CardSerializer,
    PendingCountSerializer,
    TodayCardsSerializer,
)
from cherrylove.shared.application.pagination import DEFAULT_LIMIT, MAX_LIMIT
from cherrylove.shared.interfaces.http.actor import IsCouplePartner, actor_of
from cherrylove.shared.interfaces.http.contract import error_headers, error_responses
from cherrylove.shared.interfaces.http.pagination import page_body, parse_page_request

PAGE_PARAMETERS = [
    OpenApiParameter("cursor", str),
    OpenApiParameter("limit", {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT}),
]


class TodayCardsView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="cards_list_today",
        tags=["cards"],
        parameters=error_headers("cards_list_today"),
        responses={200: TodayCardsSerializer, **error_responses("cards_list_today")},
    )
    def get(self, request: Request) -> Response:
        return Response(TodayCardsSerializer(wiring.today_cards().execute(actor_of(request))).data)


class MyCardsView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="cards_list_mine",
        tags=["cards"],
        parameters=[*PAGE_PARAMETERS, *error_headers("cards_list_mine")],
        responses={200: CardPageSerializer, **error_responses("cards_list_mine")},
    )
    def get(self, request: Request) -> Response:
        actor = actor_of(request)
        scope = f"{actor.couple_id}:{actor.user_id}:cards_list_mine"
        page = wiring.my_cards().execute(actor, parse_page_request(request.query_params, scope))
        return Response(page_body(page, scope, lambda card: CardSerializer(card).data))


class PendingCountView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="cards_get_pending_count",
        tags=["cards"],
        parameters=error_headers("cards_get_pending_count"),
        responses={200: PendingCountSerializer, **error_responses("cards_get_pending_count")},
    )
    def get(self, request: Request) -> Response:
        count = wiring.pending_cards().execute(actor_of(request))
        return Response(PendingCountSerializer({"count": count}).data)


class CardView(APIView):
    permission_classes = (IsCouplePartner,)

    @extend_schema(
        operation_id="cards_get_card",
        tags=["cards"],
        parameters=error_headers("cards_get_card"),
        responses={200: CardSerializer, **error_responses("cards_get_card")},
    )
    def get(self, request: Request, card_id: uuid.UUID) -> Response:
        return Response(CardSerializer(wiring.get_card().execute(actor_of(request), card_id)).data)

    @extend_schema(
        operation_id="cards_upsert_card",
        tags=["cards"],
        request=CardInputSerializer,
        parameters=error_headers("cards_upsert_card"),
        responses={200: CardSerializer, 201: CardSerializer, **error_responses("cards_upsert_card")},
    )
    def put(self, request: Request, card_id: uuid.UUID) -> Response:
        data = CardInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        result = wiring.upsert_card().execute(
            UpsertCardCommand(
                actor=actor_of(request),
                card_id=card_id,
                body=fields["body"],
                publish_at=fields["publish_at"],
                base_version=fields.get("base_version"),
            )
        )
        return Response(CardSerializer(result.card).data, status=201 if result.created else 200)

    @extend_schema(
        operation_id="cards_delete_card",
        tags=["cards"],
        parameters=error_headers("cards_delete_card"),
        responses={204: None, **error_responses("cards_delete_card")},
    )
    def delete(self, request: Request, card_id: uuid.UUID) -> Response:
        wiring.delete_card().execute(actor_of(request), card_id)
        return Response(status=204)
