# Scheduling and Admin Operations

Read this before changing scheduled jobs, status checks, alerts, the admin dashboard, or Qdrant maintenance.

## Two Scheduling Systems

| System | Persistence | Audience | Purpose |
| --- | --- | --- | --- |
| Admin jobs | `scheduled_job_config`, `job_execution` | Admin users | System checks, market updates, Market Pulse calls, Qdrant repair, cleanup |
| Record alerts | `alert_schedule`, `alert_execution` | Record owners; admins can inspect all active alerts | User-selected email reminders |

Do not model record reminders as admin jobs or admin maintenance as record alerts.

## Admin Job Architecture

- `JobType`: stable job identifiers.
- `JobHandler`: one implementation for each job type.
- `BuiltInJobDefinitions`: code-owned default schedules/configuration.
- `BuiltInJobSeeder`: synchronizes built-ins into the database at startup.
- `JobSchedulerService`: polls due enabled schedules and creates executions.
- `JobExecutionService`: runs handlers and owns status, retries, timeouts, details, cleanup, and final failure email.
- `JobDispatcher`: routes an execution to its handler.
- `AdminJobService`/`AdminToolsController`: dashboard and manual-trigger API.
- `AdminToolsPage.vue`: browser presentation.

Built-in definitions are reset from code during startup. Change code defaults, not only database rows, when altering a long-term built-in schedule.

Executions that remain `QUEUED`/`RUNNING` beyond their configured maximum runtime become `TIMEOUT`. Retry state is durable. Failure email is sent only after retries are exhausted; status-check jobs fail visibly without sending failure email.

## Check Result Semantics

An endpoint call completing without an exception does not automatically make a check healthy. Handlers build structured details and throw `JobCheckException` when those details show an issue. `JobExecutionService` records the execution as `FAILED` while preserving the summary/details for the admin page.

### Qdrant consistency

Success requires all three conditions:

- Qdrant connection/query succeeds;
- `missingCount == 0`;
- `staleCount == 0`.

Missing ids exist in the backend but not Qdrant. Stale ids exist in Qdrant but not the backend. Recent failed internal upsert/delete executions are diagnostic details; `QDRANT_DATAFIX` repairs missing/stale vectors manually.

### Stock data freshness

The handler gets the most recent trade date from Market Pulse, then compares every tracked symbol's latest persisted trade date:

- no latest date → missing;
- latest date before the most recent trade date → stale;
- missing or stale count above zero → failed execution.

The details include `mostRecentTradeDate`, counts, tracked symbol count, and `latestTradeDates` by symbol.

### Option data freshness

On a trade day, the latest successful `STOCK_AFTER_CLOSE_REFRESH` must have completed on today's application-local date. The check also requires at least one option symbol and at least one expiry for every symbol. Any unmet condition fails the execution with structured details.

## Visible and Internal Qdrant Jobs

Record mutations create durable internal executions:

- `QDRANT_RECORD_UPSERT`;
- `QDRANT_RECORD_DELETE`.

These are hidden from normal dashboard job tables. User save/delete flows wait only for durable job creation, not vector completion.

Visible maintenance jobs are:

- `QDRANT_CONSISTENCY_CHECK` for health/drift reporting;
- `QDRANT_DATAFIX` for manual repair.

## Fear & Greed in Stock Data Jobs

The existing weekday stock schedules capture CNN's current Fear & Greed score at 10:05 ET (`OPEN`), 13:30 ET (`NOON`), and 16:30 ET (`CLOSE`). After the stock updates, the index step makes up to three attempts with a one-second delay and saves a reading only when CNN's market date matches the execution date in Eastern Time.

The existing admin stock email includes the saved score and period or the index failure. The stock execution details retain the index outcome, and an index failure leaves the completed stock updates successful. The 16:30 capture replaces the standalone 21:00 Fear & Greed schedule.

## Market-News Job

`MARKET_NEWS_SUMMARY_RECORD` is scheduled and tracked by Spring Boot, but all AI behavior belongs to Market Pulse:

- Spring calls `/news/stock-summary` with a short-lived system `llm` token.
- Market Pulse runs one SearXNG-backed LangChain agent per symbol.
- `STOCK_NEWS_MAX_CONCURRENT_AGENTS` controls concurrency and is capped at 4.
- Market Pulse returns structured summaries/article references and provider/model metadata.
- Spring groups results into public records, adds date/market/symbol labels, persists them, and queues Qdrant upserts.

There is no Java news prompt/token limit and no Yahoo-news backup summary in this active job.

## LLM and Service Health Jobs

Keep these concepts separate:

- Market Pulse health checks FastAPI reachability.
- LLM health calls Market Pulse `/llm/health` and reports provider availability/selection.
- The actual chat path additionally includes Spring request serialization, short-lived token issuance, Market Pulse validation, MCP tool loading, and agent execution.

When chat UI fails while health is green, inspect the Spring `/api/llm/chat` response and both service logs; do not assume the local model is the only possible failure point.

## Record Alert Scheduler

Supported alert types:

- `ONE_TIME`: one future timestamp, disabled after successful send.
- `RECURRING`: selected weekdays and a local clock time, advanced after each success.

`ScheduleAlertService` creates/updates next-run state, polls due alerts, records `AlertExecution`, sends mail, and applies retry timing after failure. Normal users see active schedules for their own records; admins can see all active schedules.

## Timezone Rule

The application timezone comes from `application.time-zone`/`APP_TIMEZONE` and currently defaults to `America/New_York`.

Frontend alert inputs send an ISO timestamp with offset. Persistence may reload the same instant in UTC. Before extracting hour/minute for a recurring alert, convert the stored value back to the application timezone. Instant comparison alone is sufficient for one-time alerts but not recurring clock semantics.

## Dashboard Rules

- Group multiple schedules for the same `jobType` under one job row with schedule chips.
- Separate status checks from data-update jobs.
- Render backend execution status directly, including `FAILED` checks with useful details.
- Keep internal Qdrant upsert/delete executions out of normal job tables.
- Do not turn API errors into empty healthy states.

## Where to Change Things

- Add/change a job type: `JobType`, a `JobHandler`, `BuiltInJobDefinitions`, and dashboard grouping when needed.
- Change a status success rule: the specific check handler and its focused tests.
- Change lifecycle/retry/timeout: `JobExecutionService` and scheduler configuration.
- Change dashboard presentation: `AdminToolsPage.vue`.
- Change alert timing: `ScheduleAlertService` plus alert tests and record-form inputs.
