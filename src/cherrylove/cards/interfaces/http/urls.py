"""Cards routes under /api/v1 (API-001)."""

from __future__ import annotations

from django.urls import path

from cherrylove.cards.interfaces.http.views import CardView, MyCardsView, PendingCountView, TodayCardsView

urlpatterns = [
    path("cards/today", TodayCardsView.as_view(), name="cards_today"),
    path("cards/mine", MyCardsView.as_view(), name="cards_mine"),
    path("cards/pending-count", PendingCountView.as_view(), name="cards_pending_count"),
    path("cards/<uuid:card_id>", CardView.as_view(), name="cards_card"),
]
