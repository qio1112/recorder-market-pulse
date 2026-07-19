# System Architecture

## Repository Layout

- `recorder-frontend/`: Vue 3 SPA, routes, Vuex stores, API wrappers, reusable components, and views.
- `recorder-backend/`: Java 17/Spring Boot API, Spring Security, JPA persistence, files, email, alerts, admin jobs, and internal-service gateways.
- `market_pulse/`: Python/FastAPI APIs, market and option data sources, LangChain agents, Pydantic contracts, SearXNG MCP tools, and Qdrant embeddings.
- `docs/`: implementation-oriented architecture and flow documentation.
- `docker-compose.yml`: local/production container topology.
- `build.sh`: selective frontend, backend, and Market Pulse build/deployment helper.

## Runtime Topology

| Component | Responsibility | Direct dependencies |
| --- | --- | --- |
| Vue frontend | Browser UI and local presentation state | Spring Boot `/api` |
| Spring Boot backend | Browser auth, authorization, relational persistence, files, alerts, admin jobs, internal API gateway | MySQL, SMTP, filesystem, Market Pulse |
| Market Pulse | Market data, option data, LangChain workflows, prompts, model selection, SearXNG search, Qdrant APIs | LLM providers, Qdrant, SearXNG MCP, resource files |
| Qdrant | Chunked vector index of Recorder records | Mounted persistent storage |
| SearXNG | Search engine used by agents | Internet search providers |
| SearXNG MCP | Authenticated HTTP MCP adapter exposing the SearXNG LangChain tool | SearXNG |

The browser never calls Market Pulse, Qdrant, SearXNG, MCP, LM Studio, or OpenAI directly.

## Ownership Boundaries

### Spring Boot owns

- User login JWTs and browser-facing authorization.
- Record, label, file, stock-history, alert, and job persistence.
- Public/private record permissions.
- Durable Qdrant upsert/delete job creation after record changes.
- Scheduled-job lifecycle and creation of records from structured market-news results.
- Thin request/response mapping to Market Pulse.
- Short-lived signed service tokens for protected Market Pulse calls.

### Market Pulse owns

- Every workflow/system prompt, model setting, output limit, agent, tool, structured output, and provider fallback decision.
- LangChain agent creation through `create_agent` and asynchronous execution through `ainvoke`.
- Chat routing between public web search and private Recorder/Qdrant search.
- Record-label generation and chat-to-record draft generation.
- Per-symbol stock-news searching and summarization.
- Qdrant embeddings, chunking, ACL filtering, and record-search context rules.
- Stock and option data acquisition and parquet handling.

### Vue owns

- Rendering, form state, local chat history, loading/error states, and client-side chart calculations.
- It must not contain workflow prompts, provider selection, record-search routing, or direct internal-service URLs. A minimal UI system message may travel with chat history, but Market Pulse's system prompt is authoritative.

## Authentication Across Services

The backend validates the normal browser JWT first. For protected Market Pulse calls it then issues a separate HS256 token with:

- issuer `recorder-backend`;
- audience `market-pulse`;
- authenticated user identity and admin flag;
- a narrow `llm` or `qdrant` scope;
- a short expiry, configured by `MARKET_PULSE_AUTH_TTL_SECONDS` and bounded to 30–300 seconds.

Market Pulse derives Qdrant query identity from this token, not from a request-body user id. Qdrant payloads contain owner/public ACL data. A short synchronization delay after changing a record's visibility is accepted; the durable upsert job refreshes the payload.

## LLM Architecture

Market Pulse uses one reusable provider runner and agent factory. Provider order is:

1. Primary LM Studio from the existing `LLM_*` configuration.
2. OpenAI using `OPENAI_API_KEY` and `OPENAI_LLM_MODEL` (default `gpt-5.4-mini`).
3. Existing fallback LM Studio from `LLM_FALLBACK_*`.

Failover is for provider unavailability such as connection failures, timeouts, rate limits, and server errors. Invalid requests and workflow errors are not silently rerun through another provider.

The LLM health endpoint tests providers independently and reports the first available provider/model. A healthy Market Pulse process and a healthy LLM are different checks: `/health` covers the FastAPI process, while `/llm/health` covers model providers.

## Search Architecture

Two LangChain tool families are available to chat:

- `search_records`: private semantic search over Qdrant. It is attached only for an admin request that explicitly asks for Recorder records or personal history such as notes, trades, portfolio activity, decisions, or preferences.
- `searxng_web_search`: public/objective facts and current news.

Market-news generation uses only SearXNG search results. The older yfinance news helper remains in `main/data_source/stock_news.py` for compatibility but is not part of the active news-summary agent.

## Container Networking

- Host port `8080`: Spring Boot/browser API.
- Host port `8000` by default: Market Pulse diagnostics/development access.
- Qdrant exposes `6333` and `6334`.
- SearXNG uses container port `8080` only inside the Compose network.
- SearXNG MCP uses container port `3000` only inside the Compose network.

Internal services use Compose DNS names such as `market-pulse:8000`, `searxng:8080`, and `searxng-mcp:3000`; they do not need host port mappings.

The SearXNG configuration directory is bind-mounted from `${MARKET_PULSE_RESOURCE_PATH_SERVER}/searxng` to `/etc/searxng` and must contain `settings.yml` with JSON search output enabled.

## Coding Rules

- Put new LLM workflows, prompts, schemas, and tools under `market_pulse/main/llm`.
- Put reusable external data acquisition under `market_pulse/main/data_source`.
- Keep browser authentication and persistence coordination in Spring Boot.
- Keep frontend API calls behind `recorder-frontend/src/api` and target only `/api`.
- Prefer Pydantic schemas at Market Pulse boundaries and Java DTOs at Spring boundaries.
- When changing a cross-service DTO, test the serialized shape, especially absent versus `null` values.
