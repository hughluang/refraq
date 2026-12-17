# refraq Business Rules: Channel Monitoring

## 1. Purpose

Channel Monitoring is the read-only view of whether a **Data Channel** needs a person now. It does not change `active`, and it does not call a **Webhook**, send mail, or send an HTTP request.

The Monitoring & jobs workspace (`operations`) in Governance & operations (`governance-operations`) places `channel-monitoring` after `entity-monitoring`. The list is `/console/monitoring/channels` and detail is `/console/monitoring/channels/:id`. Both require `channel:read`.

## 2. One assessment

`backend.channel.monitoring` is the only assessment. HTTP, the home widgets, and home signals call `assess_fleet`, `assess_channel`, or `collect_channel_monitoring_signals`. `evaluate_runs_unhealthy` is the same Runs rule the settlement path stores on `channels.runs_unhealthy`. Within a process, `assess_fleet` (when `now` is omitted) and `collect_channel_monitoring_signals` share a 15-second single-flight evaluation cache, so fleet assessments may be up to 15 seconds stale (`generated_at` reports the evaluation instant).

Each pillar is `healthy`, `attention`, `unhealthy`, or `unknown`. Overall status is the worst status other than `unknown`. When every pillar is `unknown`, overall status is `unknown`.

## 3. Pillars

| Pillar | Applies when | Unhealthy | Attention |
| --- | --- | --- | --- |
| Runs | The channel has a published version | `PERSISTENT_FAILURE` when the open terminal streak is unlikely on this channel's own 30-day baseline, or it already covers a full day of that channel's cadence | `RETRY_PENDING`, `LATEST_RUN_FAILED`, `RECENT_FLAPPING` |
| Cadence | The published trigger is `trigger.scheduled` and the channel is active | `CADENCE_SEVERELY_OVERDUE` | `SCHEDULE_OVERDUE`, `CADENCE_DELAYED` |
| Checkpoint | The published graph has `read.changes` or `volume.changes_dataset` and the channel is active | `CHANGE_LOG_OFF`, `CHECKPOINT_BEHIND_PURGE` | `CHECKPOINT_STALLED` |
| Admission | A root run is queued, inbound traffic exists, or `concurrency` is `forbid` | `QUEUE_STARVED`, `HIGH_INBOUND_REJECT_RATE`, `INBOUND_CAPACITY_BUSY` | `RUNS_QUEUED`, `INBOUND_REJECTIONS_OBSERVED`, `HIGH_SKIP_RATE` |

A pillar that does not apply stays `unknown` (`NEVER_PUBLISHED`, `CHANNEL_INACTIVE`, `NO_PUBLISHED_RUNS`, `NOT_SCHEDULED`, `NO_CHECKPOINT_NODE`, `NO_CHECKPOINT_STREAM`, `NO_ADMISSION_ACTIVITY`, `CHANGE_LOG_UNREACHABLE`) and does not worsen overall status.

## 4. Comparisons

Rates use a Jeffreys baseline `(failures + 0.5) / (total + 1)` and Wilson intervals. Attention uses `z = 1.96`. Unhealthy rate separation uses `z = 3`. A duration scale is the channel's own p95 plus one scheduler beat. A missing duration history uses the channel's own cadence, or the beat when the channel has neither.

`runs_unhealthy` is true when the Runs pillar is `PERSISTENT_FAILURE`. Settlement writes it in the same step that writes `failure_streak`. A published success clears both. `GET /channels?health=failing`, `ChannelOut.persistently_failing`, and the Domain topology read the column.

Draft runs are stored with `target = draft`. They do not enter the success rate or the Runs pillar. A failed run that will still mint a retry counts as `retried`, not `failed`. Terminal success rate is succeeded / (succeeded + failed).

Fleet throughput, the fleet trend, and the fleet success rate count root runs only. `trigger_kind` `subchannel` and `error` stay on the channel's own row and stay out of those fleet totals.

## 5. Ordering and windows

