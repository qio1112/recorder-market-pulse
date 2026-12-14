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

## Manual data updates

In Admin Tools, **Run** opens the list editor for data updates. All entries start checked. Checkboxes control the next manual run. Adding a row checks it, and **Delete** stages its removal. Edits stay in the browser until you choose a save action.

- **Save Without Run** writes the complete lists, including unchecked entries, and keeps the editor open with the same checks. It works with no entries selected and creates no job execution.
- **Save and Run** writes the same lists and starts the job for checked entries. Select at least one entry across the job.
- **Reset** discards unsaved edits, restores the most recently saved lists and checks all entries.

| Job | Editable files under `market_pulse/resources/symbols` |
| --- | --- |
| Daytime option update | `option_symbols.txt` |
| After-close refresh | `symbols.txt` for daily history and `option_symbols.txt` for options |
| Market news summary | `news_symbols.txt` |
| Combine expired option Parquet files | `option_symbols.txt` for manual runs |
| Standalone stock daily history, if configured | `symbols.txt` |

### News symbols and topics

On **Update market news summary**, each row has its own **Symbol** or **Topic** selector and text field. Edit either directly or use **+ Add row** to create a new entry. A new row defaults to **Symbol**. For **Topic**, enter only the phrase. Changing the text or type preserves that row's checkbox. Scheduled runs use the full saved list. Topics are sent to public search providers and appear in public records.

The UTF-8 file `news_symbols.txt` stores one entry per line. Existing ticker rows stay unchanged. The editor adds `topic:` only to topic rows.

```text
MSFT
SPY
topic:gold price
topic:黄金价格
```

Use up to 300 characters of letters, decimal digits and spaces in any language. Combining marks in words are supported. Punctuation, tabs and line breaks are rejected. Repeated spaces collapse to one. Topic spelling is preserved and duplicates are compared without regard to case. A ticker and a topic can share a name. Other job editors continue to accept only tickers.

### Other manual runs

For an after-close run, clearing all checks in one list skips that step. Manual Parquet runs process only selected folders that exist. The scheduled Parquet job still scans all stored option folders. Deleting a ticker from a list leaves its historical data intact.

Spring saves the checked lists in the execution's `parameters.runSymbols`, keeping schedule settings and preserving the selection across retries. A skipped run leaves files unchanged. Market Pulse checks all file versions together before writing. A conflict returns HTTP 409 with added and removed symbols or an order or formatting change. No job starts on conflict. Review the message, then use **Reload latest lists** to discard the draft and start from the latest files.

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

`MARKET_NEWS_SUMMARY_RECORD` starts at 21:30 Eastern on weekdays. The built-in definition allows 90 minutes per attempt and one automatic retry. The handler reserves the final 30 seconds for persistence and job bookkeeping.

| Layer | Limit |
| --- | --- |
| Spring group workers | `jobs.market-news.parallel-groups` defaults to 3, range 1–4 |
| Spring HTTP read | 30 seconds for the symbol list, 46 minutes per summary request |
| Market Pulse | 45 minutes per summary request, including time waiting for capacity |
| Symbol processing | `STOCK_NEWS_MAX_CONCURRENT_AGENTS` defaults to 4 per process, range 1–4 |
| Yahoo Finance ticker news | Up to two blocking requests per process, with a 12-second wait per symbol including queue time |
| News inference | `STOCK_NEWS_MAX_CONCURRENT_GENERATIONS` defaults to 2 per process, range 1–4 |
| Local news model | At least 300 seconds of client timeout per call. Larger configured values take precedence. |

A record groups up to three inputs, mixing tickers and topics. Each input gets up to five stories by default. A local LM Studio server with a single inference slot can use `STOCK_NEWS_MAX_CONCURRENT_GENERATIONS=1` while retrieval continues in parallel.

Ticker summaries prefer Yahoo Finance. Both tickers and topics can use undated SearXNG stories when fewer dated results qualify for today's report. A story may appear again on a later day. Retries covering a previous day require a matching publication date.

Spring saves each completed group independently. In the admin page's raw execution JSON, `details.createdRecordIds` lists saved records. The following arrays use the original row keys, including the `topic:` prefix for topics.

- `noNewsSymbols` lists verified instruments and topics with zero daily stories and no reported rate limit.
- `rateLimitedSymbols` lists inputs affected by upstream throttling, including those with surviving stories. A rate limit alone does not fail the job. If there are no usable stories, the record shows an incomplete-coverage notice.
- `failedSymbols` lists all inputs in groups with no saved record, including unfinished groups. This can overlap either list if the record save failed.

For HTTP failures, `failureReasons` identifies blocked groups and distinguishes insufficient budget from unavailable search or generation. Failed attempts also include `failedGroups`, `unfinishedGroups` and the original `newsPlan`. A retry retains no-news and rate-limit results from saved groups and refreshes the lists for groups it processes again. Automatic retries reuse the reporting date and skip completed groups. A separate manual run creates a fresh plan. The coordinator stops accepting results at its deadline, so late HTTP responses cannot create additional records.

