# Market Pulse LLM services

Market Pulse serves Recorder through the existing FastAPI process. The Python runtime uses the OpenAI SDK for model turns, Pydantic for validation, the MCP SDK for search and the existing Qdrant client for records. It runs without LangChain or LangGraph.

## Adding a service

1. Create `main/llm/services/<key>/`. Use `record_labels` for structured transformations or `chat` for dynamic tools.
2. Put immutable settings in `config.py`, instructions and prompt builders in `prompts.py`, and internal schemas or public schema aliases in `schemas.py`. The public DTOs in `main/llm/schemas.py` preserve the Spring wire format.
3. In `service.py`, implement the `Service[Request, Output]` protocol with a `config` and an asynchronous `run(request, context)`. Export the class from `__init__.py`. Inject shared dependencies in the constructor. Store request state only in the context, session or local variables.
4. Register one instance in `build_registry` in `main/llm/registry.py`. Keys must be unique. Use `registry.run(key, request, auth)` to create a fresh context and enforce the service deadline. FastAPI creates and closes the registry in the application lifespan.
5. If an HTTP route is needed, validate the service token and scope in the router, call the registry and preserve the existing error mapping. Keep provider selection in the runtime.
6. Test the service with a scripted model and synthetic tool results. The extra service in `tests/test_llm_workflows.py` demonstrates registration without changes to the execution loop.

## Execution and limits

| Service | Deadline | Model output limit per turn | Behavior |
| --- | ---: | ---: | --- |
| Chat | 220 s | 8,000 tokens, 5,000 in forced record mode | Up to five turns and three tool calls |
| Labels | 52 s | 700 | First 6,000 content characters, normalization and deduplication |
| Chat draft | 450 s | 5,000 | Copy up to three messages per side verbatim, summarize longer chats. Only the model input is limited to 10,000 transcript characters. |
| Stock news | 45 min per request | 3,000 per symbol | One paragraph and verified source per story |
| Provider health | 50 s | 512 | Collect results for up to 45 s. Each local probe gets 20 s and each cloud probe gets 25 s. |

Use `Session.generate` for structured output. The default requests a strict JSON schema. For an incompatible local model set `LLM_STRUCTURED_MODE=prompt` or `LLM_FALLBACK_STRUCTURED_MODE=prompt` to include the schema in the instructions. Both modes validate the returned JSON and allow one correction by default. Health probes get a single attempt.

Use `Agent.run` only for dynamic tool use. A `Tool` supplies a name, description, validated input schema, async callable, call limit and privacy flag. Register allowed names in the service settings and construct only tools the authenticated user may use. The loop matches tool results to call IDs. Use the eligibility callback for ordering and the final validator for evidence checks.

The runtime bounds serialized message size and tracks usage across turns. When providers omit usage, it charges the configured output limit against the session budget. Correlation IDs, durations, model names, turn counts and failure categories appear in service logs. The API still returns the original response fields.

## Routing, streaming and usage

Use the request context when creating sessions so calls respect saved model preferences. The shared runtime handles provider selection, token accounting and cost estimates. New selectable jobs also need a key in Spring's `LlmPreferenceService` and a display label in Vue's `LlmService.js`. Credentials stay in Market Pulse.

Chat streams partial text and tool status through the optional async event callback. Use the final response for saved history. Chat requests citations in the prompt and preserves replies regardless of citation formatting. See [transport and usage](../docs/market-pulse.md#transport-and-usage) and [admin settings](../docs/scheduling-and-admin.md#llm-model-settings-and-cost).

## Optional public page excerpts

See the [URL reader guide](../url_reader/README.md) for the opt-in Compose profile, host policy and rollback. Chat and stock news share `tools/search_enrichment.py`. It replaces eligible SearXNG snippets with up to 1,200 characters of cleaned text for model input. Failed reads keep their original results. The MCP reader has no LLM credentials. Excerpts go to the model selected for the calling workflow.

## News processing

Spring reads the tracked list through `GET /news/symbols` and submits separate `POST /news/stock-summary` requests with up to three tickers or [direct topics](../docs/scheduling-and-admin.md#news-symbols-and-topics) and a shared `reporting_date`. A row such as `topic:gold price` goes straight to SearXNG and skips issuer verification and Yahoo Finance. The aggregate API can omit both fields. SearXNG and Yahoo Finance search each verified symbol in parallel and share a local summary model by default. Rate-limited symbols keep available articles and remain in their group. Combined mode adds OpenAI Web Search with Luna or Sol and merges the results. Each article pairs `news_summary` with its original `link` and `search_sources`. See [news processing](../docs/market-pulse.md#stock-news) for routing, validation and budget behavior.

The default process limits allow four concurrent symbol workflows and two concurrent model calls across all groups. Local news calls get a minimum timeout of five minutes. See [job settings](../docs/scheduling-and-admin.md#market-news-job) for the full timeout and concurrency configuration.

## Running checks

From `market_pulse/` with Python 3.12 and a fresh virtual environment, run

```sh
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q tests
```

The API tests use signed fixture tokens, an in-memory Qdrant collection and synthetic embeddings. MCP tests run an in-process HTTP server. Live model, real search and deployed embedding checks are separate. Use public queries and a disposable collection for integration work. See [Market Pulse architecture](../docs/market-pulse.md) for provider order, search behavior and configuration.

## Container startup

`docker-entrypoint.sh` reuses the mounted `.venv_docker` directory. It runs a full install on the first start or when the requirements file, Python runtime or platform changes. A failed install leaves the stamp invalid so the next start retries it. Delete only the `.requirements.sha256` stamp in that environment to force a dependency refresh. Previously installed packages may remain after removal from the requirements file.

**Every start still runs `pip install --no-cache-dir --upgrade yfinance`.** Keep yfinance and its HTTP dependencies free of conflicting exact version pins. Startup time varies with package index availability and whether an update is available.

The Docker image enables `MARKET_PULSE_WARM_EMBEDDINGS=true`. The API can answer `/health` while BGE-M3 loads in a background thread. Set it to `false` to wait for the first search or upsert before loading the encoder. Standalone Python defaults to lazy loading. See [embedding compatibility](../docs/market-pulse.md#qdrant) for the cache and vector format.
