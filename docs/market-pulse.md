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
├── requirements.txt  pinned Python runtime/test dependencies
└── Dockerfile
```

There is intentionally no `main/ml` or `main/news` package. Qdrant embeddings live at `main/llm/qdrant_embeddings.py`; the retained stock-news source helpers live at `main/data_source/stock_news.py`.

## FastAPI Routers

`main/api/app.py` composes these routers:

| Router | Main endpoints | Purpose |
| --- | --- | --- |
| `stock_api.py` | `/health`, `/stock-symbols`, `/stock-daily-history`, `/most-recent-trade-date`, `/update-stock-data`, `/fear-greed-index` | Process health and stock-data operations |
| `option_api.py` | `/options/**` | Option symbols, expiries, history, and parquet tasks |
| `qdrant_api.py` | `/qdrant/upsert`, `/query`, `/delete`, `/exists`, `/record-ids` | Protected vector operations |
| `llm_api.py` | `/llm/chat`, `/record-labels`, `/chat-record`, `/health` | Typed LLM workflows and provider health |
| `news_api.py` | `/news/stock-summary` | Typed per-symbol news agent workflow |

`/health` only shows that FastAPI is running. `/llm/health` invokes each configured model provider and reports availability plus the selected provider/model.

Spring Boot uses `GET /fear-greed-index?update_file=false` to retrieve the CNN score and trading date for database persistence. The scheduled captures also pass `current=true` to select the headline score and its observation timestamp.

## LLM Package

### `schemas.py`

Pydantic models are the source of truth for LLM endpoint and tool contracts. Models forbid extra fields and use aliases where Spring/Vue use camelCase. Important contracts include:

- chat messages, request, reply, tool usage, provider, and model;
- normalized record labels;
- chat-record draft with title, summary, labels, and source;
- bounded Qdrant search input and record chunks;
- stock-news request, per-symbol structured output, articles, and response;
- provider health diagnostics.

Keep fields non-nullable when the workflow requires a value. Callers must serialize defaults instead of sending `null`.

### `providers.py`

This is the only provider-selection implementation. `ProviderRunner` attempts providers in order and returns both the workflow value and the provider/model used.

1. Primary LM Studio: existing `LLM_*` environment values with `resources/config/llm.yaml` defaults.
2. OpenAI: `OPENAI_API_KEY`, `OPENAI_LLM_MODEL`, `OPENAI_LLM_BASE_URL`, and related timeout/temperature values.
3. Fallback LM Studio: `LLM_FALLBACK_*` values.

Inside Docker, only `localhost` and `127.0.0.1` LM Studio URLs are rewritten to `host.docker.internal`. LAN URLs remain unchanged. A local model configured as `local-model` is resolved from the provider's `/models` endpoint.

### `agent_factory.py`

`AgentFactory` is the shared construction path for every workflow:

- creates LangChain agents with `create_agent`;
- attaches reusable LangChain/MCP tools;
- requests structured output using a Pydantic model and `ToolStrategy`;
- invokes agents asynchronously with `ainvoke`;
- executes the operation through `ProviderRunner`.

Do not add workflow-specific provider loops or alternate agent construction paths.

### `workflows.py`

`LlmWorkflowService` coordinates the supported use cases:

- `chat`: adds today's local date to the system prompt, attaches public web search, and conditionally attaches private Qdrant search.
- `generate_labels`: returns normalized uppercase labels with generic labels removed.
- `create_chat_record_draft`: returns a structured summary-only record draft; it does not persist anything.
- `summarize_stock_news`: creates one agent task per symbol and returns typed summaries/articles.

Stock-news symbols are processed concurrently with an `asyncio.Semaphore`. Effective concurrency is the lower of request `max_workers` and `STOCK_NEWS_MAX_CONCURRENT_AGENTS`; both are capped at 4.

### `prompts.py`

All application LLM prompts live here. Java and Vue must not contain workflow prompts or provider instructions. The chat prompt distinguishes:

- explicit Recorder/personal-history requests → Qdrant tool;
- objective public facts or current news → SearXNG tool;
- combined questions → both tools when needed.

### `tools.py`

The Qdrant tool:

- accepts 1–5 concise queries and at most 10 results;
- uses the authenticated token identity for ACL filtering;
- allows only one call per chat request;
- merges and deduplicates chunks;
- prefers recent records while permitting historical queries and strong older matches;
- bounds individual chunks and total context;
- returns record ids for citations such as `[48]`.

### `mcp_search.py`

`SearxngMcpSearch` connects through HTTP to `SEARXNG_MCP_URL`, supplies the bearer token from `SEARXNG_MCP_AUTH_TOKEN`, caches the MCP client/tools, and exposes only `searxng_web_search` to agents.

The transport belongs here, outside workflow code. SearXNG and its MCP adapter are internal Compose services; no host port is required.

### `security.py`

Protected LLM/news and Qdrant endpoints validate the short-lived token issued by Spring Boot. Validation checks signature, expiry, issuer, audience, and required scope. Qdrant search takes the user id only from the validated `AuthContext`.

## Chat Tool Selection

Public web search is available for normal chat. Private record search is attached only when:

- the authenticated caller is an admin; and
- the latest message explicitly mentions records/Recorder, or combines a personal reference with a personal-record topic such as trades, positions, notes, history, decisions, or preferences.

General opinions, recommendations, explanations, and company/market questions should not trigger Qdrant. Legacy `chatMode` and `includeRelatedRecords` fields remain accepted for API compatibility but the Vue page no longer exposes a mode control.

## News Summary Workflow

`POST /news/stock-summary` uses the LangChain news agent, not `yf.Ticker(...).news`:

1. Resolve requested symbols or `resources/symbols/news_symbols.txt`.
2. Start one bounded agent task per symbol.
3. Require one SearXNG MCP search for that symbol.
4. Generate a structured summary and the articles actually used.
5. Return provider/model metadata and all per-symbol results to Spring Boot.

The yfinance news functions remain available in `main/data_source/stock_news.py` but are not a fallback for this workflow.

## Qdrant

`main/llm/qdrant_embeddings.py` owns client/model initialization, collection creation, chunking, vector upsert/delete, ACL-filtered similarity search, existence checks, and record-id listing.

Each vector payload includes record id, owner id, public status, title/date metadata, and chunk text. Upserts replace all vectors for the record so content and privacy changes are reflected together.

Direct `/qdrant/query` calls and the chat `search_records` tool both filter to public records or records owned by the authenticated user. Spring Boot queues durable upsert/delete jobs and provides the signed scope token.

## External Configuration

Important environment groups:

- `LLM_*`: primary LM Studio.
- `OPENAI_*`: second provider, including the real uncommitted `OPENAI_API_KEY`.
- `LLM_FALLBACK_*`: third provider.
- `MARKET_PULSE_AUTH_SECRET`, `MARKET_PULSE_AUTH_TTL_SECONDS`: service authentication.
- `SEARXNG_SECRET`, `SEARXNG_MCP_URL`, `SEARXNG_MCP_AUTH_TOKEN`, `SEARXNG_MCP_RATE_INIT_MAX`: search services.
- `STOCK_NEWS_MAX_CONCURRENT_AGENTS`: news agent concurrency, maximum 4.
- Qdrant host/port/collection and embedding-model settings.

When adding a Python dependency, update `market_pulse/requirements.txt` in the same change.

## Where to Change Things

- Add an endpoint: `main/api` plus a Pydantic contract.
- Add an LLM workflow: `main/llm/workflows.py`, with prompts/schemas/tools kept in their dedicated modules.
- Add a provider: `main/llm/providers.py`; preserve one ordered runner.
- Change chat search decisions: `workflows.py` routing predicates and `prompts.py`, with focused tests.
- Change SearXNG transport/auth: `main/llm/mcp_search.py` and Compose/env configuration.
- Change record embedding/search: `main/llm/qdrant_embeddings.py` and `main/llm/tools.py`.
- Change market/option acquisition: `main/data_source` or `main/tasks`.

Tests are under `market_pulse/tests` and should cover schema validation, provider ordering, tool routing/bounds, token scopes, and workflow structured outputs.
