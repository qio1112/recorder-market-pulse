# Market Pulse

## Role

`market_pulse` is the Python/FastAPI internal service. It owns market and option data acquisition, Qdrant embeddings/search, and all LLM-related implementation. Spring Boot calls its APIs; the browser does not.

## Package Structure

```text
market_pulse/
├── main/
│   ├── api/          FastAPI app, routers, and API logging
│   ├── data_source/  stock/option/news source functions and parquet utilities
│   ├── llm/          providers, prompts, agents, schemas, tools, security, embeddings
│   ├── tasks/        long-running market-data update entry points
│   └── utils/        paths, logging, and plotting helpers
├── resources/
│   ├── config/       non-secret defaults such as llm.yaml
│   ├── symbols/      tracked stock/news/option symbol files
│   └── searxng/      bind-mounted SearXNG settings.yml
├── tests/            pytest coverage for APIs, providers, agents, tools, and data sources
├── requirements.txt  Python runtime and test dependencies
└── Dockerfile
```

There is intentionally no `main/ml` or `main/news` package. Qdrant embeddings live at `main/llm/qdrant_embeddings.py`; the retained stock-news source helpers live at `main/data_source/stock_news.py`.

## FastAPI Routers

`main/api/app.py` composes these routers:

| Router | Main endpoints | Purpose |
| --- | --- | --- |
| `stock_api.py` | `/health`, `/stock-symbols`, `/stock-daily-history`, `/most-recent-trade-date`, `/update-stock-data`, `/fear-greed-index` | Process health and stock-data operations |
| `symbol_api.py` | `GET` and `PUT /admin/job-symbols/{job_type}` | Read and edit allowlisted symbol files for an admin with the `symbols` scope |
| `option_api.py` | `/options/**` | Option symbols, expiries, history, and parquet tasks |
| `qdrant_api.py` | `/qdrant/upsert`, `/query`, `/delete`, `/exists`, `/record-ids` | Protected vector operations |
| `llm_api.py` | Under `/llm` use `/chat`, `/chat/stream`, `/record-labels`, `/chat-record`, `/health`, `/models`, `/usage` | Typed LLM workflows and provider health |
| `news_api.py` | `/news/symbols`, `/news/stock-summary` | Instrument-aware news retrieval and summarization |

`/health` only shows that FastAPI is running. All `/llm` endpoints and stock-news endpoints require a signed admin token with the `llm` scope. `/llm/health` probes all configured models by default. Pass `?model=<catalog ID>` to test one.

Spring Boot uses `GET /fear-greed-index?update_file=false` to retrieve the CNN score and trading date for database persistence. The scheduled captures also pass `current=true` to select the headline score and its observation timestamp.

## LLM services

FastAPI builds one registry per process during the application lifespan and closes its model clients at shutdown. `main/llm/registry.py` wires shared dependencies and applies deadlines. Services implement the same async `run(request, context)` contract. The verified identity, local date, trace ID, tool history and budgets are request-scoped.

Each package under `main/llm/services/` contains `config.py`, `prompts.py`, `schemas.py`, `service.py` and an export in `__init__.py`. Public Pydantic contracts remain in `main/llm/schemas.py`. Preserve aliases and required defaults, especially the non-null `includeRelatedRecords` flag. The [module guide](../market_pulse/README.md) describes registration and verification.

| Package | Behavior |
| --- | --- |
| `chat` | Direct replies or a bounded model and tool loop. Returns the answer, actual tool usage, provider and model |
| `record_labels` | Direct structured output, then uppercase normalization, deduplication and generic label removal |
| `chat_record` | Saves short exchanges verbatim and generates a detailed summary for longer conversations |
| `stock_news` | Resolve instruments, search and filter in Python, then generate an evidence-backed summary |
| `health` | Probe all enabled models or one selected model for a structured OK response |

### Response detail

Both chat modes lead with the answer. When the evidence supports it, news, analysis and comparisons typically get 3–6 focused paragraphs or equivalent sections, roughly 250–450 words. The prompt asks for comparisons, reported causes, implications, trade-offs and uncertainties with sources near the claims they support. Explicit length requests take priority. Narrow factual questions and limited evidence can produce shorter replies.

