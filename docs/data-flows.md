# Data Flows

This guide shows ownership at service boundaries. Detailed algorithms belong in the module guides and source code.

## Browser Authentication

1. Vue posts credentials to Spring Boot `/api/auth/authenticate`.
2. Spring Security authenticates the user and returns a browser JWT.
3. Vue stores the token and the shared Axios client attaches it to later `/api` calls.
4. `JwtRequestFilter` validates the token and builds the Spring security context.

Browser JWTs are not forwarded directly as Market Pulse service credentials.

## Protected Spring Boot to Market Pulse Call

1. A controller resolves and authorizes the browser user, or a scheduled job establishes a system action.
2. `MarketPulseAuthTokenService` issues a short-lived token with identity/admin claims and an `llm` or `qdrant` scope.
3. `MarketPulseApiService` sends the typed request with that bearer token.
4. Market Pulse validates signature, issuer, audience, expiry, and scope.
5. For Qdrant queries, Market Pulse derives the ACL user id from the validated token.

## Record Create or Update

1. Vue submits record JSON plus optional file/image parts to Spring Boot.
2. Spring validates modify permission and persists the record, labels, metadata, files, public flag, and optional alert.
3. Spring creates a durable `QDRANT_RECORD_UPSERT` execution.
4. The background handler sends record text and ACL metadata to Market Pulse `/qdrant/upsert` with a `qdrant` service token.
5. Market Pulse chunks and embeds the current record, replaces its existing points, and stores the new payload in Qdrant.

Visibility changes follow the same upsert path. A small delay between DB commit and updated Qdrant ACL is accepted.

## Record Delete

1. Spring validates modify permission and removes database/file/alert state.
2. Spring queues `QDRANT_RECORD_DELETE`.
3. The background handler calls protected Market Pulse `/qdrant/delete`.
4. Market Pulse deletes all points with that record id.

## Semantic Record Search

1. Vue submits the description query to Spring Boot.
2. Spring issues a `qdrant` token for the authenticated user and calls Market Pulse `/qdrant/query`.
3. Market Pulse embeds the query and filters Qdrant to public records or records owned by the token user.
4. Spring loads returned record ids, reapplies application visibility, and returns its normal record DTOs.

Related-record lookup follows the same route using the source record's embedding text, excludes the source id, and returns a bounded result set after Spring visibility checks.

## LLM Chat

1. The admin Vue page sends current messages to Spring Boot `/api/llm/chat`.
2. Spring checks admin access, issues an `llm` token, and forwards the typed request to Market Pulse `/llm/chat`.
3. Market Pulse adds today's date to the system prompt and creates the chat agent using the shared `AgentFactory`.
4. Public SearXNG MCP search is available for objective facts/current news.
5. Private Qdrant `search_records` is attached only when the latest question explicitly asks for Recorder records or personal history such as notes, trades, portfolio activity, or past decisions.
6. If record search is attached, it uses the token user id, allows one call, and returns bounded chunks with record ids for citations.
7. `ProviderRunner` invokes primary LM Studio, then OpenAI, then fallback LM Studio only when the earlier provider is unavailable.
8. Pydantic validates the structured answer.
9. Spring passes `reply`, `toolUsages`, `provider`, and `model` back to Vue.
10. Vue displays the response/model and stores visible history locally.

The removed “use record agent” UI is not part of routing. Compatibility request fields may force record context for older callers, but normal Vue chat relies on Market Pulse's routing rules.

## Record Label Generation

1. A record form sends title/content/limit to Spring Boot `/api/llm/record-labels`.
2. Spring authorizes the admin and forwards the request with an `llm` token.
3. Market Pulse runs the structured label workflow.
4. Market Pulse normalizes labels to short uppercase underscore values, removes generic labels, and enforces the limit.
5. Vue merges returned labels into the form.

There is no prompt, parser, or backup label implementation in Java.

## Chat to Record

