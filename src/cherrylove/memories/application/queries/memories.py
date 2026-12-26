"""The gallery and one memory (REQ-F-MEM-01/07, ADR-005 §4)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from cherrylove.memories.application.audit import memory_viewed
from cherrylove.memories.application.ports import MemoryReader
from cherrylove.memories.domain.memory import Memory, MemoryId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.pagination import Page, PageRequest, Position
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import NotFound


def _position(memory: Memory) -> Position:
    return {"memory_date": memory.memory_date.isoformat(), "id": str(memory.id)}


def _key(position: Position) -> tuple[date, MemoryId]:
    # The cursor is signed by the server, so it holds exactly what `_position` wrote.
    return date.fromisoformat(str(position["memory_date"])), MemoryId(uuid.UUID(str(position["id"])))


@dataclass(frozen=True, slots=True)
class ListMemories:
    reader: MemoryReader

    def execute(self, actor: Actor, page: PageRequest) -> Page[Memory]:
        after = None if page.position is None else _key(page.position)
        # One extra row says whether another page follows.
        found = self.reader.list_live(actor.couple_id, after, page.limit + 1)
        results = found[: page.limit]
        return Page(results, _position(results[-1]) if len(found) > page.limit else None)


@dataclass(frozen=True, slots=True)
class GetMemory:
    reader: MemoryReader
    audit: AuditLog

    def execute(self, actor: Actor, memory_id: uuid.UUID) -> Memory:
        memory = self.reader.get(actor.couple_id, MemoryId(memory_id))
        # A read has no 410: a tombstone is as unknown as an ID that never existed.
        if memory is None or memory.deleted_at is not None:
            raise NotFound
        self.audit.record(memory_viewed(actor, memory))
        return memory