Daily news uses the same guidance for original snippets, enriched excerpts and supplemental search. A detailed event typically gets 100–180 words in one paragraph, up to 250 words for complex developments. A brief announcement can take one sentence. These are writing targets. The 1,200-character limit applies to each SearXNG input. The generation budgets and number of calls are unchanged.

**Add Chat As Record** counts nonblank user messages and assistant replies separately. It excludes system messages. With up to three of each (`verbatim_messages_per_role`), Market Pulse copies the original messages in order with Markdown speaker labels. The model generates only the title and labels. If the model is unavailable or returns invalid metadata after retries, the draft keeps the full body with the title `Saved chat` and no generated labels.

A fourth message from either side switches to a detailed summary in the user's language. The prompt asks for the reasoning, figures, corrections, alternatives, exceptions, links and record IDs for each topic. It distinguishes recommendations from decisions and keeps agreed actions and open questions.

Both paths return the record body in `summary`. Model input is limited to 10,000 transcript characters, retaining the opening and most recent exchanges. This limit never truncates the verbatim record body.

Label generation favors specific entities, events and multiword concepts within the existing format limits. Health probes return only the expected JSON object.

### Runtime and providers

- `runtime/contracts.py` defines the service, model client and tool contracts. `runtime/client.py` reuses async OpenAI-compatible clients with SDK retries disabled.
- `providers.py` defines primary and backup LM Studio plus GPT-6 Luna and GPT-6.2 Sol. `runtime/routing.py` resolves per-request catalog IDs and fallback rules. The `local-model` placeholder resolves via the provider's `/models` endpoint. Docker maps loopback LM Studio URLs to `host.docker.internal` and keeps LAN URLs intact.
- `runtime/generation.py` retries an eligible model turn on unavailability. A session keeps completed tool results. After a private tool runs, failure ends that session to avoid moving private results between providers.
- `runtime/agent.py` validates arguments, matches tool call IDs, applies per-tool and overall budgets, and records successful executions. Structured services call the model directly and validate outputs with Pydantic.
- Health checks run local probes serially with 20 seconds each after acquiring the local lock. Cloud probes run concurrently with 25 seconds each. Market Pulse collects results for up to 45 seconds within a 50-second service deadline. It keeps completed results and marks unfinished probes unavailable with `TimeoutError`. Provider `latency_ms` includes any wait for the local lock. The API returns a structured report even if all probes time out. Process and model health checks do not test search.

Record labels have a 250-second workflow deadline. Each provider attempt gets up to 60 seconds total for model discovery and generation. A stalled attempt advances to the next configured provider. The workflow allows time for three providers and one correction. Other services keep their existing provider timeouts.

### Transport and usage

`GET /llm/models` checks local `/models` with a 2.5-second timeout. OpenAI availability indicates a configured key. Access to a particular cloud model requires a successful call. Chat Completions serves local models. OpenAI Responses uses `store=false` and carries encrypted reasoning items across tool calls in the current request. Chat uses SearXNG MCP and Qdrant. Daily news uses SearXNG and Yahoo Finance with optional OpenAI Web Search.

`POST /llm/chat/stream` emits newline-delimited JSON with `delta`, `tool`, `reset`, `buffered`, `done` and `error` events. Empty lines keep idle connections active. If local streaming is unsupported, the request switches to ordinary generation on the selected model. The `done` response is authoritative.