1. Vue sends visible non-system messages and the requested public flag to `/api/llm/chat-record`.
2. Spring authorizes the admin, starts `LlmRecordPersistenceService` asynchronously, and returns `202 Accepted`.
3. The service requests a Pydantic `ChatRecordDraft` from Market Pulse.
4. Market Pulse generates a title, narrative summary, labels, and source metadata.
5. Spring persists a record for the authenticated user using only the generated summary as content.
6. Spring queues the normal durable Qdrant upsert.

## Stock-News Summary Record

1. The DB-backed `MARKET_NEWS_SUMMARY_RECORD` handler starts in Spring Boot.
2. Spring calls Market Pulse `/news/stock-summary` with a system `llm` token and a long read timeout.
3. Market Pulse loads requested symbols or `resources/symbols/news_symbols.txt`.
4. Market Pulse starts one LangChain agent task per symbol, bounded by `STOCK_NEWS_MAX_CONCURRENT_AGENTS` and capped at 4.
5. Each agent calls `searxng_web_search` once and summarizes only the returned results into a Pydantic per-symbol output.
6. Market Pulse returns summaries, article references, generation time, provider, and model.
7. Spring groups the summaries into public records, assigns market/date/symbol labels, persists them, and queues Qdrant upserts.
8. The job execution records success or the surfaced failure details.

The active flow does not use Yahoo Finance news and has no deterministic backup summary path.

## LLM Health

Three checks answer different questions:

- Market Pulse `/health`: is the FastAPI process reachable?
- Market Pulse `/llm/health`: which configured model providers can complete a minimal structured agent call?
- Vue chat connection check: can the full authenticated Spring → Market Pulse `/llm/chat` path return a reply?

A green process or provider health result does not prove the chat request DTO and Spring proxy path are valid; test the actual chat route when diagnosing the UI.

## Stock Data Refresh and Freshness

Update:

1. Spring's scheduled/manual job calls Market Pulse market-data APIs.
2. Market Pulse retrieves data through `main/data_source`/`main/tasks`.
3. Spring persists daily history where application queries require relational data.

Freshness check:

1. Spring asks Market Pulse for the most recent trade date.
2. Spring loads every tracked symbol's latest persisted trade date.
3. Missing symbols increment `missingCount`; dates before the market date increment `staleCount`.
4. The check succeeds only when both counts are zero; otherwise it throws `JobCheckException` and the execution is `FAILED` with structured details.

## Option Data and Freshness

1. Vue calls Spring `/api/option-data/**`.
2. Spring normalizes inputs and proxies to Market Pulse `/options/**`.
3. Market Pulse reads current sources or stored parquet and returns typed JSON.

The freshness job fails when a trade day's latest successful after-close refresh is not from today, when there are no option symbols, or when any option symbol has no expiry data.

## Qdrant Consistency and Repair

1. Spring loads all live database record ids.
2. Spring calls protected Market Pulse `/qdrant/record-ids`.
3. Backend-only ids are `missing`; Qdrant-only ids are `stale`.
4. The check succeeds only when Qdrant is reachable and both counts are zero.
5. Manual `QDRANT_DATAFIX` queues/executes upserts for missing records and deletes stale vectors.

Recent failed internal upsert/delete jobs are reported as diagnostics but the defined consistency success rule is connection plus zero missing/stale ids.

## Record Alerts

1. Vue sends alert fields with record create/update.
2. Spring persists `AlertSchedule` and computes `nextRunAt` in application timezone.
3. The alert poller creates `AlertExecution`, sends email, and records success/failure.
4. One-time alerts disable after success; recurring alerts advance to the next configured weekday.

Record alerts are user features and are separate from admin jobs.

## Container Startup

1. Compose starts SearXNG and mounts `${MARKET_PULSE_RESOURCE_PATH_SERVER}/searxng/settings.yml`.
2. `searxng-mcp` starts and connects internally to `searxng:8080`.
3. Qdrant starts with mounted storage.
4. Market Pulse starts after Qdrant and MCP services, loads mounted resources, and exposes `/health` on container port 8000.
5. Spring Boot starts after Market Pulse's process healthcheck passes.
6. Vue static assets are served by Spring Boot in the packaged deployment.

SearXNG and MCP ports are intentionally internal. Container DNS, not host port publishing, connects them to Market Pulse.
