# refraq API Contracts: Channel Monitoring

## 1. Scope

Read-only Channel Monitoring for a caller with `channel:read`. No session is `401` `AUTH_UNAUTHENTICATED`. Missing `channel:read` is `403` `AUTH_FORBIDDEN`.

The Console module `channel-monitoring` in Monitoring & jobs (`operations`) uses `/console/monitoring/channels` and `/console/monitoring/channels/:id` for its list and detail pages. The HTTP reads are `GET /channels/monitoring` and `GET /channels/monitoring/{channel_id}`.

`window` is `24h` (default), `7d`, or `30d`. Any other value is `422` `REQUEST_INVALID`.

## 2. `GET /channels/monitoring`

Query parameters:

| Name | Meaning |
| --- | --- |
| `window` | History totals, trend, and the per-row window column. Not overall status |
| `domain_id` | That Business Domain and its subdomains. An unknown domain is an empty list |
| `tag` | Channels carrying that tag |
| `q` | Case-insensitive name match |
| `status` | `healthy`, `attention`, `unhealthy`, or `unknown` |
| `pillar` | `runs`, `cadence`, `checkpoint`, or `admission`. Keeps channels whose pillar is `attention` or `unhealthy` |
| `had_failures` | When true, keeps channels with a terminal published failure in `window` |
| `query_filter` | Optional `slow` or `spill` for at least one slow query or positive measured temporary writes |
| `query_sort` | Optional `duration` or `spill` for descending total SQL time or measured temporary writes. Missing data sorts last. Ties keep health order |
| `limit` | Page size, 1 to 200, default 50 |
| `offset` | Default 0 |

`200` returns `generated_at`, `window`, `posture`, `pillars`, `totals`, `trend`, `items`, and `total`. `posture` counts the channels matching `domain_id`, `tag`, and `q` before `status`, `pillar`, and `had_failures`. `items` is the page after those filters and the urgency sort in `docs/business-channel-monitoring.md`.

Each item includes `channel_id`, `name`, `domain_id`, `active`, `trigger_type`, `draft_ahead`, `overall_status`, `primary_pillar`, `primary_reason_code`, `issue_since`, `primary_evidence_href`, `running`, `queued`, `next_run_at`, `last_success_at`, `unconsumed`, `success_rate`, `p95_ms`, `retried`, `failed`, `succeeded`, and `runs_unhealthy`.

`totals.success_rate` is succeeded / (succeeded + failed) for root published runs in the window, or null when that denominator is 0. `subchannel` and `error` runs are not in `totals` or `trend`.

Each item includes `write_quality` for the selected window under `docs/business-channel-monitoring.md` §5.1.

| Field | Meaning |
| --- | --- |
| `version` | Current published version number, or null |
| `runs` | Number of qualifying retained run facts |
| `updated`, `unchanged`, `matched` | Updated and unchanged rows and their sum |
| `update_ratio` | Updated divided by matched, or null without matched rows |
| `full_update_streak` | Consecutive qualifying runs ending at the latest qualifying run with every match updated |

Both responses include `query_since`, the later of the window start and the run fact retention boundary. Each item and detail has a `query_performance` object over retained published run facts under §5.2. Filters and sorting apply before pagination and leave fleet totals unchanged.

| Field | Value |
| --- | --- |
| `query_count`, `slow_query_count` | Timed attempts and attempts taking at least 5,000 ms |
| `query_duration_ms`, `max_query_duration_ms` | Sum and maximum driver time in milliseconds |
| `rows_returned` | Total rows fetched |
| `measured_count` | Attempts with complete temporary I/O counters |
| `temp_read_bytes`, `temp_written_bytes` | Totals for measured attempts only, both null if none were measured |

When `query_count` is zero the client shows no measurements. Detail adds `query_nodes` grouped by `node_id` and executed `version`, ordered by temporary writes then duration, and `query_runs` for the ten latest retained facts with queries. Each entry carries the same counters. Run entries add `job_id`, `version`, `finished_at` and `evidence_href` (null after run removal). An unknown version stays null.

## 3. `GET /channels/monitoring/{channel_id}`

Same `window` query. An unknown channel is `404` `CHANNEL_NOT_FOUND`.

`200` is the item fields plus `pillars`, `draft_runs`, `rows_written`, `trend`, `errors`, `failed_nodes`, `inbound`, `entities`, and `checkpoints`.

`pillars` has one reading for `runs`, `cadence`, `checkpoint`, and `admission`. Each reading has `status`, `reason_code`, `issue_since`, `evidence_href`, and `detail`.

When the Checkpoint pillar identifies a stream, `checkpoints` contains the selected stream's `detail`, including its `node_id` and resolved `entity_id`. The list and detail report `unconsumed` for that same stream (`docs/business-channel-monitoring.md` §6). When all readers on an active published channel use templates and none has a durable stream, the pillar returns `unknown` with `NO_CHECKPOINT_STREAM`, `detail` is empty, `checkpoints` is `[]`, and `unconsumed` is null.

`errors` merges facts still in the window with `error_counts` on sealed hours. `failed_nodes` counts only facts that have not been purged. `draft_runs` is not part of `success_rate`.

`write_trend` lists qualifying buckets by ascending `bucket_start` (hour for `24h`, day otherwise). `write_runs` lists up to five recent qualifying runs by descending `finished_at` and `job_id`, with `evidence_href` null after the run detail expires. Both arrays include `updated`, `unchanged`, `matched` and `update_ratio` on each item. Both are empty when no runs qualify.

`entities` lists published entity references the caller can open in Entity Monitoring. Each entry has `entity_id`, `role`, `name`, and `status`. A caller who cannot open an entity does not receive that entity's name.

## 4. Related fields

`ChannelOut.persistently_failing` is `channels.runs_unhealthy`. `GET /channels?health=failing` filters on that column. The previous `GET /channels/health` and `GET /channels/{channel_id}/health` routes are removed.
