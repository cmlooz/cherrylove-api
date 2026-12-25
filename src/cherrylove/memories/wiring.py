"""Composition root of the memories module (ADR-002 §1): plain constructors, no DI library."""

from __future__ import annotations

from functools import cache

from django.conf import settings

from cherrylove.audit.application.public import audit_log
from cherrylove.memories.application.commands.delete_place import DeletePlace
from cherrylove.memories.application.commands.upsert_place import UpsertPlace
from cherrylove.memories.application.queries.places import GetPlace, ListPlaces
from cherrylove.memories.infrastructure.queries import DjangoPlaceReader
from cherrylove.memories.infrastructure.repositories import DjangoMemoryLinks, DjangoPlaceRepository
from cherrylove.shared.infrastructure.clock import SystemClock
from cherrylove.shared.infrastructure.crypto.aes_gcm import AesGcmCipher, Kek
from cherrylove.shared.infrastructure.crypto.dek_store import DjangoDekStore
from cherrylove.shared.infrastructure.django_unit_of_work import DjangoUnitOfWork
from cherrylove.sync.application.public import change_recorder


@cache
def _cipher() -> AesGcmCipher:
    """One per process, so its cache of unwrapped data keys is reused."""
    return AesGcmCipher(DjangoDekStore(), Kek.from_base64(settings.KEK), SystemClock())


def list_places() -> ListPlaces:
    return ListPlaces(DjangoPlaceReader(_cipher()))


def get_place() -> GetPlace:
    return GetPlace(DjangoPlaceReader(_cipher()), audit_log())


def upsert_place() -> UpsertPlace:
    return UpsertPlace(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoPlaceRepository(_cipher()),
        DjangoPlaceReader(_cipher()),
        change_recorder(),
        audit_log(),
    )


def delete_place() -> DeletePlace:
    return DeletePlace(
        DjangoUnitOfWork(),
        SystemClock(),
        DjangoPlaceRepository(_cipher()),
        DjangoMemoryLinks(),
        change_recorder(),
        audit_log(),
    )
