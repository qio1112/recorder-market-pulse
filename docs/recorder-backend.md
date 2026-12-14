# Recorder Backend

## Role

`recorder-backend` is the Java 17/Spring Boot application authority. It authenticates browser users, enforces record permissions, persists relational data, manages files/email/schedules/jobs, and exposes the `/api` contract used by Vue.

For LLM work it is deliberately thin: Java performs auth and persistence handoff, while Market Pulse owns prompts, agents, tools, model selection, and structured generation.

## Source Structure

```text
src/main/java/com/yipeng/recorder/
├── config/       Spring Security, async, startup, CORS, and application config
├── controller/   browser-facing REST endpoints
├── exception/    API/domain exceptions and error mapping
├── job/          job types, handlers, definitions, result/check models
├── model/        JPA entities
├── repository/   Spring Data repositories
├── request/      incoming and internal-service request DTOs
├── response/     API and internal-service response DTOs
├── service/      domain services, schedulers, persistence, and gateways
└── utils/        enums and shared helpers
```

The former Java LLM agent and prompt implementations have been removed. Do not recreate `service.agent` or put prompt text under Java `prompt` packages.

## Controller Boundaries

- `AuthenticationController`: login, user/account, and password-reset entry points.
- `RecordController`: record CRUD, list/filter, alerts, semantic search, and related records.
- `RecFileController`: authenticated file download.
- `LabelController`: label queries.
- `StockDataController`: stock-history APIs and administrative Market Pulse operations.
- `MarketStatusController`: authenticated market history and admin Fear & Greed refresh.
- `OptionDataController`: option symbols, expiry dates, history, and maintenance proxies.
- `LlmController`: admin authorization plus thin Market Pulse delegation.
- `AdminToolsController`: job dashboard, schedules, execution history, and manual triggers.

The frontend should use these Spring endpoints only.

## Records and Qdrant Synchronization

`RecordService` owns record persistence, labels, metadata, attached files, permissions, and alert coordination. `Record.getEmbeddingString()` supplies the text indexed in Qdrant.

Record create/update/delete does not synchronously maintain vectors. `QdrantJobService` creates durable internal job executions:

- `QDRANT_RECORD_UPSERT` after create/update, including public/private changes;
- `QDRANT_RECORD_DELETE` after deletion.

`QdrantEmbeddingService` is a gateway to protected Market Pulse `/qdrant/**` endpoints. It builds DTOs and short-lived scoped tokens but contains no embedding or similarity implementation.

Browser semantic search and related-record lookup still pass through Spring Boot so normal record permissions and response DTOs remain under backend control. Market Pulse applies its Qdrant ACL filter using the token identity.

## LLM Endpoints

All routes under `/api/llm` require an admin.

- `GET /models` returns the Market Pulse catalog with availability and safe display metadata.
- `GET /settings` reads shared `llm_preference` rows in MySQL. Missing rows use the initial defaults. `PUT /settings` validates the complete service map against catalog IDs before writing in one transaction. Health checks can target `all` or one model with fallback disabled.
- `GET /usage?period=month` forwards the report request. Accepted periods are `1`, `7`, `30` and `month`.
- `POST /chat/stream` forwards the selected `model` and messages. The gateway flushes newline-delimited JSON as bytes arrive, with a 10-second connect timeout and a 240-second read timeout. Disable proxy buffering along this path.

