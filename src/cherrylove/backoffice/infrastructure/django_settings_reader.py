from __future__ import annotations

from collections.abc import Mapping, Sequence

from cherrylove.backoffice.infrastructure.orm import BackofficeSetting


class DjangoSettingsReader:
    def read(self, keys: Sequence[str]) -> Mapping[str, object]:
        return dict(BackofficeSetting.objects.filter(key__in=keys).values_list("key", "value"))
