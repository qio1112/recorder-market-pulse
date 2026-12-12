# Recorder Frontend

## Role

`recorder-frontend` is a Vue 3 SPA. It renders records, calendar, portfolio, option tools, LLM chat, alerts, and admin jobs. It calls only relative Spring Boot `/api` endpoints and contains no LLM provider, workflow-prompt, Qdrant, SearXNG, or MCP logic.

## Source Structure

```text
src/
├── api/          Axios instance and API-specific wrappers
├── assets/       application styles and static assets
├── components/   shared UI and feature components
├── router/       route declarations and auth/admin guards
├── store/        Vuex user, records, portfolio, and option-history modules
├── utils/        calculations and presentation helpers
└── views/        route-level pages
```

Production assets are built into `dist/`; `build.sh` copies them into Spring Boot static resources before packaging the backend.

## HTTP and Authentication

- `src/api/config.js` defines `API_BASE_URL = '/api'`.
- `src/api/http.js` owns the shared Axios instance and attaches the browser JWT from `localStorage`.
- API wrappers under `src/api` keep request shapes and timeouts out of Vue components.
- Router guards enforce `requiresAuth`, `requiresUnauth`, and `requiresAdmin` metadata.

The frontend must never call Market Pulse port 8000 or internal Compose service names.

## Main Routes

- `/records`, `/records/:recordID`, `/add-record`, `/edit-record/:recordID`: record workflows.
- `/calendar/:month`: calendar view.
- `/tools/portfolio`, `/tools/option-return`, `/tools/option-history`, `/tools/market-status`: investment and market tools.
- `/tools/scheduled-records`: user record alerts.
- `/tools/admin`: admin job dashboard.
- `/tools/llm-chat`: admin LLM chat.
- `/account`, `/login`, password-reset routes: account/auth flows.

## Records

`src/api/RecordService.js` owns record list/detail/create/edit/delete, related records, semantic text search, files, and alert schedules. Record forms use multipart requests for the JSON DTO plus file/image parts.

Record components should treat Qdrant indexing as eventually consistent. Save/delete succeeds after Spring persistence and durable job creation; the frontend does not wait for vector maintenance.

## LLM Chat

`AdminLlmChatPage.vue` and `src/api/LlmService.js` implement the UI contract:

- admin-only route;
- messages are reduced to `{ role, content }` before sending to `/api/llm/chat`;
- a minimal UI system message is kept with the conversation, while Market Pulse owns the authoritative dated workflow prompt;
- no “use record agent” checkbox or caller-selected chat mode;
- Market Pulse decides whether private Qdrant search, public web search, both, or neither is appropriate;
- optional tool-usage text can be shown with the “Show tool info” preference;
- each assistant response stores and displays the returned model name, with provider available as metadata;
- an assistant-style animated “Thinking” row is displayed while waiting; the Send button remains a normal disabled Send control;
- visible chat messages, timestamps, tool usages, provider, and model are stored in `localStorage`;
- transient model failures retain chat history, while invalid authentication clears it;
- “Add Chat As Record” submits visible non-system messages to the asynchronous backend workflow.

The page currently performs its connection check by sending a minimal chat request. `/api/llm/chat` is therefore the end-to-end health of the actual chat path, not merely FastAPI process health.

When extending the response contract, update both `normalizeStoredMessage` and `createChatMessage` so old local-storage entries remain safe.

## Record Label Generation

`RecordEditForm.vue` calls `generateRecordLabels` through `LlmService.js`. The UI sends title/content/limit and merges returned labels. Label prompts, normalization, and fallbacks are entirely owned by Market Pulse.

## Admin Tools

`AdminToolsPage.vue` uses `AdminToolsService.js` to display:

- service/LLM status checks;
- stock, option, and Qdrant consistency checks;
- scheduled data updates and market-news record creation;
- manually triggered maintenance jobs;
- execution details and failure results.

The page must use the execution status supplied by the backend. A successfully executed check can still be `FAILED` when its details report stale/missing data; the frontend should not reinterpret that as success.

Internal Qdrant upsert/delete jobs are hidden. Qdrant consistency and manual datafix remain visible.

## Portfolio and Options

- Portfolio records and historical prices come from backend APIs/Vuex.
- `src/utils/portfolioUtils.js` computes holdings, cash, cost basis, realized/unrealized PnL, and chart series client-side.
- Option-history components call `OptionHistoryService.js` and render backend-proxied Market Pulse data.

Keep financial calculations in reusable store/utils modules rather than page templates.

## UI Implementation Notes

- Use `.vue` single-file components for markup. The production runtime-only Vue build cannot compile ad-hoc `template: "..."` child components.
- Preserve separate loading, empty, and error states for asynchronous panels.
- Do not swallow API errors as empty arrays when “no data” and “request failed” have different meanings.
- Use the existing shared UI components and workspace styling before adding page-specific patterns.

## Where to Change Things

- API shapes/timeouts: `src/api/*Service.js`.
- Routes/access: `src/router/index.js`.
- Auth state: `src/store/user` and `UserService.js`.
- Chat UI/local history: `AdminLlmChatPage.vue`.
- Admin job display: `AdminToolsPage.vue`.
- Record forms and attachments: `components/records` plus add/edit views.
- Portfolio calculations: Vuex portfolio module and `portfolioUtils.js`.

Run frontend lint and a production build for UI changes. If the frontend is served by Spring Boot, rebuild/copy the frontend and rebuild the backend image before runtime verification.
