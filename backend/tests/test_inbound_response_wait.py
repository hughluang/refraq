"""One Job owns admission, original HTTP eligibility and replay."""

import asyncio
from datetime import timedelta

import pytest

from backend.channel import inbound_dedup as events
from backend.channel import inbound_response as responses
from backend.core.time import FixedClock, set_clock, utc_now
from backend.jobs.store import (
    claim_queued,
    create_queued_job,
    get_job_store,
    mark_cancelled,
    new_job_id,
)

KEY = ("channel", "path", "event")
ANSWER = {"status": 201, "headers": {}, "body": {"name": "first"}}
SECOND = dict(ANSWER, body="second")


def _admit(seconds=5):
    job_id = new_job_id()
    now = utc_now()
    with events.transaction() as session:
        assert events.duplicate(session, KEY, now) is None
        with (
            events.prepare_owner(
                session, KEY, job_id, now, now + timedelta(hours=1), None
            ),
            responses.prepare(session, job_id, seconds),
        ):
            create_queued_job(
                job_id=job_id,
                kind="channel_run",
                trigger_kind="inbound",
                trigger_ref=KEY[1],
                input={"channel_id": KEY[0], "request": {"event_id": KEY[2]}},
            )
    return job_id


def _repeat():
    with events.transaction() as session:
        return events.duplicate(session, KEY, utc_now())


def test_answer_before_registration_survives_terminal_and_deletion():
    job = _admit()
    claim_queued(job)
    assert responses.respond(job, ANSWER)
    assert not responses.respond(job, SECOND)
    mark_cancelled(job)
    get_job_store().delete(job)
    assert asyncio.run(responses.wait(job)) == ANSWER
    assert _repeat() == ANSWER


@pytest.mark.parametrize("purged", [False, True])
def test_deadline_excludes_late_answer_even_without_a_waiter(purged):
    clock = FixedClock(utc_now())
    set_clock(clock)
    job = _admit()
    claim_queued(job)
    clock.advance(timedelta(seconds=5))
    if purged:
        clock.advance(timedelta(minutes=3))
        responses.purge_responses(utc_now())
    assert not responses.respond(job, ANSWER)
    assert not responses.respond(job, SECOND)
    assert asyncio.run(responses.wait(job)) is None
    assert _repeat() == ANSWER
    assert events.hit_count(KEY[0]) == 1


def test_disconnect_closes_only_the_original_wait():
    job = _admit()
    claim_queued(job)

    async def disconnect():
        waiting = asyncio.create_task(responses.wait(job))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting

    asyncio.run(disconnect())
    assert _repeat() == "in_flight"
    assert not responses.respond(job, ANSWER)
    assert _repeat() == ANSWER


def test_lost_wake_still_reads_committed_answer(monkeypatch):
    job = _admit(seconds=1)
    claim_queued(job)
    monkeypatch.setattr(responses, "_wake", lambda *_: None)

    async def wait():
        waiter = asyncio.create_task(responses.wait(job))
        await asyncio.sleep(0.05)
        assert responses.respond(job, ANSWER)
        return await waiter

    assert asyncio.run(wait()) == ANSWER


@pytest.mark.parametrize(
    "release", [mark_cancelled, lambda job: get_job_store().delete(job)]
)
def test_unanswered_queued_job_releases_event_without_retention(release):
    job = _admit()
    assert _repeat() == "in_flight"
    release(job)
    assert _admit() != job
    assert _repeat() == "in_flight"


def test_expired_owner_cannot_overwrite_new_event():
    clock = FixedClock(utc_now())
    set_clock(clock)
    old = _admit()
    claim_queued(old)
    clock.advance(timedelta(hours=1))
    new = _admit()
    claim_queued(new)
    assert not responses.respond(old, ANSWER)
    assert _repeat() == "in_flight"
    assert responses.respond(new, SECOND)
    assert _repeat() == SECOND
