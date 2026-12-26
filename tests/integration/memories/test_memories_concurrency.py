"""Memory links against the delete of their song or place, on two connections (REQ-F-SONG-07, REQ-F-SYNC-10)."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from datetime import date
from functools import partial
from typing import Any

import pytest
from django.db import connection
from django.test import Client

from cherrylove.identity.infrastructure.adapters.jwt_tokens import JwtTokenIssuer
from cherrylove.identity.infrastructure.orm import Couple, User
from cherrylove.memories import wiring
from cherrylove.memories.application.commands.upsert_memory import UpsertMemoryCommand
from cherrylove.memories.application.commands.upsert_song import UpsertSongCommand
from cherrylove.memories.domain.memory import MediaKind, MemoryMedia
from cherrylove.memories.domain.song_source import SongSource
from cherrylove.memories.infrastructure.orm import Memory as MemoryRow
from cherrylove.shared.domain.actor import Actor, Membership
from cherrylove.shared.domain.ids import CoupleId, UserId
from cherrylove.shared.infrastructure.django_unit_of_work import DjangoUnitOfWork
from cherrylove.sync.application.public import provision_sync_state
from cherrylove.sync.infrastructure.orm import SyncState
from tests.fakes.actor import InMemoryActorResolver
from tests.integration.cards.factories import make_couple, make_user
from tests.integration.memories.memories_factories import make_memory_row, make_place_row, make_song_row

pytestmark = pytest.mark.integration

TIMEOUT = 20
LINK = "https://example.com/photo.jpg"
TRACK = "track:4uLU6hMCjMI75M1A2tKUQC"


class Worker:
    """Runs `work` in a thread with its own connection; `pid` is that connection's PostgreSQL backend."""

    def __init__(self, work: Callable[[], Any]) -> None:
        self._work = work
        self._started = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.pid = 0
        self.result: Any = None
        self.error: BaseException | None = None
        self._thread.start()

    def _run(self) -> None:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                self.pid = cursor.fetchone()[0]
            self._started.set()
            self.result = self._work()
        except BaseException as error:
            self.error = error
        finally:
            self._started.set()
            connection.close()

    def wait_started(self) -> int:
        assert self._started.wait(timeout=TIMEOUT), "the thread did not start"
        return self.pid

    def join(self) -> Any:
        self._thread.join(timeout=TIMEOUT)
        assert not self._thread.is_alive(), "the thread did not finish"
        if self.error is not None:
            raise self.error
        return self.result


def wait_until_blocked(pid: int) -> None:
    """Fail unless PostgreSQL reports, before the deadline, that the backend `pid` waits for a lock."""
    deadline = time.monotonic() + TIMEOUT
    with connection.cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [pid])
            if cursor.fetchone()[0]:
                return
            time.sleep(0.02)  # the polling interval, not the wait
    pytest.fail("the second writer never blocked")


def blocked_behind(held: Callable[[], Any], waiting: Callable[[], Any]) -> Any:
    """Run `held` in an open transaction, make `waiting` block on it, commit, and return what `waiting` did."""
    done, release = threading.Event(), threading.Event()

    def hold() -> None:
        with DjangoUnitOfWork().atomic():
            held()
            done.set()
            assert release.wait(timeout=TIMEOUT), "never released"

    holder = Worker(hold)
    try:
        if not done.wait(timeout=TIMEOUT):
            release.set()
            holder.join()
            pytest.fail("the first writer did not finish its work")
        waiter = Worker(waiting)
        wait_until_blocked(waiter.wait_started())
    finally:
        release.set()
    holder.join()
    return waiter.join()


def _couple() -> tuple[Couple, User]:
    author = make_user(f"c.{uuid.uuid4().hex}@example.com")
    couple = make_couple(author)
    provision_sync_state(CoupleId(couple.id))
    return couple, author


def _actor(couple: Couple, user: User) -> Actor:
    user_id = UserId(user.id)
    return InMemoryActorResolver(Membership(user_id, CoupleId(couple.id), "es")).resolve(user_id)


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {JwtTokenIssuer().issue(UserId(user.id)).access}"}


def _put(headers: dict[str, str], memory_id: uuid.UUID, **links: str) -> Any:
    body = {"memory_date": "2026-10-31", "media_kind": "photo", "external_url": LINK, "description": "ours", **links}
    return Client().put(f"/api/v1/memories/{memory_id}", body, content_type="application/json", headers=headers)


def _put_song_links(headers: dict[str, str], song_id: uuid.UUID, memory_id: uuid.UUID) -> Any:
    # The same content as `make_song_row`, so only the links can change.
    source = {"type": "spotify", "provider_ref": TRACK}
    body = {"title": "Our song", "source": source, "memory_ids": [str(memory_id)]}
    return Client().put(f"/api/v1/songs/{song_id}", body, content_type="application/json", headers=headers)


def _last_seq(couple: Couple) -> int:
    return SyncState.objects.get(couple_id=couple.id).last_seq


def _together(barrier: threading.Barrier, work: Callable[[], Any]) -> Callable[[], Any]:
    def run() -> Any:
        barrier.wait()
        return work()

    return run


@pytest.mark.req("REQ-F-SONG-07")
@pytest.mark.django_db(transaction=True)
def test_a_link_waits_for_the_open_delete_and_is_refused() -> None:
    couple, author = _couple()
    place = make_place_row(couple, author)
    actor, headers, memory_id = _actor(couple, author), _bearer(author), uuid.uuid7()

    response = blocked_behind(
        lambda: wiring.delete_place().execute(actor, place.id),
        lambda: _put(headers, memory_id, place_id=str(place.id)),
    )

    assert response.status_code == 400
    assert response.json()["errors"] == [{"pointer": "/place_id", "code": "invalid_reference"}]
    assert not MemoryRow.objects.for_couple(CoupleId(couple.id)).filter(id=memory_id).exists()


