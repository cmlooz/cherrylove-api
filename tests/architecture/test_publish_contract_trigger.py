"""The contract is released only when the OpenAPI file changes (ADR-003 §3, DEC-044, DEC-048)."""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _triggers_a_release(changed: str) -> bool:
    text = (ROOT / ".github" / "workflows" / "publish-contract.yml").read_text(encoding="utf-8")
    workflow: dict[Any, Any] = yaml.safe_load(text)
    # YAML 1.1 reads the bare key `on` as the boolean True.
    paths: list[str] = workflow[True]["push"]["paths"]
    return any(fnmatch(changed, pattern) for pattern in paths)


@pytest.mark.req("REQ-N-ARC-03")
@pytest.mark.parametrize(
    ("changed", "released"),
    [
        ("contract/openapi.v1.yaml", True),
        # Every phase edits this list without a new contract version (DEC-048).
        ("contract/pending-operations.txt", False),
    ],
)
def test_only_the_openapi_file_triggers_a_release(changed: str, released: bool) -> None:
    assert (ROOT / changed).is_file()
    assert _triggers_a_release(changed) is released