The fleet is assessed, then sorted, then paged. The order is `unhealthy`, `attention`, running or queued, `healthy`, `unknown`. Inside a group, the earliest `issue_since` comes first, then `channel_id`.

`window` (`24h`, `7d`, `30d`) changes the history totals, the trend, and the per-row window column. It does not change overall status. `had_failures` lists channels whose selected window contains a terminal published failure. It does not change overall status.

`issue_since` for an open failure streak is the earliest finish time among the streak's terminal failures still held as facts.

### 5.1 Scheduled Writes

The list and detail show write diagnostics for the current published version in the selected window. The terminal fact stores the version that executed. Only retained, successful scheduled runs with known matching version and at least one matched row qualify. Draft, manual, retry, skipped, failed and cancelled runs are excluded. A fact with an unknown version stays unattributed. Hourly rollups cannot establish which version ran.

For each qualifying run, matched rows are updated plus unchanged rows across all successful Entity write node executions, including repeated rounds. Inserted, deleted and unmatched rows do not enter the ratio. The rate for a window or bucket is total updated divided by total matched. The full update streak counts the latest consecutive qualifying runs in the window where every matched row was updated. It ends at a qualifying run with at least one unchanged row. A high rate can reflect genuine changes. These diagnostics leave the pillars, ordering, alerts and write behavior unchanged.

### 5.2 Dataset Query performance

The list and detail include timed attempts of Entity database Dataset Query nodes in terminal published runs. This includes failed attempts, retries and all container rounds. Source queries, drafts and nodes that failed before submitting a query have no measurements. Detail separates versions by the version that ran. These measurements do not change health, alerts or the default ordering.

One server cursor counts as one query. Query time adds driver execution and fetch time, excluding input staging, connection acquisition and result storage. Five seconds or more counts as slow. The platform matches the generated cursor name, database, role, fetch count and row count to the top-level PostgreSQL FETCH statistics after the stream finishes. Nested statements can include the same work and are excluded. Temporary bytes count block I/O. Repeated writes to a file can exceed its size.

An incomplete stream, unavailable statistics, a timeout or a mismatched entry leaves temporary I/O unknown. A measured zero means that the query used no temporary blocks. Totals with partial coverage include only measured attempts. Collection failures do not fail a query. The measurements store no SQL text, bound values or result data.

The terminal observer retains one summary per Job and node alongside the run fact. The fact retention parameter bounds the window even when hourly run history covers a longer period. Runs before instrumentation have no query data. Discarding run details removes the evidence link and preserves the fact until its regular expiry.

## 6. Change log and entities

The **Checkpoint** pillar uses the incremental readers in the published graph. A fixed `entity_id` identifies one stream even before its first advance. For a template, the monitor checks every durable stream for that channel and node. Drafts and earlier published versions share those cursors (`docs/business-data-channel.md` §6.1). If readers exist but none has an identifiable stream, the pillar is `unknown` with `NO_CHECKPOINT_STREAM` and raises no home signal.

One `inspect_change_logs` call checks all identified streams. If that call fails, the Checkpoint pillar is `unknown` with `CHANGE_LOG_UNREACHABLE` and the channel request still succeeds. For a template, a stream with unread commits is stalled when the time since its own last advance exceeds the duration scale in §4. A successful run may have read a different stream. The worst stream determines the pillar reading and the number of unconsumed commits. Ties follow published node order, then ascending entity id.

Detail may list Business Entities the caller can already open in Entity Monitoring, with that module's status. Channel Monitoring does not recompute entity freshness, volume, or write quality.

For a linked write target the operator can request changed field counts from the Entity Change Log. The Entity read checks apply independently. The sample covers the latest visible page for the Entity across writers and is independent of the Channel version and monitoring window. It never returns row values.

## 7. Home

The Channels overview badge is `degraded` when any visible channel is `unhealthy`, `attention` when any is `attention`, `running` when any root run is running or queued, and absent otherwise. A failure that has already recovered does not keep the badge. Home signals use the pillar `reason_code` as `SignalItem.code`.
