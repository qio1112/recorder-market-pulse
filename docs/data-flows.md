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
2. `MarketPulseAuthTokenService` issues a short-lived token with identity/admin claims and the matching scope (`llm`, `qdrant` or `symbols`).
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

1. Vue requests the catalog and sends the selected model ID and messages to Spring Boot `/api/llm/chat/stream`.
2. Spring checks admin access, issues an `llm` token and forwards the request to Market Pulse `/llm/chat/stream`.
3. The registry creates a request context and a bounded chat session. Market Pulse builds the dated system prompt and retains user and assistant messages.
4. Direct replies can complete without MCP discovery. The public search adapter opens an authenticated MCP session on demand. Optional [URL enrichment](../url_reader/README.md) supplies up to 1,200 characters of public text per hit or retains its snippet before the next model turn.
5. Admin requests for personal records or history can use `search_records`. Its identity comes from the verified token. It permits one call with up to five queries and ten excerpts.
6. For mixed requests, public retrieval runs first. After retrieval of private records the session cannot send a web query or move the private context to another provider.
7. A selected model stays fixed. If LM Studio rejects streaming before producing a response, the runtime requests a complete reply from the same model. A partial stream interrupted in transit fails without replay.
8. The prompt asks for citations. Chat keeps the answer even if citations are missing or malformed. It matches bracketed IDs against returned records for clickable links and builds usage descriptions from actual calls.
9. Spring relays the events. Vue shows provisional deltas, tool activity and resets. Only `done` supplies the final `reply`, `recordIds`, `toolUsages`, `provider` and `model` for history.
10. Market Pulse records call metrics independently of the browser. Legacy clients can still request a complete answer over `POST /api/llm/chat`.

The removed “use record agent” UI is not part of routing. Compatibility request fields may force record context for older callers, but normal Vue chat relies on Market Pulse's routing rules.

## Record Label Generation

1. A record form sends title/content/limit to Spring Boot `/api/llm/record-labels`.
2. Spring authorizes the admin and forwards the saved label route and request with an `llm` token.
3. Market Pulse requests structured labels directly, without search tools.
4. Market Pulse normalizes labels to short uppercase underscore values, removes generic labels, and enforces the limit.
5. Vue merges returned labels into the form.

There is no prompt, parser, or backup label implementation in Java.

## Chat to Record

1. Vue sends visible non-system messages and the requested public flag to `/api/llm/chat-record`.
2. Spring authorizes the admin, starts `LlmRecordPersistenceService` asynchronously, and returns `202 Accepted`.
3. The service requests a Pydantic `ChatRecordDraft` from Market Pulse.
4. Market Pulse excludes system and blank messages. With at most three messages from each side it copies the exchange verbatim and requests only a title and labels. Otherwise it requests a [detailed summary](./market-pulse.md#response-detail) with the title and labels.
5. Spring persists the returned `summary` field as the record body for the authenticated user, with source `llm_chat`.
6. Spring queues the normal durable Qdrant upsert.

## Stock-News Summary Record

1. The DB-backed `MARKET_NEWS_SUMMARY_RECORD` handler starts in Spring Boot.
2. Spring uses the manual execution's checked ticker and topic rows when available. Otherwise it fetches `GET /news/symbols` using a system `llm` token. It sorts the row keys and assigns them to groups of three. The final group can be smaller.
3. A bounded worker pool sends one authenticated `POST /news/stock-summary` per group with `symbols` and a fixed `reporting_date`. Each request receives a fresh token.
4. Market Pulse searches `topic:` rows directly in their original language, skipping instrument resolution and Yahoo Finance. For tickers, it resolves the company or ETF exposure. Both paths use the saved route and [monthly budget](scheduling-and-admin.md#llm-model-settings-and-cost). Yahoo Finance supplies ticker news in parallel with SearXNG. SearXNG searches the short subject with a week window, then adds an unrestricted query if results are sparse. In combined mode OpenAI can also search each verified symbol or topic for additional stories.
5. Python checks the reporting day, relevance, OpenAI citations and article IDs. Yahoo Finance stories take priority for tickers. For both tickers and topics, undated SearXNG results can fill remaining slots in the current day's report after dated articles. Market Pulse merges overlapping results and reports unavailable searches separately from a verified empty result. If a provider throttles a request, Market Pulse keeps usable results. When no story survives throttling, the response includes a rate-limit notice so Spring can still save the group.
   For the shared SearXNG and Yahoo Finance summary, Market Pulse can read selected SearXNG links through the isolated URL reader after filtering and deduplication. A failed read keeps the original hit. The model receives transient evidence and the news API keeps original snippets and links.
6. As each group finishes, Spring checks the exact row keys and saves a public record with date, market and symbol labels. The record highlights each symbol or topic in bold and stores topic phrases separately in metadata. Each story has a standalone URL followed by its search source when available. Spring starts the Qdrant upsert immediately.
7. Record detail renders standalone HTTP(S) URLs as links. The stored content remains plain text.
8. If a group fails, other groups can still finish. The automatic job retry uses the original group assignments and skips saved record IDs.

## LLM Health

Three checks answer different questions:

- Market Pulse `/health`: is the FastAPI process reachable?
- Market Pulse `/llm/health`: which configured model providers can complete a minimal structured model call?
- Vue loads `/api/llm/models` to discover local models and configured OpenAI options without generating a reply.

A green process or provider health result does not prove the chat request DTO and Spring proxy path are valid; test the actual chat route when diagnosing the UI.

## Stock Data Refresh and Freshness

Update:

1. Spring's scheduled/manual job calls Market Pulse market-data APIs.
2. Market Pulse retrieves data through `main/data_source`/`main/tasks`.
3. Spring persists daily history where application queries require relational data.

Daily bars can be provisional. A repeat run compares values so the evening job can replace an intraday snapshot. Identical repeat runs leave the data untouched. When a newer trading date arrives, Spring refreshes the last saved session and appends all newer sessions, including any missed days.

Spring compares up to three saved sessions by date. Only sessions before the previous trading session can trigger a full rewrite. A change greater than 0.1% in any open, high, low or close qualifies. Price corrections of 0.1% or less and volume changes are applied to individual rows. Admin shows the triggering date and changes under **Full rewrite**. Empty, stale or incomplete responses that omit a comparison date leave existing data intact.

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
3. Qdrant starts with mounted storage using the pinned server image.
4. Market Pulse checks the mounted dependency fingerprint, installs changed requirements and always checks for a yfinance upgrade. It serves `/health` on port 8000 while the encoder warms in the background. See [container startup](../market_pulse/README.md#container-startup).
5. Compose checks readiness every two seconds during the 45-second startup period and starts Spring Boot on the first success. Regular checks run every 15 seconds. A successful check confirms API readiness. A first semantic search or upsert may still wait for the encoder.
6. Vue static assets are served by Spring Boot in the packaged deployment.

SearXNG and MCP ports are intentionally internal. Container DNS, not host port publishing, connects them to Market Pulse.
