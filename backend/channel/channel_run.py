"""One home for a Channel Run's trigger rule, minting, dispatch, and engine hooks."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.channel.errors import ChannelDraftConflict, ChannelNotFound, ChannelNotPublished, ChannelRunNotFound
from backend.channel.models import ChannelRow, ChannelRunRow, ChannelVersionRow
from backend.admin.user_store import UserRecord, ensure_system_user, get_user_store
from backend.channel.checkpoints import LocalCheckpoints, RunCheckpoints
from backend.channel.context import channel_context, platform_context, run_context
from backend.channel.engine import RunOutcome, execute
from backend.channel.node_support import (
    InputCapture,
    bind_execution_input,
    reset_execution_input,
)
from backend.channel.nodes import list_node_types
from backend.channel.nodes.spec import EngineHooks, NodeResult
from backend.channel.references import ChannelReferenceResolver
from backend.channel.run_store import (
    ChannelRunRecord,
    PREVIEW_LIST_CAP,
    get_run_store,
    output_size,
)
from backend.channel.sandbox import SandboxSession
from backend.channel.store import get_channel_store
from backend.channel import tasks
from backend.core.time import format_instant, utc_now
from backend.core.config import get_settings
from backend.core.db import session_scope
from backend.core.runtime import channel_admission_caps
from backend.jobs.admission import (
    AdmissionTicket,
    admit_job,
    register_admission_kind,
)
from backend.jobs.store import (
    JobRecord,
    UniqueScheduledForError,
    create_queued_job,
    format_job_log_line,
    get_job_store,
    new_job_id,
)
from backend.worker.schedules import get_schedule_store

Dispatcher = Callable[[str], object]

__all__ = [
    "ScheduledMint",
    "dispatch",
    "trigger_node_id",
    "execute_channel_run",
    "execute_subchannel_graph",
    "expression_context",
    "mint_followup_run",
    "mint_inbound_run",
    "mint_on_demand_run",
    "mint_scheduled_run",
    "mint_subchannel_run",
    "schedule_context",
    "schedule_key_for",
    "set_dispatcher",
    "SYSTEM_TRIGGER_KINDS",
]


# trigger_ref on these kinds is a path, schedule id, or parent job id, not a user id.
SYSTEM_TRIGGER_KINDS = frozenset({"schedule", "retry", "error", "inbound", "subchannel"})


@dataclass(frozen=True)
class ScheduledMint:
    status: Literal["missing_channel", "already_minted", "queued"]
    job_id: str
    job: JobRecord | None
    mint_at: datetime | None


def trigger_node_id(graph: dict[str, Any]) -> str | None:
    trigger_types = {item.type_id for item in list_node_types() if item.trigger}
    triggers = [
        node for node in graph.get("nodes") or [] if node.get("type") in trigger_types
    ]
    if len(triggers) != 1:
        return None
    return str(triggers[0]["id"])


def mint_on_demand_run(
    *,
    channel_id: str,
    channel_name: str,
    target: Literal["draft", "published"],
    ignore_checkpoints: bool,
    actor_id: str,
    trigger_node_id: str,
    version: int | None,
    draft_revision: int | None,
    graph: dict[str, Any] | None,
    stop_at_node_id: str | None,
    pin_version: bool = False,
    extra_input: Mapping[str, Any] | None = None,
    trigger_input: dict[str, Any] | None = None,
) -> tuple[JobRecord, ChannelRunRecord]:
    payload: dict[str, Any] = {
        "channel_id": channel_id,
        "target": target,
        "ignore_checkpoints": ignore_checkpoints,
        "stop_at_node_id": stop_at_node_id,
    }
    if pin_version and version is not None:
        payload["pin_version"] = True
        payload["version"] = version
    if extra_input:
        payload.update(copy.deepcopy(dict(extra_input)))
    with _mint_session() as session:
        return _mint_run(
            session=session,
            channel_id=channel_id, channel_name=channel_name, target=target,
            version=version, draft_revision=draft_revision, graph=graph,
            trigger_node=trigger_node_id, ignore_checkpoints=ignore_checkpoints,
            stop_at_node_id=stop_at_node_id, payload=payload,
            trigger_kind="user", trigger_ref=actor_id, trigger_input=trigger_input,
        )


def mint_subchannel_run(
    *,
    channel_id: str,
    channel_name: str,
    version: int,
    trigger_node_id: str,
    ignore_checkpoints: bool,
    parent_job_id: str,
    root_job_id: str,
    caller_channel_id: str,
    caller_node_id: str,
    subchannel_input: Mapping[str, Any],
) -> tuple[JobRecord, ChannelRunRecord]:
    payload: dict[str, Any] = {
        "channel_id": channel_id,
        "target": "published",
        "ignore_checkpoints": ignore_checkpoints,
        "pin_version": True,
        "version": version,
        "subchannel_input": copy.deepcopy(dict(subchannel_input)),
        "caller_channel_id": caller_channel_id,
        "caller_node_id": caller_node_id,
    }
    with _mint_session() as session:
        return _mint_run(
            session=session,
            channel_id=channel_id,
            channel_name=channel_name,
            target="published",
            version=version,
            draft_revision=None,
            graph=None,
            trigger_node=trigger_node_id,
            ignore_checkpoints=ignore_checkpoints,
            stop_at_node_id=None,
            payload=payload,
            trigger_kind="subchannel",
            trigger_ref=parent_job_id,
            parent_job_id=parent_job_id,
            root_job_id=root_job_id,
        )


def _mint_run(*, channel_id, channel_name, target, version, draft_revision,
              graph, trigger_node, ignore_checkpoints, stop_at_node_id,
              payload, trigger_kind, trigger_ref,
              parent_job_id: str | None = None, root_job_id: str | None = None,
              session: Session | None, job_id: str | None = None,
              trigger_input: dict[str, Any] | None = None):
    if session is not None:
        channel = session.get(ChannelRow, channel_id, with_for_update=True)
        if channel is None:
            raise ChannelNotFound()
        if target == "draft":
            if channel.draft_revision != draft_revision or channel.draft_graph != graph:
                raise ChannelDraftConflict()
        else:
            query = select(ChannelVersionRow.number).where(ChannelVersionRow.channel_id == channel_id)
            if version is not None:
                query = query.where(ChannelVersionRow.number == version)
            version = session.scalar(query.order_by(ChannelVersionRow.number.desc()).limit(1))
            if version is None:
                raise ChannelNotPublished()
    if trigger_kind in {"retry", "error"}:
        payload, trigger_input = _followup_input(payload, trigger_kind, trigger_ref, session=session)
    job_id = job_id or new_job_id()
    record = _channel_run_record(
        job_id=job_id, channel_id=channel_id, target=target,
        version=version if target == "published" else None,
        draft_revision=draft_revision, graph=graph if target == "draft" else None,
        trigger_node_id=trigger_node, ignore_checkpoints=ignore_checkpoints,
        created_at=utc_now(), stop_at_node_id=stop_at_node_id,
        parent_job_id=parent_job_id,
        root_job_id=root_job_id, trigger_input=trigger_input,
    )
    get_run_store().insert_run(record, session=session)
    try:
        job = create_queued_job(
            job_id=job_id, kind="channel_run", input=payload, trigger_kind=trigger_kind,
            trigger_ref=trigger_ref, summary=f"channel_run {channel_name}",
            created_by=trigger_ref if trigger_kind == "user" else None, session=session,
        )
    except Exception:
        if session is None:
            get_run_store().delete_run(job_id)
        raise
    return job, record


def _followup_input(payload, trigger_kind, trigger_ref, *, session):
    parent = (
        session.get(ChannelRunRow, trigger_ref, with_for_update=True)
        if session is not None
        else get_run_store().get_run(trigger_ref)
    )
    parent_job = get_job_store().get(trigger_ref, session=session)
    if parent is None or parent_job is None or parent_job.kind != "channel_run":
        raise ChannelRunNotFound()
    if trigger_kind == "error":
        source = payload.get("error_source")
        if (not isinstance(source, dict) or source.get("job_id") != trigger_ref
                or source.get("channel_id") != parent.channel_id):
            raise ChannelRunNotFound()
        return payload, None
    if parent.channel_id != payload.get("channel_id"):
        raise ChannelRunNotFound()
    source = parent_job.input.get("error_source")
    if isinstance(source, dict):
        payload = {**payload, "error_source": source}
    return payload, parent.trigger_input


@contextmanager
def _mint_session() -> Iterator[Session | None]:
    if get_settings().store_backend == "persistent":
        with session_scope() as session:
            yield session
    else:
        yield None


def mint_followup_run(
    *,
    channel_id: str,
    channel_name: str,
    trigger_kind: Literal["retry", "error"],
    trigger_ref: str,
    trigger_node: str,
    version: int | None,
    job_input: dict[str, Any],
) -> tuple[JobRecord, ChannelRunRecord]:
    """Queue a pinned retry or an error-workflow run. The caller dispatches it."""
    with _mint_session() as session:
        return _mint_run(
            session=session,
            channel_id=channel_id, channel_name=channel_name, target="published",
            version=version, draft_revision=None, graph=None,
            trigger_node=trigger_node, ignore_checkpoints=False,
            stop_at_node_id=None, payload=job_input,
            trigger_kind=trigger_kind, trigger_ref=trigger_ref,
        )


def mint_inbound_run(
    *,
    channel_id: str,
    channel_name: str,
    path: str,
    trigger_node_id: str,
    request: dict[str, Any],
    job_id: str,
    session: Session | None,
) -> tuple[JobRecord, ChannelRunRecord]:
    """Queue one published run for an accepted inbound call. The caller dispatches it."""
    return _mint_run(
        channel_id=channel_id, channel_name=channel_name, target="published",
        version=None, draft_revision=None, graph=None,
        trigger_node=trigger_node_id, ignore_checkpoints=False,
        stop_at_node_id=None, trigger_kind="inbound", trigger_ref=path,
        trigger_input=request, session=session, job_id=job_id,
        payload={"channel_id": channel_id, "target": "published",
                 "ignore_checkpoints": False, "request": request},
    )


def mint_scheduled_run(
    *,
    schedule_id: str,
    channel_id: str | None,
    node_id: str | None,
    scheduled_for: datetime,
    is_delayed_recovery: bool,
    now: datetime,
    session: Any,
) -> ScheduledMint:
    if session is None and get_settings().store_backend == "persistent":
        with session_scope() as mint_session:
            return mint_scheduled_run(
                schedule_id=schedule_id, channel_id=channel_id, node_id=node_id,
                scheduled_for=scheduled_for, is_delayed_recovery=is_delayed_recovery,
                now=now, session=mint_session,
            )
    if not channel_id:
        return ScheduledMint("missing_channel", "", None, None)
    if session is None:
        channel_exists = get_channel_store().get(channel_id) is not None
    else:
        channel_exists = session.scalar(
            select(ChannelVersionRow.number).where(
                ChannelVersionRow.channel_id == channel_id
            ).order_by(ChannelVersionRow.number.desc()).limit(1).with_for_update()
        ) is not None
    already = False
    try:
        job = create_queued_job(
            kind="channel_run",
            input={
                "channel_id": channel_id,
                "target": "published",
                "ignore_checkpoints": False,
            },
            created_by=None,
            summary=f"channel_run {channel_id}",
            trigger_kind="schedule",
            trigger_ref=schedule_id,
            log_body=format_job_log_line(
                level="info", message="queued channel run", at=now
            ),
            scheduled_for=scheduled_for,
            is_delayed_recovery=is_delayed_recovery,
            running_timeout_sec=None,
            session=session,
            created_at=now,
        )
    except UniqueScheduledForError as exc:
        already = True
        found = get_job_store().get(exc.existing_job_id or "", session=session)
        if found is None:
            return ScheduledMint(
                "already_minted", exc.existing_job_id or "", None, None
            )
        job = found
    if not already and channel_exists:
        get_run_store().insert_run(
            _channel_run_record(
                job_id=job.id,
                channel_id=channel_id,
                target="published",
                version=None,
                draft_revision=None,
                graph=None,
                trigger_node_id=node_id or "",
                ignore_checkpoints=False,
                created_at=now,
            ),
            session=session,
        )
    return ScheduledMint(
        "already_minted" if already else "queued",
        job.id,
        job,
        job.created_at if already else now,
    )


def _channel_run_record(
    *,
    job_id: str,
    channel_id: str,
    target: str,
    version: int | None,
    draft_revision: int | None,
    graph: dict[str, Any] | None,
    trigger_node_id: str,
    ignore_checkpoints: bool,
    created_at: datetime,
    stop_at_node_id: str | None = None,
    parent_job_id: str | None = None,
    root_job_id: str | None = None,
    trigger_input: dict[str, Any] | None = None,
) -> ChannelRunRecord:
    return ChannelRunRecord(
        job_id=job_id,
        channel_id=channel_id,
        target=target,
        version=version,
        draft_revision=draft_revision,
        graph=graph,
        trigger_node_id=trigger_node_id,
        ignore_checkpoints=ignore_checkpoints,
        outcome=None,
        failed_node_id=None,
        skipped_node_ids=[],
        created_at=created_at,
        stop_at_node_id=stop_at_node_id,
        parent_job_id=parent_job_id,
        root_job_id=root_job_id,
        trigger_input=copy.deepcopy(trigger_input),
    )


def _enqueue(job_id: str) -> None:
    task: Any = tasks.run_job
    task.apply_async(args=[job_id], task_id=job_id)


_dispatcher: Dispatcher = _enqueue


def set_dispatcher(dispatcher: Dispatcher) -> Dispatcher:
    global _dispatcher
    previous = _dispatcher
    _dispatcher = dispatcher
    return previous


def _classify_channel_run(record: JobRecord) -> AdmissionTicket:
    if record.trigger_kind == "subchannel":
        return AdmissionTicket(budget_key=None)
    max_slots, reserve = channel_admission_caps(get_settings().store_backend)
    if record.trigger_kind == "inbound":
        priority = 0
        is_bulk = False
    elif record.trigger_kind == "schedule":
        priority = 2
        is_bulk = True
    else:
        priority = 1
        is_bulk = False
    return AdmissionTicket(
        budget_key="channel_run",
        priority=priority,
        is_bulk=is_bulk,
        max_slots=max_slots,
        interactive_reserve=reserve,
    )


def _deliver_channel_run(job_id: str) -> object:
    return _dispatcher(job_id)


register_admission_kind(
    "channel_run",
    classify=_classify_channel_run,
    deliver=_deliver_channel_run,
)


def dispatch(job_id: str) -> None:
    admit_job(job_id)


def schedule_key_for(channel_id: str) -> str:
    return f"channel_run:{channel_id}"


def expression_context(
    channel: Any,
    run: Any,
    started: datetime,
    actor: dict[str, str],
    trigger_kind: str | None,
) -> dict[str, Any]:
    return {
        "channel": channel_context(channel, run),
        "run": run_context(run, started, actor, trigger_kind),
        "platform": platform_context(started),
    }


def schedule_context(
    *,
    channel_id: str,
    node: Mapping[str, Any],
    trigger_kind: str | None,
    when: datetime | None,
    trigger_ref: str | None = None,
    scheduled_for: datetime | None = None,
) -> dict[str, Any]:
    row = get_schedule_store().get_by_key(schedule_key_for(channel_id))
    node_name = str(node.get("name") or "")
    if trigger_kind == "schedule":
        instant = scheduled_for or when
        schedule_id = trigger_ref
    else:
        instant = when
        schedule_id = row.id if row is not None else None
    return {
        "schedule_id": schedule_id,
        "name": row.name if row is not None else node_name,
        "scheduled_for": format_instant(instant) if instant is not None else "",
    }


def execute_channel_run(
    *,
    graph: Mapping[str, Any],
    trigger_node_id: str,
    trigger_node: Mapping[str, Any],
    run: ChannelRunRecord,
    context: dict[str, Any],
    actor: dict[str, str],
    started_at: str,
    job: JobRecord,
    timeout_sec: float | int | None,
    started: float | None,
    pinned: bool = False,
    claimed_by: str | None = None,
    subchannel_preparer: Callable[..., tuple[Any, NodeResult | None]] | None = None,
    subchannel_invoker: Callable[..., NodeResult] | None = None,
) -> RunOutcome:
    user = ensure_system_user(get_user_store())
    schedule = schedule_context(
        channel_id=run.channel_id,
        node=trigger_node,
        trigger_kind=job.trigger_kind,
        when=job.created_at,
        trigger_ref=job.trigger_ref,
        scheduled_for=job.scheduled_for,
    )
    deadline = (
        started + float(timeout_sec)
        if started is not None and timeout_sec is not None
        else None
    )
    with _sandbox_session(context) as sandbox:
        hooks = _RunHooks(
            sandbox,
            run_id=run.job_id,
            actor=actor,
            started_at=started_at,
            user=user,
            schedule=schedule,
            target=run.target,
            channel_id=run.channel_id,
            run_version=run.version,
            pinned=pinned,
            run=run,
            deadline=deadline,
            claimed_by=claimed_by,
            subchannel_preparer=subchannel_preparer,
            subchannel_invoker=subchannel_invoker,
        )
        return _execute_graph(
            graph,
            trigger_node_id,
            run.channel_id,
            hooks,
            timeout_sec=timeout_sec,
            started=started,
            stop_at_node_id=run.stop_at_node_id,
        )


def execute_subchannel_graph(
    *,
    parent_hooks: _RunHooks,
    graph: Mapping[str, Any],
    trigger_node_id: str,
    trigger_node: Mapping[str, Any],
    run: ChannelRunRecord,
    context: dict[str, Any],
    started_at: str,
    job: JobRecord,
    timeout_sec: float | int | None,
    started: float | None,
) -> RunOutcome:
    schedule = schedule_context(
        channel_id=run.channel_id,
        node=trigger_node,
        trigger_kind=job.trigger_kind,
        when=job.created_at,
        trigger_ref=job.trigger_ref,
        scheduled_for=job.scheduled_for,
    )
    deadline = (
        started + float(timeout_sec)
        if started is not None and timeout_sec is not None
        else parent_hooks.deadline
    )
    sandbox = parent_hooks._sandbox
    sandbox.push_frame(
        channel=context["channel"],
        run=context["run"],
        platform=context["platform"],
    )
    try:
        child_hooks = _RunHooks(
            sandbox,
            run_id=run.job_id,
            actor=dict(parent_hooks.actor),
            started_at=started_at,
            user=parent_hooks.user,
            schedule=schedule,
            target="published",
            channel_id=run.channel_id,
            run_version=run.version,
            pinned=True,
            run=run,
            root_job_id=parent_hooks.root_job_id,
            active_channel_ids=(*parent_hooks.active_channel_ids, run.channel_id),
            resolved_subchannel_versions=parent_hooks.resolved_subchannel_versions,
            deadline=deadline,
            claimed_by=parent_hooks.claimed_by,
            parent_hooks=parent_hooks,
            subchannel_preparer=parent_hooks.subchannel_preparer,
            subchannel_invoker=parent_hooks.subchannel_invoker,
        )
        return _execute_graph(
            graph,
            trigger_node_id,
            run.channel_id,
            child_hooks,
            timeout_sec=timeout_sec,
            started=started,
            stop_at_node_id=None,
        )
    finally:
        sandbox.pop_frame()


class _RunHooks:
    def __init__(
        self,
        sandbox: SandboxSession,
        *,
        run_id: str,
        actor: dict[str, str],
        started_at: str,
        user: UserRecord,
        schedule: dict[str, Any],
        target: str,
        channel_id: str,
        run_version: int | None,
        pinned: bool = False,
        run: Any | None = None,
        root_job_id: str | None = None,
        active_channel_ids: tuple[str, ...] | None = None,
        resolved_subchannel_versions: dict[str, int] | None = None,
        deadline: float | None = None,
        claimed_by: str | None = None,
        parent_hooks: _RunHooks | None = None,
        subchannel_preparer: Callable[..., tuple[Any, NodeResult | None]] | None = None,
        subchannel_invoker: Callable[..., NodeResult] | None = None,
    ) -> None:
        self._sandbox = sandbox
        self.run_id = run_id
        self.actor = actor
        self.started_at = started_at
        self.user = user
        self.schedule = schedule
        self.channel_id = channel_id
        self.run_target = target
        self._run_version = run_version
        self._pinned = pinned
        self._run = run
        self.trigger_input = copy.deepcopy(run.trigger_input) if run is not None else None
        self._inputs: dict[int, InputCapture] = {}
        self.run_variables: dict[str, Any] = {}
        self.ignore_checkpoints = bool(getattr(run, "ignore_checkpoints", False))
        self.checkpoints = (
            RunCheckpoints(channel_id, run) if run is not None else LocalCheckpoints()
        )
        self.root_job_id = (
            root_job_id
            or (getattr(run, "root_job_id", None) if run is not None else None)
            or run_id
        )
        self.active_channel_ids: tuple[str, ...] = active_channel_ids or (channel_id,)
        self.resolved_subchannel_versions: dict[str, int] = (
            resolved_subchannel_versions
            if resolved_subchannel_versions is not None
            else {}
        )
        self.deadline = deadline
        self.claimed_by = claimed_by
        self._parent_hooks = parent_hooks
        self.subchannel_preparer = subchannel_preparer
        self.subchannel_invoker = subchannel_invoker

    def set_return_value(self, value: Any) -> None:
        copied = copy.deepcopy(value)
        assert self._run is not None
        self._run.return_value = copied
        get_run_store().update_run(self._run)

    def prepare_subchannel_call(
        self, channel_id: str
    ) -> tuple[Any, NodeResult | None]:
        assert self.subchannel_preparer is not None
        return self.subchannel_preparer(
            parent_hooks=self,
            target_channel_id=channel_id,
        )

    def call_subchannel(
        self,
        *,
        prepared: Any,
        inputs: Mapping[str, Any],
        caller_node_id: str,
    ) -> NodeResult:
        assert self.subchannel_invoker is not None
        return self.subchannel_invoker(
            parent_hooks=self,
            prepared=prepared,
            inputs=inputs,
            caller_node_id=caller_node_id,
        )

    def evaluate(self, expression: str) -> Any:
        return self._sandbox.evaluate(expression)

    def run_code(self, source: str, timeout_sec: float) -> Any:
        return self._sandbox.run_code(source, timeout_sec)

    def on_output(self, node: Mapping[str, Any], output: Any) -> None:
        self._sandbox.put_output(
            ref=str(node.get("ref") or node["id"]),
            name=str(node.get("name") or ""),
            output=output,
        )

    def drop_outputs(self, refs: list[str]) -> None:
        self._sandbox.drop_outputs(refs)

    def cancelled(self) -> bool:
        record = get_job_store().get(self.run_id)
        if record is not None and record.status == "cancelled":
            return True
        if self._parent_hooks is not None:
            return self._parent_hooks.cancelled()
        return False

    def superseded(self) -> bool:
        if self._pinned or self.run_target != "published" or self._run_version is None:
            return False
        versions, _total = get_channel_store().list_versions(
            self.channel_id, limit=1, offset=0
        )
        if not versions:
            return False
        return versions[0].number > self._run_version

    def on_start(
        self,
        node: Mapping[str, Any],
        *,
        container_seq: int | None = None,
        round: int | None = None,
    ) -> int:
        record = get_run_store().start_execution(
            self.run_id,
            str(node["id"]),
            container_seq=container_seq,
            round=round,
        )
        return record.seq

    def open_input(self, seq: int) -> Any:
        capture = InputCapture()
        self._inputs[seq] = capture
        return bind_execution_input(capture)

    def close_input(self, token: Any) -> None:
        reset_execution_input(token)

    def on_round(self, seq: int, index: int, step: Any) -> None:
        clipped, totals = _preview_copy(step)
        get_run_store().insert_round(
            self.run_id,
            container_seq=seq,
            round=index,
            step=clipped,
            step_totals=totals,
        )

    def note_round_template(self, seq: int, index: int, path: str, entry: Any) -> None:
        get_run_store().set_round_template(
            self.run_id,
            container_seq=seq,
            round=index,
            path=path,
            entry=entry,
        )

    def on_finish(self, seq: int, node: Mapping[str, Any], result: NodeResult) -> None:
        store = get_run_store()
        record = store.get_execution(self.run_id, seq)
        captured = self._inputs.pop(seq, None)
        if record is None:
            return
        record.status = result.status
        record.finished_at = utc_now()
        record.output_bytes = output_size(result.output)
        record.error_code = result.error_code
        record.error_message = result.error_message
        record.error_detail = result.error_detail
        record.preview_only = False
        record.preview_totals = {}
        record.output = result.output
        record.query_metrics = result.query_metrics
        if captured is not None:
            record.input, record.input_totals = _clip_captured(captured.fields)
        store.finish_execution(record)


@contextmanager
def _sandbox_session(context: dict[str, Any]) -> Iterator[SandboxSession]:
    with SandboxSession() as sandbox:
        sandbox.set_context(
            channel=context["channel"],
            run=context["run"],
            platform=context["platform"],
        )
        yield sandbox


def _clip_captured(fields: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    """Clip lists inside captured field values with the output preview clipper."""
    stored: dict[str, Any] = {}
    totals: dict[str, int] = {}
    for path, entry in fields.items():
        if "value" not in entry:
            stored[path] = entry
            continue
        clipped, subtotals = _preview_copy(entry["value"])
        stored[path] = {"value": clipped}
        for sub, length in subtotals.items():
            totals[path if sub == "" else f"{path}.{sub}"] = int(length)
    return stored, totals


def _preview_copy(
    output: Any, *, cap: int = PREVIEW_LIST_CAP
) -> tuple[Any, dict[str, int]]:
    """Deep-copy ``output`` and keep the first ``cap`` elements of each list."""
    copied = copy.deepcopy(output)
    totals: dict[str, int] = {}
    _clip_lists(copied, cap, "", totals)
    return copied, totals


def _clip_lists(value: Any, cap: int, path: str, totals: dict[str, int]) -> None:
    if isinstance(value, list):
        totals[path] = len(value)
        if len(value) > cap:
            del value[cap:]
        for index, item in enumerate(value):
            child = str(index) if path == "" else f"{path}.{index}"
            _clip_lists(item, cap, child, totals)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            child = str(key) if path == "" else f"{path}.{key}"
            _clip_lists(item, cap, child, totals)


def _execute_graph(
    graph: Mapping[str, Any],
    trigger_node_id: str,
    channel_id: str,
    hooks: EngineHooks,
    *,
    timeout_sec: float | int | None,
    started: float | None,
    stop_at_node_id: str | None,
) -> RunOutcome:
    return execute(
        graph,
        trigger_node_id,
        list_node_types(),
        ChannelReferenceResolver(channel_id),
        hooks,
        timeout_sec=timeout_sec,
        started=started,
        stop_at_node_id=stop_at_node_id,
    )
