"""Insert a row under a client-chosen ID (ADR-001 §3)."""

from __future__ import annotations

import psycopg
from django.db import IntegrityError, models, transaction


def insert_unless_taken(row: models.Model, *, primary_key: str, couple_key: str | None = None) -> bool:
    """False when the ID is taken; `primary_key` is the name of the constraint.

    `couple_key` is the unique `(couple_id, id)` of a table that has one: a taken ID breaks both, and PostgreSQL
    names the one whose index is older, which a restored dump can change.
    """
    try:
        with transaction.atomic():  # savepoint: the caller's transaction survives a taken ID
            row.save(force_insert=True)
    except IntegrityError as error:
        cause = error.__cause__
        if isinstance(cause, psycopg.errors.UniqueViolation) and cause.diag.constraint_name in (
            primary_key,
            couple_key,
        ):
            return False
        raise
    return True