## LLM model settings and cost

Open **Admin Tools → LLM model settings** above Other Jobs. Save settings applies all rows together for future runs. These settings are shared by admins. A news run keeps its original routing across groups and retries.

| Service | Initial model | Initial fallback |
| --- | --- | --- |
| Daily market news | SearXNG + Yahoo Finance with primary LM Studio summaries | Off |
| Record labels, Chat to record | Primary LM Studio | GPT-6 Luna if configured, then backup LM Studio |
| Health check | All configured models | Each is tested independently |
| Interactive chat | Available local model when possible | Same-model buffered reply if LM Studio rejects streaming |

For **Daily market news**, select **SearXNG + Yahoo Finance** or **SearXNG + Yahoo Finance + OpenAI**. SearXNG and Yahoo Finance share the selected summary model and fallback. To keep news free of OpenAI charges, use the first option with a local model and **Off** or **Auto**. Auto uses only local models for news. An explicit OpenAI summary model or fallback can incur token charges.

Combined mode adds a search with GPT-6 Luna or GPT-6.2 Sol for every verified symbol or direct topic within budget. A topic skips Yahoo Finance and gets at most one supplemental search per attempt. Combined mode requires `OPENAI_API_KEY` in Market Pulse and sends the public instrument details or topic, date and previously selected headlines. Up to two hosted searches per symbol per attempt can incur charges. Retrying an unsaved group can incur additional charges. The service merges distinct stories within the same article limit. Each story lists its search sources below the article link. Provider availability remains in the Market Pulse response. If one provider fails or the supplemental budget runs out, a successful result from the other provider can still be saved.

Existing SearXNG settings keep their summary choices. Spring interprets saved OpenAI-only preferences and queued retries as combined mode, keeping the paid model for supplemental searches and using local summaries with fallback off for SearXNG and Yahoo Finance.

The monthly news limit starts at **$10 USD**. Enter zero to block paid news calls. It covers search fees and OpenAI news generation on either path, including explicitly selected OpenAI summary fallback. Chat and other jobs are separate. Before each paid call Market Pulse reserves enough for up to 131,072 input tokens, the output limit and any allowed searches. Parallel groups share one SQLite ledger. A group can be blocked while a positive balance remains. Confirmed usage replaces its reservation. Unconfirmed costs after interruption stay reserved for that calendar month in `APP_TIMEZONE`. The limit is local to this usage database and uses estimated prices. It cannot enforce a provider-wide billing cap.

For record labels and chat drafts, **Auto** uses the initial fallback order for primary LM Studio. With an OpenAI primary it tries primary and backup LM Studio. With backup LM Studio it tries primary LM Studio. Select a specific fallback for a single alternative or **Off** to keep inference on one model. Cloud options are GPT-6 Luna for economy and GPT-6.2 Sol for performance. Selecting a cloud model or allowing cloud fallback can send the job input to OpenAI. Chat to record uses its own preferences even when the conversation used a local model.

**Usage and cost** opens the admin report for today, the last 7 or 30 calendar days, or this month. It groups calls by service, requested and actual model, and day. A single user action may produce several calls including tool follow-ups, corrections and fallback attempts. Health probes also count. Opening the model picker generates no completions.

The report separates OpenAI search actions ($0.01 each) and model tokens, including retrieved content. This month also shows news spending, reservations and available budget. Costs are estimates from [OpenAI standard pricing](https://developers.openai.com/api/docs/pricing). Input includes cached tokens, priced separately. Local inference has zero API cost. Calls missing token counts are flagged and missing cloud usage is excluded from the estimate. Tracking starts at deployment and covers this Market Pulse instance only. Stopping a browser request may still incur provider costs.

## LLM and Service Health Jobs

Keep these concepts separate:

- Market Pulse health checks FastAPI reachability.
- LLM health calls Market Pulse `/llm/health`. Execution details include the selected model and a `providers` list with availability, elapsed milliseconds and any failure reason for each probe. The job succeeds if at least one checked model responds correctly. When every probe fails, the job fails with the report intact.
- The actual chat path additionally includes Spring request serialization, short-lived token issuance, Market Pulse validation and model execution. Only tool-using requests exercise their search dependencies.

Spring allows 5 seconds to connect and 60 seconds to read the [health report](market-pulse.md#runtime-and-providers). The built-in LLM health job has a 90-second runtime limit. Admin Tools polls for roughly 90 seconds and stops when the job finishes or the admin leaves the page.

When chat UI fails while health is green, inspect the Spring `/api/llm/chat/stream` response and both service logs. A successful probe confirms connectivity for the selected model only.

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
