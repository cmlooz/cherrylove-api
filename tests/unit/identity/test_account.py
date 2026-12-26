"""Account use cases with fakes (IMPL-API-001 F2.16; REQ-F-ACC-02/03/04, REQ-F-HOME-01, DEC-025, DEC-051)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import pytest

from cherrylove.identity.application.commands.account import (
    ChangePassword,
    ProfileBefore,
    ProfileChanges,
    UpdateMe,
)
from cherrylove.identity.application.queries.profile import CoupleRow, GetCoupleHeader, PersonSummary
from cherrylove.identity.domain.couple import days_together
from cherrylove.shared.domain.actor import Actor, ActorResolver, Membership
from cherrylove.shared.domain.errors import FieldError
from cherrylove.shared.domain.ids import CoupleId, UserId
from tests.fakes.audit_log import InMemoryAuditLog
from tests.fakes.clock import FixedClock
from tests.fakes.unit_of_work import InMemoryUnitOfWork

USER, COUPLE = UserId(uuid.uuid7()), CoupleId(uuid.uuid7())


class _Resolver(ActorResolver):
    def _membership_for(self, user_id: UserId) -> Membership:
        return Membership(user_id, COUPLE, "es")


ACTOR: Actor = _Resolver().resolve(USER)


@dataclass
class FakeProfiles:
    before: ProfileBefore = field(default_factory=lambda: ProfileBefore("Camila", "es", None))
    saved: list[tuple[str, str, uuid.UUID | None]] = field(default_factory=list)

    def lock(self, user_id: UserId) -> ProfileBefore:
        return self.before

    def save(self, user_id: UserId, name: str, language: str, avatar_media_id: uuid.UUID | None) -> None:
        self.saved.append((name, language, avatar_media_id))


@dataclass
class FakeForget:
    forgotten: list[UserId] = field(default_factory=list)

    def forget(self, user_id: UserId) -> None:
        self.forgotten.append(user_id)


@dataclass
class FakeAvatars:
    refuses: bool = False
    calls: list[tuple[str, uuid.UUID]] = field(default_factory=list)

    def attach(self, actor: Actor, media_id: uuid.UUID) -> None:
        self.calls.append(("attach", media_id))
        if self.refuses:
            raise FieldError("/avatar_media_id", "invalid_media")

    def detach(self, actor: Actor, media_id: uuid.UUID) -> None:
        self.calls.append(("detach", media_id))


def _update(avatars: FakeAvatars | None = None) -> tuple[UpdateMe, FakeProfiles, FakeForget, InMemoryAuditLog]:
    profiles, actors, audit = FakeProfiles(), FakeForget(), InMemoryAuditLog()
    use_case = UpdateMe(InMemoryUnitOfWork(), profiles, avatars or FakeAvatars(), actors, audit)
    return use_case, profiles, actors, audit


@pytest.mark.req("REQ-F-ACC-04")
def test_a_language_change_is_saved_audited_and_drops_the_cached_actor() -> None:
    use_case, profiles, actors, audit = _update()
    use_case.execute(ACTOR, ProfileChanges(name="Cami", language="en"))
    assert profiles.saved == [("Cami", "en", None)]
    assert actors.forgotten == [USER]
    [event] = audit.events
    assert event.changes == {"name": {"changed": True}, "language": {"from": "es", "to": "en"}}
    assert "Cami" not in repr(event.changes), "personal data stays out of the audit"


@pytest.mark.req("REQ-F-ACC-02")
def test_nothing_changed_writes_nothing() -> None:
    use_case, profiles, actors, audit = _update()
    use_case.execute(ACTOR, ProfileChanges(name="Camila"))
    assert (profiles.saved, actors.forgotten, audit.events) == ([], [], [])


OLD_AVATAR, NEW_AVATAR = uuid.uuid7(), uuid.uuid7()


@pytest.mark.req("REQ-F-ACC-01")
@pytest.mark.parametrize(
    ("current", "requested", "calls"),
    [
        (None, NEW_AVATAR, [("attach", NEW_AVATAR)]),
        (OLD_AVATAR, NEW_AVATAR, [("attach", NEW_AVATAR), ("detach", OLD_AVATAR)]),
        (OLD_AVATAR, None, [("detach", OLD_AVATAR)]),
    ],
    ids=["first", "replacement", "removal"],
)
def test_an_avatar_change_attaches_before_detaching(
    current: uuid.UUID | None, requested: uuid.UUID | None, calls: list[tuple[str, uuid.UUID]]
) -> None:
    avatars = FakeAvatars()
    use_case, profiles, _, audit = _update(avatars)
    profiles.before = ProfileBefore("Camila", "es", current)
    use_case.execute(ACTOR, ProfileChanges(avatar_media_id=requested))
    assert avatars.calls == calls
    assert profiles.saved == [("Camila", "es", requested)]
    [event] = audit.events
    assert (event.action, event.changes) == ("account.updated", {"avatar_media_id": {"changed": True}})


@pytest.mark.req("REQ-F-ACC-01")
@pytest.mark.parametrize(
    ("current", "changes"),
    [
        (OLD_AVATAR, ProfileChanges(avatar_media_id=OLD_AVATAR)),
        (None, ProfileChanges(avatar_media_id=None)),
        (OLD_AVATAR, ProfileChanges()),
    ],
    ids=["same id", "null with none", "absent"],
)
def test_an_untouched_avatar_calls_no_media_and_writes_nothing(
    current: uuid.UUID | None, changes: ProfileChanges
) -> None:
    avatars = FakeAvatars()
    use_case, profiles, _, audit = _update(avatars)
    profiles.before = ProfileBefore("Camila", "es", current)
    use_case.execute(ACTOR, changes)
    assert (avatars.calls, profiles.saved, audit.events) == ([], [], [])


@pytest.mark.req("REQ-F-ACC-01")
def test_an_absent_avatar_is_kept_when_the_name_changes() -> None:
    avatars = FakeAvatars()
    use_case, profiles, _, _ = _update(avatars)
    profiles.before = ProfileBefore("Camila", "es", OLD_AVATAR)
    use_case.execute(ACTOR, ProfileChanges(name="Cami"))
    assert (avatars.calls, profiles.saved) == ([], [("Cami", "es", OLD_AVATAR)])


@pytest.mark.req("REQ-F-ACC-01")
def test_a_refused_avatar_saves_nothing_and_keeps_the_old_one() -> None:
    avatars = FakeAvatars(refuses=True)
    use_case, profiles, _, audit = _update(avatars)
    profiles.before = ProfileBefore("Camila", "es", OLD_AVATAR)
    with pytest.raises(FieldError):
        use_case.execute(ACTOR, ProfileChanges(name="Cami", avatar_media_id=NEW_AVATAR))
    assert avatars.calls == [("attach", NEW_AVATAR)]
    assert (profiles.saved, audit.events) == ([], [])


@dataclass
class FakePasswords:
    current: str = "correct horse battery"
    set_to: list[str] = field(default_factory=list)

    def matches(self, user_id: UserId, password: str) -> bool:
        return password == self.current

    def set(self, user_id: UserId, password: str) -> None:
        self.set_to.append(password)


@dataclass
class FakeSessions:
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def revoke_all(self, user_id: UserId) -> int:
        self.calls.append(("all", None))
        return 3

    def revoke_others(self, user_id: UserId, keep_session: str) -> int:
        self.calls.append(("others", keep_session))
        return 2


def _change() -> tuple[ChangePassword, FakePasswords, FakeSessions, InMemoryAuditLog]:
    passwords, sessions, audit = FakePasswords(), FakeSessions(), InMemoryAuditLog()
    return ChangePassword(InMemoryUnitOfWork(), passwords, sessions, audit), passwords, sessions, audit  # type: ignore[arg-type]


@pytest.mark.req("REQ-F-ACC-03")
def test_changing_the_password_keeps_the_current_session_only() -> None:
    use_case, passwords, sessions, audit = _change()
    use_case.execute(ACTOR, "sid-1", "correct horse battery", "a new long passphrase")
    assert (passwords.set_to, sessions.calls) == (["a new long passphrase"], [("others", "sid-1")])
    assert audit.events[0].changes["revoked_sessions"] == {"from": None, "to": 2}


@pytest.mark.req("REQ-F-ACC-03")
def test_a_token_without_sid_revokes_every_session() -> None:
    use_case, _, sessions, _ = _change()
    use_case.execute(ACTOR, None, "correct horse battery", "a new long passphrase")
    assert sessions.calls == [("all", None)]


@pytest.mark.req("REQ-F-ACC-03")
def test_a_wrong_current_password_changes_nothing() -> None:
    use_case, passwords, sessions, audit = _change()
    with pytest.raises(FieldError) as error:
        use_case.execute(ACTOR, "sid-1", "not it", "a new long passphrase")
    assert (error.value.pointer, error.value.field_code) == ("/current_password", "incorrect_password")
    assert (passwords.set_to, sessions.calls, audit.events) == ([], [], [])


@pytest.mark.req("REQ-F-HOME-01")
def test_days_together_counts_civil_days_and_is_none_without_a_start() -> None:
    assert days_together(date(2023, 2, 14), date(2026, 11, 18)) == 1373
    assert days_together(None, date(2026, 11, 18)) is None


@dataclass
class FakeProfileQuery:
    row: CoupleRow

    def me(self, couple_id: CoupleId, user_id: UserId) -> Any:
        raise NotImplementedError

    def couple(self, couple_id: CoupleId) -> CoupleRow:
        return self.row


@pytest.mark.req("REQ-F-HOME-01")
def test_the_header_counts_days_in_the_couple_time_zone() -> None:
    # 03:00 UTC on 19 Nov is still 18 Nov in Bogota (UTC-5): one day less than a UTC count.
    clock = FixedClock(datetime(2026, 11, 19, 3, 0, tzinfo=UTC))
    row = CoupleRow(COUPLE.value, (PersonSummary(USER.value, "Camila", None),), date(2026, 11, 17), "America/Bogota", 1)
    header = GetCoupleHeader(FakeProfileQuery(row), clock).execute(ACTOR)
    assert header.days_together == 1
