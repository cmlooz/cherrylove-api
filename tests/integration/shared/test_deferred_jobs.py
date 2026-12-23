"""The database task backend honours run_after with a real db_worker (IMPL-API-001 F1.16, ADR-013 §2).

ADR-013 relies on deferred execution for retries with backoff and says it is "verified in plan F". If this
test fails, stop: open an OQ and use the plan's fallback (`next_attempt_at` in shared_job_execution,
re-enqueued by the scheduler).
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.db import connections
from django_tasks_db.models import DBTaskResult

from cherrylove.shared.application.job_queue import QueueName
from cherrylove.shared.infrastructure.django_job_queue import DjangoJobQueue
from cherrylove.shared.infrastructure.orm import JobExecution

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
# `--batch` drains the whole queue, and transaction tests leave their jobs in `default`: use the other one.
QUEUE: QueueName = "media"
# Far ahead on purpose: a slow worker start must never reach it.
DEFER = timedelta(hours=1)


def _run_worker_batch() -> None:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings.test",
        "DB_NAME": str(connections["default"].settings_dict["NAME"]),
    }
    subprocess.run(
        [sys.executable, "manage.py", "db_worker", "--batch", "--no-startup-delay", "--queue-name", QUEUE],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        timeout=60,
    )


def _succeeded(key: str) -> bool:
    return JobExecution.objects.filter(idempotency_key=key, status="succeeded").exists()


def _make_due(key: str) -> None:
    due = datetime.now(tz=UTC) - timedelta(seconds=1)
    assert DBTaskResult.objects.filter(args_kwargs__args__2=key).update(run_after=due) == 1


@pytest.mark.req("REQ-N-ARC-01")
@pytest.mark.django_db(transaction=True)
def test_a_deferred_job_waits_for_run_after_then_runs() -> None:
    queue = DjangoJobQueue()
    now_key, later_key = f"test:now:{uuid.uuid4().hex}", f"test:later:{uuid.uuid4().hex}"
    queue.enqueue("test.probe.noop", {}, idempotency_key=now_key, queue=QUEUE)
    queue.enqueue("test.probe.noop", {}, idempotency_key=later_key, queue=QUEUE, run_after=datetime.now(tz=UTC) + DEFER)

    _run_worker_batch()
    assert _succeeded(now_key), "control: an immediate job runs in the first batch"
    assert not _succeeded(later_key), "a job with run_after in the future must not be picked yet"

    _make_due(later_key)
    _run_worker_batch()
    assert _succeeded(later_key)