`runtime/usage.py` creates `resources/llm_usage.sqlite3` in the writable mounted directory. It records service, day, requested and actual models, provider, outcome, elapsed time, fallback, token counts and estimated cost. It stores no messages, tool inputs, replies or user IDs. `APP_TIMEZONE` defaults to `America/New_York`. Update `OPENAI_RATES` in `providers.py` and `SEARCH_FEE` in `runtime/usage.py` when [standard prices](https://developers.openai.com/api/docs/pricing) change. Existing rows keep the estimate at call time. See [admin reporting](scheduling-and-admin.md#llm-model-settings-and-cost).

### Chat tools

Record search requires a verified admin and either explicit record or personal-history intent in the latest message or a legacy override. The Vue page no longer sends mode selections. `tools/record_search.py` binds the token user ID, limits search to one call with 1–5 queries and up to ten results, deduplicates excerpts and favors recent matches. Excerpts are capped at 850 characters each and 9,000 total.

`tools/web_search.py` uses the MCP SDK with authenticated streamable HTTP. It caches the discovered input properties for `searxng_web_search` only, opens a fresh session per search, and parses JSON or formatted text. A direct reply does not require MCP discovery. Public retrieval precedes private retrieval for mixed questions.

Chat checks for usable results after each batch of tool calls. If a search yields no usable sources, the service returns a no-results message before another model turn. The agent can ask once for a missing required tool call or an empty reply.

The chat prompt asks for source URLs and record IDs. Missing, malformed or unmatched citations never trigger a rewrite or replace the answer. Chat does not verify model-generated URLs. The service matches bracketed IDs against the records retrieved for that request and includes only matches in `recordIds` for the UI.

### Optional SearXNG enrichment

`SEARXNG_ENRICHMENT_ENABLED` defaults to false. The [URL reader guide](../url_reader/README.md) covers deployment, access policy and rollback. The registry injects one `SearchEnrichmentService` into chat and stock news. It uses `tools/url_reader.py` over a dedicated Unix socket. No additional tool is exposed to the model.

`tools/web_search.py` maps SearXNG content into `NewsArticle.summary` with a 1,200-character limit. The enrichment service works on copies. It coalesces duplicate requests, skips weak or conflicting matches and keeps the original snippet on a failed or late read. Original URLs, engine credits and ordering survive. Restoring snippets also protects the runtime input budget. Model input tokens can increase even though enrichment introduces no additional model turn.

Chat enriches public results before returning `WebResults`, with a five-second total budget for the request. The reader never runs after private search. News uses up to 30 seconds per symbol after selection and before acquiring a generation slot. Only eligible SearXNG URLs are read. Instrument verification, Yahoo-only hits and supplemental hosted web search keep their existing paths.

### Tracked symbol files

`main/api/symbol_api.py` maps job types to files in the mounted `resources/symbols` directory. Reads return each file's symbol list and SHA-256 digest. The editor submits the original list, version, proposed list and selection. Save-only requests use empty selections. Spring checks for a nonempty selection before queuing a run. Market Pulse verifies every file under a shared advisory lock before replacing changed files with staged files in the same directory. The response includes the resulting digest of each file in `versions` so the editor can save again. The service needs write access to this directory. A stale edit returns 409 and a difference summary. See [manual data updates](scheduling-and-admin.md#manual-data-updates) for the file mappings.

`POST /options/combine-expired-parquet` requires a scoped admin token and a nonempty JSON list of symbols. The scheduled GET retains its all-folder scan.

### Stock news

1. Authenticated `GET /news/symbols` returns the normalized, deduplicated news rows from `resources/symbols/news_symbols.txt`. Spring sends groups of three to `POST /news/stock-summary`. The POST still supports an empty body object for the whole list. Optional `reporting_date` fixes the local calendar date across requests and retries that cross midnight.
   - The `symbols` array accepts mixed entries such as `["MSFT","topic:gold price","topic:黄金价格"]`. See [news symbols and topics](scheduling-and-admin.md#news-symbols-and-topics) for the file rules. The response echoes the row key in `summaries[].symbol` to keep retry matching unambiguous.
   - A topic skips instrument resolution and Yahoo Finance. SearXNG receives the original phrase in both the week and unrestricted news searches. The model checks topical relevance using the phrase in the evidence. Date filtering, deduplication, optional URL reading and the five-story default still apply. Combined mode allows one supplemental search for the topic.
2. For ticker rows, `main/data_source/instrument_profile.py` verifies the symbol against yfinance metadata. Company queries use the verified name and can add the industry. The relevance check preserves verified legal and domain names such as Wix.com Ltd. and Wix.com while excluding a bare ticker match such as WIX. ETF queries use a benchmark, debt maturity, fund category or representative holdings. For example, SPY can resolve to the S&P 500 and QQQ to the Nasdaq-100 from their fund metadata.
3. Cache up to 512 profiles per process. Equity profiles expire after 24 hours and ETF profiles after six hours. On incomplete metadata, one separate MCP lookup can verify an exact Nasdaq or NYSE listing. An ambiguous identity yields an explicit zero-article result. If no identity is verified, the batch fails unless verification encountered a rate limit.
4. For each verified instrument, `services/stock_news/feeds.py` retrieves news from two sources in parallel.
   - **Yahoo Finance** uses `get_symbol_news` in `main/data_source/stock_news.py` to read up to 10 items from `yf.Ticker(symbol).news`. A dedicated two-thread pool bounds blocking work across groups. Market Pulse waits up to 12 seconds per symbol, including queue time. A timeout or Yahoo error leaves the other sources available.
   - **SearXNG MCP** runs for every verified instrument. Search the short company name or ETF exposure with a week window. This recovers results missed by the day filter near UTC midnight. When fewer than the requested number qualify, try a news query without a time window to include engines that ignore dated searches. Reuse matching searches within a group. A degraded week search can recover on the second pass.
   - Give eligible Yahoo Finance stories first choice of the available slots for a ticker. Fill the remaining slots with dated SearXNG hits, then undated hits in search order. Dated stories within each feed are ranked newest first. When both feeds return the same canonical URL, keep the Yahoo article and credit both feeds. One summary request covers the selected articles. The model selects articles by ID and Python restores the original links and engine names.
   - **Combined mode** also runs OpenAI Web Search for each resolved symbol within budget. GPT-6 Luna or GPT-6.2 Sol receives the public instrument details, date and already covered headlines. Each pass uses low reasoning effort, `store=false`, a required live `web_search` tool and `max_tool_calls=1`. If the combined results contain fewer than two distinct stories and the requested limit allows more, try a shorter query. Each pass reserves budget separately. Each symbol gets at most two hosted searches per attempt.
   - Check each OpenAI link against that pass's tool sources and citation annotations. Normalize host case, default ports, trailing slashes, fragments and known tracking parameters. Preserve article IDs, paths, other query parameters and the original tool URL. The model supplies publication dates.
   - Combined mode keeps Yahoo Finance stories first, interleaves other dated stories and fills remaining slots with undated SearXNG stories. Suppress repeated paragraphs and closely matching titles within each report. When both searches return the same canonical URL, credit both on one article.
5. Check relevance, publication date, URL and headline similarity. When SearXNG omits the publication timestamp, use the age supplied in Brave News `pubdate` or Bing News `metadata`. Resolve relative ages against the request time before checking the reporting day in `APP_TIMEZONE`. Exclude future articles and articles dated outside that day.
   - For the current reporting day, both tickers and topics can use relevant SearXNG hits with no publication date. A full set of undated hits still allows a second search for dated coverage. An undated story can recur on another day. Yahoo Finance, supplemental hosted search and historical retries still require a matching date.
   - A matching URL reader result can supply a missing date. Discard the undated hit if that date is outside the reporting day or in the future. A failed read keeps the original snippet. Unknown dates stay `null` and the model is instructed to avoid assigning a date without evidence. Only the model evidence receives the excerpt. The response sets `instrument_resolved` to false for unknown identities.
6. Each article includes `news_summary`, `link` and `search_sources`. Each symbol includes `searched_with`, `unavailable_searches` and `rate_limited`. A successful empty search gets a dated notice. An explicit rate limit during instrument verification, retrieval or inference leaves the group intact. Keep surviving stories and report incomplete coverage when there are none. A SearXNG outage with no eligible Yahoo articles remains retryable if no supplement succeeds and no rate limit was reported. If no provider succeeds, an unavailable search or model can return HTTP 503 and insufficient budget can return HTTP 402. Spring saves each completed group independently.

New requests default to `{"primary":"local","fallback":"none","searchProvider":"searxng","monthlyBudgetUsd":10}`. For combined mode, set `searchProvider` to `combined` and `supplementalModel` to `gpt-6-luna` (default) or `gpt-6.2-sol`. Both routes include Yahoo Finance. Primary and fallback control the shared SearXNG and Yahoo Finance summaries. See the [Responses API search guide](https://developers.openai.com/api/docs/guides/tools-web-search) for tool limits and source metadata.

Per-pass logs include symbol, candidate and retained counts and rejection reasons. OpenAI logs distinguish an explicit `no_news` from candidates excluded by the local filters. SearXNG counts include prior results on the second pass. The diagnostics omit article content, queries and URLs.

The tracked `resources/searxng/settings.yml` keeps Bing News for week queries and removes Reuters after repeated HTTP 401 errors. For deployment, remove `bing news` from any engine exclusion list in the mounted `searxng/settings.yml`, keep the Reuters exclusion and restart SearXNG if the file changed. The image build does not update that mount. MCP sessions use cloned stream endpoints so the transport can finish handling late SSE notifications during shutdown.

## Qdrant

`main/llm/qdrant_embeddings.py` owns client/model initialization, collection creation, chunking, vector upsert/delete, ACL-filtered similarity search, existence checks, and record-id listing.

Compose pins Qdrant `v1.18.3` with Python client `1.18.0`. The existing `records_chunks` collection uses 1,024-dimensional normalized float32 vectors with cosine distance. The encoder stays on `BAAI/bge-m3` revision `5617a9f61b028005a4858fdac845db406aefb181` with 60-word chunks and a 10-word overlap by default. A dimension or distance mismatch fails before an upsert can delete existing chunks. Changing encoders requires a separate migration even if dimensions match.

The mounted `resources/models/sentence_transformers` directory persists the Hugging Face cache. A complete pinned snapshot loads locally without a Hub check. An empty cache requires network access for the initial download. Docker warms the encoder in the background by default. Searches, upserts and the chat search tool share one encoder per application process. The Qdrant client initializes separately so existence checks, ID listing and deletion can run during warm-up. A failed warm-up is logged and the next embedding request can retry.

Each vector payload includes record id, owner id, public status, title/date metadata, and chunk text. Upserts replace all vectors for the record so content and privacy changes are reflected together.

Direct `/qdrant/query` calls and the chat `search_records` tool both filter to public records or records owned by the authenticated user. Spring Boot queues durable upsert/delete jobs and provides the signed scope token.

## External Configuration

Important environment groups:

- `LLM_*`: primary LM Studio.
- `OPENAI_API_KEY` enables both cloud choices. `OPENAI_LLM_BASE_URL` and `OPENAI_LLM_TIMEOUT_SECONDS` control transport.
- `LLM_FALLBACK_*` configures backup LM Studio.
- `MARKET_PULSE_AUTH_SECRET`, `MARKET_PULSE_AUTH_TTL_SECONDS`: service authentication.
- `SEARXNG_SECRET`, `SEARXNG_MCP_URL`, `SEARXNG_MCP_AUTH_TOKEN`, `SEARXNG_MCP_RATE_INIT_MAX`: search services.
- `STOCK_NEWS_MAX_CONCURRENT_AGENTS` bounds symbol processing at four. `STOCK_NEWS_MAX_CONCURRENT_GENERATIONS` bounds news inference across batches per process, default two and maximum four.
- `LLM_STRUCTURED_MODE` and `LLM_FALLBACK_STRUCTURED_MODE` select `json_schema` or `prompt` for local structured output.
- `MARKET_PULSE_WARM_EMBEDDINGS` controls [background loading](../market_pulse/README.md#container-startup). The internal Qdrant URL, collection and encoder revision are defined in `main/llm/qdrant_embeddings.py`.

When adding a Python dependency, update `market_pulse/requirements.txt` in the same change.

## Where to Change Things

- Add an endpoint: `main/api` plus a Pydantic contract.
- Add an LLM workflow in `main/llm/services/` and register it in `main/llm/registry.py`.
- Change provider settings in `main/llm/providers.py` and transport behavior in `runtime/client.py`.
- Change chat search decisions in `services/chat/routing.py` and `services/chat/service.py`.
- Change MCP transport in `tools/web_search.py` and record search in `tools/record_search.py`.
- Change news retrieval in `services/stock_news/retrieval.py` and instrument resolution in `main/data_source/instrument_profile.py`.
- Change market/option acquisition: `main/data_source` or `main/tasks`.

Tests are under `market_pulse/tests` and should cover schema validation, provider ordering, tool routing/bounds, token scopes, and workflow structured outputs.
