# URL reader

Market Pulse can replace a short SearXNG snippet with up to **1,200 characters of cleaned text**. It keeps the original search hit on a failed read, a poor match or a missed deadline. The reader runs independently of the LLM and never receives a search query, prompt, user identity or record.

## Deployment

The feature is **off by default**. Run these commands from the repository root. The reader and outbound proxy share one image. Set `RECORDER_VERSION` in the root `.env` to tag this image, Market Pulse and the backend together. See [the environment example](../.env.example) for the current release. A Linux Docker engine with the isolated bridge gateway mode and seccomp support is required.

```sh
docker compose --profile reader config --quiet
docker compose --profile reader build url-reader
docker build --target test --progress plain ./url_reader
```

`./build.sh --docker-push` builds and pushes the backend, Market Pulse and `yipeng6257/recorder-url-reader:${RECORDER_VERSION}` by default. The reader and proxy use the same image, so it is pushed once. The `reader` profile controls startup independently of the build selection.

For a reader-only build, run `./build.sh --build 4 --run-docker-compose false`. Add `--docker-push` to publish it. A server using the published image can run `docker compose --profile reader pull url-reader` before starting the reader and proxy. The test stage runs pytest offline after installing dependencies. The runtime image excludes the tests and pytest.

### Start with approved domains

Review site access policies and choose public hosts appropriate for your deployment. Set the following values in the root `.env` for an initial test. The example permits only two documentation hosts. Keep the last switch off during the isolation check.

```dotenv
COMPOSE_PROFILES=reader
URL_READER_MODE=allowlist
URL_READER_ALLOWED_HOSTS=example.org,docs.python.org
URL_READER_DENY_CIDRS=
SEARXNG_ENRICHMENT_ENABLED=false
```

| Setting | Effect |
| --- | --- |
| `COMPOSE_PROFILES=reader` | Include the optional reader and proxy in normal Compose starts. A one-time `--profile reader` works too |
| `URL_READER_MODE` | `disabled` denies every read. `allowlist` requires an exact hostname match. `public_https` permits general public HTTPS destinations under the same address restrictions |
| `URL_READER_ALLOWED_HOSTS` | Comma-separated exact hostnames. An empty list in allowlist mode denies all. Include approved redirect hosts explicitly |
| `URL_READER_DENY_CIDRS` | Additional comma-separated networks to exclude, including publicly routed internal services, VPN destinations and any public address that forwards back to the host |
| `SEARXNG_ENRICHMENT_ENABLED` | Enables both news and chat in Market Pulse. The reader remains optional for application startup and health |

Start the two services and inspect their status.

```sh
docker compose --profile reader up -d url-reader
docker compose --profile reader ps url-reader egress-proxy
docker compose --profile reader logs --tail 30 url-reader egress-proxy
```

The reader startup exercises the real extraction sandbox before opening its socket. The health check tests that socket. The probe makes no external request. A healthy socket alone does not establish external connectivity.

### Verify and enable

Check the effective network memberships with `docker inspect`. The reader should have only `reader-egress`, the proxy should have that network and `proxy-uplink`, and neither should have a published port. Verify direct internet access from the reader is blocked. Test the allowed and denied cases below before using general public mode.

To connect Market Pulse, set `SEARXNG_ENRICHMENT_ENABLED=true` and rebuild and recreate the affected services during a maintenance window. The SearXNG adapter setting also changes from 800 to 1,200 characters.

```sh
docker compose --profile reader up -d --build market-pulse
```

The following smoke test runs inside Market Pulse. It calls the reader directly with the sample allowlist, prints only lengths and status, and makes no model call or database write.

```sh
docker compose exec -T market-pulse .venv_docker/bin/python - <<'PY'
import asyncio
from main.llm.tools.url_reader import UrlReaderMcpClient

async def check():
    reader = UrlReaderMcpClient()
    page = await reader.read("https://example.org/")
    assert page and 0 < len(page.text) <= 1200
    print("Allowed page length", len(page.text))
    assert await reader.read("https://unlisted.example.org/") is None
    print("Unlisted host denied")

asyncio.run(check())
PY
```

Change destination policy for the reader and proxy together with `docker compose --profile reader up -d egress-proxy url-reader`. To rotate the local credential, restart the reader. Market Pulse reads the credential on each call.

### Rollback

Set `SEARXNG_ENRICHMENT_ENABLED=false` and recreate Market Pulse with `docker compose up -d --no-deps market-pulse`. Stop the optional services with `docker compose --profile reader stop url-reader egress-proxy`. Remove the profile from `.env` to omit them on subsequent starts. Stopping the reader first also restores snippet fallback without waiting for a Market Pulse restart. No data migration is required.

## Architecture and trust boundaries

```text
Market Pulse     →  /run/reader/mcp.sock  →  url-reader
                                               ├── HTTPS via egress-proxy → public site
                                               └── disposable offline worker → plain text
```