@pytest.mark.req("REQ-F-SYNC-10")
@pytest.mark.django_db(transaction=True)
def test_a_delete_waits_for_the_open_link_and_unlinks_it() -> None:
    couple, author = _couple()
    place = make_place_row(couple, author)
    actor, headers, memory_id = _actor(couple, author), _bearer(author), uuid.uuid7()
    command = UpsertMemoryCommand(
        actor=actor,
        memory_id=memory_id,
        memory_date=date(2026, 10, 31),
        media=MemoryMedia(MediaKind.PHOTO, external_url=LINK),
        place_id=place.id,
    )

    response = blocked_behind(
        lambda: wiring.upsert_memory().execute(command),
        lambda: Client().delete(f"/api/v1/places/{place.id}", headers=headers),
    )

    assert response.status_code == 204
    row = MemoryRow.objects.for_couple(CoupleId(couple.id)).get(id=memory_id)
    assert (row.place_id, row.version) == (None, 2)


@pytest.mark.req("REQ-F-SONG-07", "REQ-F-SYNC-10")
@pytest.mark.django_db(transaction=True)
def test_crossed_links_and_deletes_never_deadlock_nor_leave_a_dead_link() -> None:
    couple, author = _couple()
    headers = _bearer(author)

    for round_number in range(50):
        field, path = ("song_id", "songs") if round_number % 2 else ("place_id", "places")
        maker = make_song_row if field == "song_id" else make_place_row
        target = maker(couple, author).id
        memory_id = uuid.uuid7()
        # Half of the rounds edit a memory that already has the link, so both writers want its row too.
        if round_number % 4 >= 2:
            song_id, place_id = (target, None) if field == "song_id" else (None, target)
            memory_id = make_memory_row(couple, author, song_id=song_id, place_id=place_id).id
        barrier = threading.Barrier(2, timeout=TIMEOUT)

        writer = Worker(_together(barrier, partial(_put, headers, memory_id, **{field: str(target)})))
        deleter = Worker(_together(barrier, partial(Client().delete, f"/api/v1/{path}/{target}", headers=headers)))

        assert writer.join().status_code in (200, 201, 400)
        assert deleter.join().status_code == 204

    live = MemoryRow.objects.for_couple(CoupleId(couple.id)).filter(deleted_at__isnull=True)
    assert not live.exclude(song_id=None, place_id=None).exists()


@pytest.mark.req("REQ-F-SONG-07", "REQ-F-SYNC-10")
@pytest.mark.django_db(transaction=True)
def test_a_move_waits_for_the_open_delete_of_the_old_song() -> None:
    couple, author = _couple()
    old, new = make_song_row(couple, author), make_song_row(couple, author)
    memory = make_memory_row(couple, author, song_id=old.id)
    actor, headers = _actor(couple, author), _bearer(author)
    before = _last_seq(couple)

    response = blocked_behind(
        lambda: wiring.delete_song().execute(actor, old.id),
        lambda: _put_song_links(headers, new.id, memory.id),
    )

    assert response.status_code == 200
    row = MemoryRow.objects.for_couple(CoupleId(couple.id)).get(id=memory.id)
    assert (row.song_id, row.version) == (new.id, 3)
    # Memory unlinked, old song, memory linked.
    assert _last_seq(couple) - before == 3


@pytest.mark.req("REQ-F-SONG-07", "REQ-F-SYNC-10")
@pytest.mark.django_db(transaction=True)
def test_a_delete_of_the_old_song_waits_for_the_open_move_and_skips_the_memory() -> None:
    couple, author = _couple()
    old, new = make_song_row(couple, author), make_song_row(couple, author)
    memory = make_memory_row(couple, author, song_id=old.id)
    actor, headers = _actor(couple, author), _bearer(author)
    command = UpsertSongCommand(
        actor=actor, song_id=new.id, title="Our song", source=SongSource.spotify(TRACK), memory_ids=[memory.id]
    )
    before = _last_seq(couple)

    response = blocked_behind(
        lambda: wiring.upsert_song().execute(command),
        lambda: Client().delete(f"/api/v1/songs/{old.id}", headers=headers),
    )

    assert response.status_code == 204
    row = MemoryRow.objects.for_couple(CoupleId(couple.id)).get(id=memory.id)
    assert (row.song_id, row.version) == (new.id, 2)
    # Memory linked, old song.
    assert _last_seq(couple) - before == 2


@pytest.mark.req("REQ-F-SYNC-03", "REQ-F-SYNC-05")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("collection", "body"),
    [
        ("memories", {"memory_date": "2026-10-31", "media_kind": "photo", "external_url": LINK}),
        ("songs", {"title": "Our song", "source": {"type": "spotify", "provider_ref": TRACK}}),
        ("places", {"name": "Our bench", "latitude": 3.4372, "longitude": -76.5413}),
    ],
    ids=["memory", "song", "place"],
)
def test_two_creates_of_the_same_new_id_end_in_one_row(collection: str, body: dict[str, object]) -> None:
    couple, author = _couple()
    url, headers = f"/api/v1/{collection}/{uuid.uuid7()}", _bearer(author)
    before = _last_seq(couple)
    first: list[Any] = []

    def put() -> Any:
        return Client().put(url, body, content_type="application/json", headers=headers)

    second = blocked_behind(lambda: first.append(put()), put)

    assert (first[0].status_code, second.status_code) == (201, 200)
    assert second.json() == first[0].json()
    assert _last_seq(couple) - before == 1
