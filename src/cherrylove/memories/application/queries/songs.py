"""The song list and one song (REQ-F-SONG-01/03, ADR-007 §6)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from cherrylove.memories.application.audit import song_viewed
from cherrylove.memories.application.ports import SongReader
from cherrylove.memories.domain.song import Song, SongId
from cherrylove.shared.application.audit_log import AuditLog
from cherrylove.shared.application.pagination import Page, PageRequest
from cherrylove.shared.domain.actor import Actor
from cherrylove.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class SongDetail:
    """A song as answered, in the list and alone: the contract requires `memory_ids` in both."""

    song: Song
    memory_ids: list[uuid.UUID]


@dataclass(frozen=True, slots=True)
class ListSongs:
    reader: SongReader

    def execute(self, actor: Actor, page: PageRequest) -> Page[SongDetail]:
        # The cursor is signed by the server, so it holds exactly what was written below.
        after = None if page.position is None else SongId(uuid.UUID(str(page.position["id"])))
        # One extra row says whether another page follows.
        found = self.reader.list_live(actor.couple_id, after, page.limit + 1)
        songs = found[: page.limit]
        linked = self.reader.memory_ids(actor.couple_id, [song.id for song in songs])
        results = [SongDetail(song, linked.get(song.id, [])) for song in songs]
        return Page(results, {"id": str(songs[-1].id)} if len(found) > page.limit else None)


@dataclass(frozen=True, slots=True)
class GetSong:
    reader: SongReader
    audit: AuditLog

    def execute(self, actor: Actor, song_id: uuid.UUID) -> SongDetail:
        song = self.reader.get(actor.couple_id, SongId(song_id))
        # A read has no 410: a tombstone is as unknown as an ID that never existed.
        if song is None or song.deleted_at is not None:
            raise NotFound
        linked = self.reader.memory_ids(actor.couple_id, [song.id])
        self.audit.record(song_viewed(actor, song))
        return SongDetail(song, linked.get(song.id, []))
