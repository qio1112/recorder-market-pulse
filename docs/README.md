# Recorder Technical Documentation

These files are implementation notes for future coding work. They describe ownership, package layout, service contracts, and the main data flows. Module-level build instructions remain in each module's own `README.md`.

## Read First

1. [System Architecture](./system-architecture.md) for service boundaries and deployment topology.
2. The relevant module guide:
   - [Recorder Backend](./recorder-backend.md)
   - [Recorder Frontend](./recorder-frontend.md)
   - [Market Pulse](./market-pulse.md) and [adding an LLM service](../market_pulse/README.md)
   - [URL reader](../url_reader/README.md) for optional SearXNG enrichment, security checks and deployment
3. [Data Flows](./data-flows.md) when a change crosses service boundaries.
4. [Scheduling and Admin Operations](./scheduling-and-admin.md) before changing jobs, checks, alerts, or Qdrant repair work.

## Runtime Components

- `recorder-frontend`: Vue 3 browser application. It calls only Spring Boot `/api` endpoints.
- `recorder-backend`: Spring Boot application authority for browser authentication, authorization, persistence, files, schedules, and jobs. It is a thin gateway for LLM and Market Pulse operations.
- `market_pulse`: FastAPI service for market/option data, the shared LLM runtime, five services and their prompts, web-search integration, and Qdrant operations.
- `qdrant`: vector storage for chunked Recorder records.
- `searxng` and `searxng-mcp`: internal web-search services used by Market Pulse chat and stock news.
- `url-reader` and `egress-proxy` form the optional `reader` Compose profile. They retrieve bounded public excerpts for Market Pulse.

## Documentation Rule

Document stable structure and ownership here. Avoid copying method-by-method implementation details or incident history; source code and tests remain the authority for low-level behavior.