Spring attaches the saved route to label, chat draft and news requests. The news route adds `searchProvider`, optional `supplementalModel` and `monthlyBudgetUsd` to the existing model fields. Hibernate schema update adds nullable columns to `llm_preference`. `CronService` captures the route once for the news run so groups and their retries agree. See [admin settings](scheduling-and-admin.md#llm-model-settings-and-cost).

### `POST /chat`

- Admin-only.
- Accepts messages, an optional `model` ID and compatibility fields `chatMode`/`includeRelatedRecords`.
- Calls Market Pulse `/llm/chat` through `MarketPulseApiService`.
- Returns `reply`, `toolUsages`, `provider`, and `model` unchanged.
- Missing `includeRelatedRecords` defaults to primitive `false`; do not serialize it as `null` because the Pydantic contract is non-nullable.

The backend does not decide whether Qdrant or web search is needed.

### `POST /record-labels`

- Admin-only.
- Passes title, content, and label limit to Market Pulse `/llm/record-labels`.
- Allows 10 seconds to connect and 270 seconds to read the response. Market Pulse has 250 seconds for generation, fallback and correction.
- Returns Market Pulse's normalized structured labels.
- No Java prompt, output parser, or backup label generator exists.

### `POST /chat-record`

- Admin-only and returns `202 Accepted` immediately.
- `LlmRecordPersistenceService` asynchronously requests a structured draft from Market Pulse `/llm/chat-record`.
- Java persists the returned title, summary, and labels for the authenticated user, applies the requested public flag, and queues Qdrant upsert.
- Market Pulse supplies the record body in `summary`. It contains the full visible exchange for up to three user messages and three replies, or a detailed summary for longer chats.

## Market Pulse Gateway and Service Tokens

`MarketPulseApiService` centralizes URLs, timeouts, JSON DTO mapping, and calls for:

- stock/option data and maintenance;
- protected Qdrant operations;
- chat, labels, chat-record drafts, LLM health, and stock-news summaries.

`MarketPulseAuthTokenService` creates short-lived HS256 tokens. User calls preserve user id/username/admin claims; scheduled system calls use the `system` identity. Calls use only the needed `llm`, `qdrant` or `symbols` scope.

Keep this gateway mechanical. LLM-specific retries, provider fallbacks, prompts, cleanup, tool selection, and structured-output recovery belong in Market Pulse.

## Admin Jobs

`GET /api/admin-tools/jobs/configs/{id}/symbols` reads the lists for the configured job. `PUT` on the same path saves the complete lists through Market Pulse and returns the updated file versions. This action requires admin access and creates no execution.

`POST /api/admin-tools/jobs/configs/{id}/symbols/run` requires at least one checked entry, reserves a manual execution, sends the versioned edits to Market Pulse and starts the worker after commit. Both save actions pass a conflict and its difference summary to the browser. For a run, a conflict also rolls back the queued execution. The filesystem and database are separate stores. If the database commit fails after the file save, check the latest lists and execution history before retrying.

The DB-backed job framework consists of:

- `ScheduledJobConfig`: schedule/configuration row;
- `JobExecution`: durable execution/history row;
- `BuiltInJobDefinitions` and `BuiltInJobSeeder`: code-defined built-in jobs;
- `JobSchedulerService`: poller that queues due work;
- `JobExecutionService`: lifecycle, retry, timeout, details, and failure handling;
- `JobDispatcher` and `JobHandler`: type-to-handler execution.

Status/check handlers throw `JobCheckException` when the operation ran successfully but discovered an unhealthy result. This records the execution as failed while retaining structured details for the admin UI.

Current check success rules:

- Qdrant: connection succeeds, `missingCount == 0`, and `staleCount == 0`.
- Stock freshness: Market Pulse supplies the most recent trade date; every tracked symbol must have data on that date or later. Missing/stale symbols fail the job.
- Option freshness: on a trade day, the latest successful after-close refresh must be from today, at least one option symbol must exist, and every symbol must have expiry data.

See [Scheduling and Admin Operations](./scheduling-and-admin.md) for lifecycle details.

## Market Status

`GET /api/market-status` reads daily closes for `^SPX`, `DX-Y.NYB`, `^VIX`, and `^TNX` from stock history and close observations from `fear_greed_reading`. Each series is sorted by trade date. Spring Boot fetches CNN readings through Market Pulse with file updates disabled and stores one reading per trade date and market period. The admin refresh at `POST /api/market-status/fear-greed/refresh` saves `CLOSE`. The weekday stock jobs capture `OPEN` at 10:05, `NOON` at 13:30, and `CLOSE` at 16:30 ET.

## Market-News Record Creation

`MarketNewsSummaryRecordJobHandler` and the manual creation path use `CronService`. Spring takes the manual selection or fetches the default list from Market Pulse `GET /news/symbols`, sorts and partitions ticker and topic rows in threes, and calls `POST /news/stock-summary` concurrently for the groups. Both endpoints require a system `llm` token. The separate aggregate news endpoint still accepts the default list.

The coordinator takes completed responses in arrival order and checks each group against its assignment. It writes one public record per group through `RecordService`, then requests its Qdrant upsert. Each section begins with a bold ticker or topic heading. Spring keeps the `topic:` key intact for request and retry matching. The record metadata separates `topics` from `symbols`. Records with topics receive the `NEWS_TOPIC` label. Long phrases are shortened only in the record title. Each `articles[].news_summary` paragraph has its own original URL line. When `articles[].search_sources` is present, the record lists the search engines below that article’s URL in either search mode. A symbol without stories uses its summary notice. Spring tracks `rate_limited` responses in `rateLimitedSymbols` separately from `noNewsSymbols`. Throttled symbols still belong to their original record group.

On partial failure, `JobExecutionService` carries the plan and saved IDs into the automatic retry. See [Market-news job limits](scheduling-and-admin.md#market-news-job) for timeouts and concurrency.

## User Alert Scheduler

Record alerts are separate from admin jobs:

- `AlertSchedule` stores one-time or recurring definitions tied to a record.
- `AlertExecution` stores durable email attempts.
- `ScheduleAlertService` calculates `nextRunAt`, polls due schedules, sends email, and advances/disables schedules.

All recurring clock calculations use `application.time-zone`/`APP_TIMEZONE`, currently `America/New_York`, after converting persisted instants back to that zone.

## Configuration

Important groups include:

- database/JPA and `jwt.secret`;
- `market.pulse.base-url`;
- `market.pulse.auth.secret` and `market.pulse.auth.ttl-seconds`;
- upload/log paths;
- SMTP/email;
- application timezone;
- job scheduler polling, timeout, retry, and retention values.

The catalog, API keys, LLM base URLs, prompts, output limits, SearXNG, and MCP settings do not belong in Spring application configuration.

## Where to Change Things

- Record persistence/visibility: `RecordService`, entities, repositories, and `RecordController`.
- Internal Market Pulse HTTP contract: `MarketPulseApiService` and request/response DTOs.
- Service-token claims/scopes: `MarketPulseAuthTokenService` together with Market Pulse `llm/security.py`.
- Chat-to-record persistence only: `LlmRecordPersistenceService`.
- Qdrant job lifecycle: `QdrantJobService` and Qdrant job handlers.
- Admin job semantics: the relevant `JobHandler`, definitions, and scheduler services.
- Alert semantics: `ScheduleAlertService` and alert models/repositories.

For cross-service changes, update focused Java delegation/serialization tests and the corresponding Market Pulse Pydantic/API tests.