- **Local MCP** uses stateless Streamable HTTP with one tool, `read_url`. The logical URL `http://localhost/mcp` travels over a Unix socket, with no TCP listener. The private named volume contains only the socket and a random token rotated at startup. Market Pulse mounts it read-only. Its process must be able to read the reader-owned directory and token. The image runs the reader as UID 10001. Only those two services share this volume.
- **Network isolation** keeps the reader off the application network. [Compose](../docker-compose.yml) uses an [isolated internal bridge](https://docs.docker.com/engine/network/port-publishing/#gateway-modes) for the proxy connection. The proxy binds to its internal alias. Both services receive only their explicit reader settings, with no root environment file, model keys, project bind mounts or Docker socket.
- **Destination checks** apply to the initial URL and each redirect. Only HTTPS on port 443 is eligible. Reject embedded credentials, suspicious query keys, IP literals and ambiguous hosts. The proxy validates each resolved IPv4 and IPv6 address before connecting numerically. TLS hostname and certificate checks remain in the reader. No fallback to a direct connection is permitted. Review [OWASP SSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) before changing this path.
- **Extraction** accepts HTML and plain text. It strips active elements, hidden content and common page clutter. Each page is parsed in a disposable Linux process using lxml with filesystem opens, new processes and networking blocked by seccomp. An unsupported sandbox fails closed. There is no JavaScript engine, login, PDF processing, link crawling or full-page cache.
- **Content remains untrusted.** Screening catches common challenges, credentials and prompt-injection patterns. It cannot establish that text is accurate or harmless. Keep excerpts in tool evidence, separate from instructions. Never render them directly as active markup. Existing model choices still apply, including any configured cloud routing. For local-only use, select a local chat and news model, disable cloud fallback and use SearXNG plus Yahoo Finance without supplemental hosted search.

## Contract and limits

The request accepts exactly one argument, for example `{"url":"https://example.org/"}`. A successful MCP `structuredContent` object contains `status` set to `ok`, `text`, `media_type`, `final_host` and `truncated`. An optional `title` and source-reported `published_at` may be present. A tool failure sets `isError` and returns only a category such as `{"status":"error","reason":"access_blocked"}`. See [the schemas](main/schemas.py) for the complete list.

| Constraint | Value |
| --- | --- |
| URL | 2,048 characters, 3 redirects |
| Download | 5 s connection timeout, 15 s per read including queue and extraction |
| Body | 2 MiB each for transferred and decompressed data |
| Output | 1,200 Unicode characters of text and up to 300 title characters |
| Parallelism | 4 active reads, 1 per host, 16 waiting. Excess requests return `busy` |
| Extraction worker | 96 MiB address space, 2 CPU seconds, 3 seconds elapsed |
| Containers | Reader 1 CPU and 512 MiB, proxy 0.5 CPU and 128 MiB |
| Market Pulse | 5 seconds total for chat enrichment, 30 seconds per news symbol within the existing workflow deadline |

The downloader checks site rules, paces reads and respects publisher backoff. Disallowed, unsupported, ambiguous, unavailable or oversized pages produce no partial text.

## Integration and maintenance

[Market Pulse enrichment](../market_pulse/main/llm/tools/search_enrichment.py) coalesces duplicate URLs within a request and preserves result order. It keeps a snippet if a page is shorter, off-topic, missing snippet figures or from a different host apart from a leading `www.`. News also checks the instrument and reporting day. Only the model input uses enriched copies. News API responses keep the original source fields. Chat finishes public reads before private retrieval. See the [Market Pulse guide](../docs/market-pulse.md) for workflow details.

### Diagnosing skipped pages

Use `docker compose --profile reader logs --since 10m url-reader market-pulse` to compare read outcomes with enrichment counts. An access refusal includes a fixed reason in the reader log. The MCP error stays `access_blocked`.

| Reader log reason | Meaning |
| --- | --- |
| `robots_disallowed` | The site's crawl rules disallow the requested path |
| `robots_http_403`, `robots_http_302` | The policy request was refused or redirected. The number is the actual HTTP status |
| `robots_content_type`, `robots_invalid` | The rules were not plain text or could not be parsed |
| `page_http_403` | The actual page request was refused. Other refusals include 401, 407 and 451 |
| `password_form`, `login_or_subscription` | The page requires sign-in or a subscription. A sign-in menu in discarded navigation or an inert template alone does not block a public article |
| `browser_challenge`, `access_denied` | The site returned a browser check or denial page |

Market Pulse logs aggregate fallback reasons per batch. `no_page` includes reader refusals and unavailable reads. `deadline` means the search ran out of reading time. A readable page can still lose to its snippet because it is shorter, lacks supporting figures or describes a different subject. These appear as `not_longer`, `missing_figures` or a mismatch reason. Counts are per search hit, so duplicates can share one reader request.

Frequent `destination_denied` results warrant a review of the exact allowed hosts and network exclusions. For `unavailable`, check the socket, proxy, DNS and worker startup. For `timeout` or `busy`, check host pacing and load before raising limits. Never log tokens, URLs, response bodies or full exception messages.

Update `requirements.in` and regenerate the lock in this directory with `uv pip compile requirements.in --python-version 3.12 --python-platform linux --no-annotate -o requirements.txt`. Review dependency and base image changes, rebuild and rerun the Linux test stage. Market Pulse has a separate dependency set and test suite.
