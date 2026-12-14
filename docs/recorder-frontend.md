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
- `/tools/llm-chat` opens admin LLM chat.
- `/tools/admin/llm-usage` opens the admin usage and estimated cost report.
- `/account`, `/login`, password-reset routes: account/auth flows.

## Records

`src/api/RecordService.js` owns record list/detail/create/edit/delete, related records, semantic text search, files, and alert schedules. Record forms use multipart requests for the JSON DTO plus file/image parts.

`RecordDetail.vue` and `AdminLlmChatPage.vue` share `FormattedText.vue`. It uses `markdown-it` through `src/utils/formattedText.js` to render headings, emphasis, lists, blockquotes, horizontal rules, inline and fenced code, Markdown links and pipe tables. Wide tables and code blocks scroll independently on narrow screens. Record content uses the page's vertical scroll.

The renderer disables raw HTML and renders image descriptions without fetching images. HTTP and HTTPS links open in a new tab with `noopener noreferrer`. Market news records show bold tickers and italic search labels under individual article links. Standalone news URLs keep their original line and punctuation. The stored text and the Markdown copied from a reply stay unchanged.

Record components should treat Qdrant indexing as eventually consistent. Save/delete succeeds after Spring persistence and durable job creation; the frontend does not wait for vector maintenance.

## LLM Chat

`AdminLlmChatPage.vue` loads `/api/llm/models` without generating a reply. New chats prefer an available local model. An existing conversation remembers the last selection with its messages. If that local model disappears and no local model is available, choose a cloud model explicitly before sending history.

`src/api/LlmService.js` sends the model ID and messages reduced to `{role, content}` with an authenticated streaming POST. `src/utils/llmStream.js` decodes UTF-8 across chunk boundaries. The UI batches streamed text for Markdown previews every 80 milliseconds and displays tool activity. Links stay inactive until the final reply replaces the preview. Show tool info reveals the final tool descriptions.

In completed assistant replies, web links appear as compact tags showing the destination host without a leading `www.`. Hovering shows the full URL and clicking opens it in a new tab. Copy preserves the original Markdown and URLs. User messages and record detail pages keep their original link labels.

Completed assistant replies use `recordIds` to render verified citations such as `[1234]` as new-tab links to `#/records/1234`. In a group such as `[811, 820]`, each verified ID has its own link and preview. Older stored replies use the record search tool history. Hover or keyboard focus opens a compact preview in `ChatRecordText.vue`. The existing authenticated record endpoint checks access. The preview displays the title and content without loading attachments or embedded images. Escape dismisses it.

Enter sends and Shift+Enter inserts a newline. Scrolling up pauses automatic scrolling. Stop cancels the browser request. Retry reuses the last unanswered message and Regenerate replaces the last answer only after success. Copy uses the browser clipboard. History retains completed replies, timestamps and model metadata locally. Authentication errors clear it.

Add Chat As Record sends visible non-system messages to the asynchronous draft workflow. That workflow uses its own admin model and fallback preferences.

When extending the response contract, update both `normalizeStoredMessage` and `createChatMessage` so old local-storage entries remain safe.

## Record Label Generation

`RecordEditForm.vue` shows the action to admins without generating a connection probe. It calls `generateRecordLabels` through `LlmService.js`. The UI sends title/content/limit and merges returned labels. The browser waits up to five minutes so Spring can complete its 10-second connection and 270-second read timeouts. Market Pulse owns label prompts, normalization and fallback.

## Admin Tools

`LlmSettings.vue` appears before Other Jobs. It loads the model catalog and saved preferences, then saves all rows together. Daily market news searches SearXNG and Yahoo Finance with optional OpenAI Web Search. The supplemental model selector appears only in combined mode. Both modes retain the shared SearXNG and Yahoo Finance summary model, fallback and monthly USD limit. The Usage and cost link opens `LlmUsagePage.vue` with separate token charges, search fees and the current month’s news budget. See [admin controls](scheduling-and-admin.md#llm-model-settings-and-cost) for routing and reporting behavior.

`AdminToolsPage.vue` uses `AdminToolsService.js` to display:

- service/LLM status checks;
- stock, option, and Qdrant consistency checks;
- scheduled data updates and market-news record creation;
- manually triggered maintenance jobs;
- execution details and failure results.

Data update buttons open `AdminJobSymbolsPage.vue` at `/tools/admin/jobs/:id/symbols`. Each market news row has a type selector and text field for [symbols and topics](scheduling-and-admin.md#news-symbols-and-topics). Other jobs accept only tickers. Edits are local until the admin saves. **Save Without Run** keeps the editor open, refreshes file versions and preserves the current checkboxes. **Save and Run** returns to execution history after the job is queued. A conflict leaves the draft visible until the admin reloads. See [manual data updates](scheduling-and-admin.md#manual-data-updates).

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
