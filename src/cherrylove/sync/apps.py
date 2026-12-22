from __future__ import annotations

from django.apps import AppConfig


class SyncConfig(AppConfig):
    name = "cherrylove.sync"
    label = "sync"

    def ready(self) -> None:
        # Composition root: other modules reach sync only through application.public (ADR-001 §3).
        from cherrylove.sync.application.public import (  # noqa: PLC0415
            register_change_recorder,
            register_sync_state_provisioner,
            register_sync_state_reader,
        )
        from cherrylove.sync.infrastructure.change_recorder import PostgresChangeRecorder  # noqa: PLC0415
        from cherrylove.sync.infrastructure.provisioning import DjangoSyncStateProvisioner  # noqa: PLC0415
        from cherrylove.sync.infrastructure.queries import DjangoSyncStateReader  # noqa: PLC0415

        register_sync_state_provisioner(DjangoSyncStateProvisioner())
        register_change_recorder(PostgresChangeRecorder())
        register_sync_state_reader(DjangoSyncStateReader())
