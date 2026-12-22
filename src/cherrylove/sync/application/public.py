"""Sync facade for other modules (ADR-001 §3): the only door into `sync`.

The sync app registers its adapters at startup (`SyncConfig.ready`), so callers never import sync
infrastructure and this layer never imports it either.
"""

from __future__ import annotations

from typing import Protocol

from cherrylove.shared.application.change_recorder import ChangeRecorder
from cherrylove.shared.domain.ids import CoupleId


class SyncStateProvisioner(Protocol):
    def provision(self, couple_id: CoupleId) -> None: ...


class SyncStateReader(Protocol):
    def last_seq(self, couple_id: CoupleId) -> int: ...


_provisioner: SyncStateProvisioner | None = None
_change_recorder: ChangeRecorder | None = None
_state_reader: SyncStateReader | None = None


def register_sync_state_reader(reader: SyncStateReader) -> None:
    global _state_reader  # noqa: PLW0603 - composition-root hook, set once at startup
    _state_reader = reader


def last_seq(couple_id: CoupleId) -> int:
    """The couple's current sync seq: any change bumps it, so cache keys embed it (ADR-011 §1)."""
    if _state_reader is None:
        raise RuntimeError("the sync app is not ready: no SyncStateReader registered")
    return _state_reader.last_seq(couple_id)


def register_change_recorder(recorder: ChangeRecorder) -> None:
    global _change_recorder  # noqa: PLW0603 - composition-root hook, set once at startup
    _change_recorder = recorder


def change_recorder() -> ChangeRecorder:
    if _change_recorder is None:
        raise RuntimeError("the sync app is not ready: no ChangeRecorder registered")
    return _change_recorder


def register_sync_state_provisioner(provisioner: SyncStateProvisioner) -> None:
    global _provisioner  # noqa: PLW0603 - composition-root hook, set once at startup
    _provisioner = provisioner


def provision_sync_state(couple_id: CoupleId) -> None:
    """Create the couple's sync_state row (seq 0); call it inside the create-couple transaction (F2.5)."""
    if _provisioner is None:
        raise RuntimeError("the sync app is not ready: no SyncStateProvisioner registered")
    _provisioner.provision(couple_id)
