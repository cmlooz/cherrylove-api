"""`manage.py publish_due_cards`: the publish job's entry point (REQ-F-CARD-06, ADR-013 §3)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from cherrylove.cards import wiring


class PublishDueCardsCommand(BaseCommand):
    help = "Publish every card whose publish_at has passed (REQ-F-CARD-06)."

    def handle(self, *args: Any, **options: Any) -> None:
        result = wiring.publish_due_cards().execute()
        self.stdout.write(f"published: {result.published}")
        if result.failed:
            raise CommandError(f"failed: {', '.join(str(card_id) for card_id in result.failed)}")
