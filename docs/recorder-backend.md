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

Base path: `/api/llm`.

### `POST /chat`

- Admin-only.
- Accepts messages and compatibility fields `chatMode`/`includeRelatedRecords`.
- Calls Market Pulse `/llm/chat` through `MarketPulseApiService`.
- Returns `reply`, `toolUsages`, `provider`, and `model` unchanged.
- Missing `includeRelatedRecords` defaults to primitive `false`; do not serialize it as `null` because the Pydantic contract is non-nullable.

The backend does not decide whether Qdrant or web search is needed.

### `POST /record-labels`

- Admin-only.
- Passes title, content, and label limit to Market Pulse `/llm/record-labels`.
- Returns Market Pulse's normalized structured labels.
- No Java prompt, output parser, or backup label generator exists.

### `POST /chat-record`

- Admin-only and returns `202 Accepted` immediately.
- `LlmRecordPersistenceService` asynchronously requests a structured draft from Market Pulse `/llm/chat-record`.
- Java persists the returned title, summary, and labels for the authenticated user, applies the requested public flag, and queues Qdrant upsert.
- Only the generated summary is stored as record content; the transcript is not stored in the record body.

## Market Pulse Gateway and Service Tokens

`MarketPulseApiService` centralizes URLs, timeouts, JSON DTO mapping, and calls for:

- stock/option data and maintenance;
- protected Qdrant operations;
- chat, labels, chat-record drafts, LLM health, and stock-news summaries.

`MarketPulseAuthTokenService` creates short-lived HS256 tokens. User calls preserve user id/username/admin claims; scheduled system calls use the `system` identity. Calls use only the needed `llm` or `qdrant` scope.

Keep this gateway mechanical. LLM-specific retries, provider fallbacks, prompts, cleanup, tool selection, and structured-output recovery belong in Market Pulse.

## Admin Jobs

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

The scheduled handler calls Market Pulse `/news/stock-summary` with a system `llm` token. Market Pulse owns search, prompts, agents, concurrency, and structured summaries.

Spring Boot owns only application persistence behavior:

- group returned symbol summaries into records;
- create titles/content/labels and make records public;
- save through normal record services;
- queue durable Qdrant upserts;
- record job success/failure and logs.

No news prompt or model token budget belongs in Java.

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

Model names, API keys, LLM base URLs, prompts, output limits, SearXNG, and MCP settings do not belong in Spring application configuration.

## Where to Change Things

- Record persistence/visibility: `RecordService`, entities, repositories, and `RecordController`.
- Internal Market Pulse HTTP contract: `MarketPulseApiService` and request/response DTOs.
- Service-token claims/scopes: `MarketPulseAuthTokenService` together with Market Pulse `llm/security.py`.
- Chat-to-record persistence only: `LlmRecordPersistenceService`.
- Qdrant job lifecycle: `QdrantJobService` and Qdrant job handlers.
- Admin job semantics: the relevant `JobHandler`, definitions, and scheduler services.
- Alert semantics: `ScheduleAlertService` and alert models/repositories.

For cross-service changes, update focused Java delegation/serialization tests and the corresponding Market Pulse Pydantic/API tests.
