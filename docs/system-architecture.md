# System Architecture

## Repository Layout

- `recorder-frontend/`: Vue 3 SPA, routes, Vuex stores, API wrappers, reusable components, and views.
- `recorder-backend/`: Java 17/Spring Boot API, Spring Security, JPA persistence, files, email, alerts, admin jobs, and internal-service gateways.
- `market_pulse/`: Python/FastAPI APIs, market and option data sources, a shared LLM runtime, Pydantic contracts, SearXNG MCP tools, and Qdrant embeddings.
- `url_reader/` contains the optional MCP page reader and its restricted outbound proxy.
- `docs/`: implementation-oriented architecture and flow documentation.
- `docker-compose.yml`: local/production container topology.
- `build.sh` builds the frontend, backend, Market Pulse and URL reader by default. The frontend ships in the backend image. The reader and proxy share one image.

## Runtime Topology

| Component | Responsibility | Direct dependencies |
| --- | --- | --- |
| Vue frontend | Browser UI and local presentation state | Spring Boot `/api` |
| Spring Boot backend | Browser auth, authorization, relational persistence, files, alerts, admin jobs, internal API gateway | MySQL, SMTP, filesystem, Market Pulse |
| Market Pulse | Market data, option data, LLM services, prompts, model selection, SearXNG search, Qdrant APIs | LLM providers, Qdrant, SearXNG MCP, resource files |
| Qdrant | Chunked vector index of Recorder records | Mounted persistent storage |
| SearXNG | Search engine used by agents | Internet search providers |
| SearXNG MCP | Authenticated HTTP MCP adapter exposing `searxng_web_search` | SearXNG |
| URL reader | Extracts bounded plain text for eligible public URLs | Outbound proxy and offline Linux parser |
| Outbound proxy | Validates destinations and connects to approved addresses | DNS and public HTTPS endpoints |

The browser never calls Market Pulse, Qdrant, SearXNG, MCP, the URL reader, LM Studio, or OpenAI directly.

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

- Workflow prompts, the model catalog, output limits, agents, tools, structured outputs, fallback execution and per-call usage metrics.
- A typed service registry, validated structured generation and a bounded tool loop for chat.
- Chat routing between public web search and private Recorder/Qdrant search.
- Record-label generation and chat-to-record draft generation.
- Per-symbol stock-news searching and summarization.
- Qdrant embeddings, chunking, ACL filtering, and record-search context rules.
- Stock and option data acquisition and parquet handling.

### Vue owns

- Rendering, form state, local chat history, loading/error states, and client-side chart calculations.
- It must not contain workflow prompts, credentials, fallback execution, record-search routing, or direct internal-service URLs. A minimal UI system message may travel with chat history, but Market Pulse's system prompt is authoritative.

## Authentication Across Services

The backend validates the normal browser JWT first. For protected Market Pulse calls it then issues a separate HS256 token with:

- issuer `recorder-backend`;
- audience `market-pulse`;
- authenticated user identity and admin flag;
- a narrow `llm`, `qdrant` or `symbols` scope;
- a short expiry, configured by `MARKET_PULSE_AUTH_TTL_SECONDS` and bounded to 30–300 seconds.

Market Pulse derives Qdrant query identity from this token, not from a request-body user id. Qdrant payloads contain owner/public ACL data. A short synchronization delay after changing a record's visibility is accepted; the durable upsert job refreshes the payload.

## LLM Architecture

Admins choose models from the Market Pulse catalog. Spring stores shared service preferences in MySQL. Daily market news initially uses SearXNG and Yahoo Finance with local summaries. Admins can add OpenAI Web Search with Luna or Sol. Record labels and chat-to-record drafts initially use LM Studio, then GPT-6 Luna when configured, then the backup LM Studio. A saved preference can select GPT-6.2 Sol, specify a fallback or disable fallback. Health checks probe all configured models by default or one selected model.

Vue selects an available local model for new chats when possible. Each chat request stays on its selected model. Market Pulse streams LM Studio Chat Completions or OpenAI Responses through Spring. The authenticated usage report reads per-call metrics from the mounted Market Pulse resources directory. See [model settings and cost](scheduling-and-admin.md#llm-model-settings-and-cost).

On connection failures, timeouts, rate limits and server errors, the session can retry the current model turn on the next provider. Completed public searches remain in the conversation. Once private record results enter a session, provider failure stops that session. Invalid requests, tool errors and schema failures have separate handling.

The LLM health endpoint tests providers independently and reports the first available provider/model. A healthy Market Pulse process and a healthy LLM are different checks: `/health` covers the FastAPI process, while `/llm/health` covers model providers.

## Search Architecture

Chat can use two request-scoped tools.

- `search_records`: private semantic search over Qdrant. It is attached only for an admin request that explicitly asks for Recorder records or personal history such as notes, trades, portfolio activity, decisions, or preferences.
- `searxng_web_search`: public/objective facts and current news.

Market Pulse resolves a company or ETF exposure before issuing a news query. The news service maps summary article IDs back to SearXNG and Yahoo Finance results. Optional OpenAI Web Search checks links against tool sources and citations. Market Pulse filters all sources by date and relevance, merges duplicates and reports the search sources. See the [service guide](../market_pulse/README.md) for extension points and limits.

## Container Networking

The optional [URL reader](../url_reader/README.md) shares only a private socket volume with Market Pulse. Market Pulse mounts it read-only. The reader joins an isolated internal network with the outbound proxy. Only the proxy joins the dedicated uplink. Neither service publishes a port or receives the application environment file. Market Pulse has no startup dependency on either service.

- Host port `8080`: Spring Boot/browser API.
- Host port `8000` by default: Market Pulse diagnostics/development access.
- Qdrant exposes `6333` and `6334`.
- SearXNG uses container port `8080` only inside the Compose network.
- SearXNG MCP uses container port `3000` only inside the Compose network.

Internal services use Compose DNS names such as `market-pulse:8000`, `searxng:8080`, and `searxng-mcp:3000`; they do not need host port mappings.

The SearXNG configuration directory is bind-mounted from `${MARKET_PULSE_RESOURCE_PATH_SERVER}/searxng` to `/etc/searxng` and must contain `settings.yml` with JSON search output enabled.

## Coding Rules

- Put new LLM workflows, prompts, schemas, and tools under `market_pulse/main/llm`. Give each service a package in `services/` and register it in `registry.py`.
- Put reusable external data acquisition under `market_pulse/main/data_source`.
- Keep browser authentication and persistence coordination in Spring Boot.
- Keep frontend API calls behind `recorder-frontend/src/api` and target only `/api`.
- Prefer Pydantic schemas at Market Pulse boundaries and Java DTOs at Spring boundaries.
- When changing a cross-service DTO, test the serialized shape, especially absent versus `null` values.
