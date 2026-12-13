"""Expose safe model metadata and select a request-local provider chain."""

import asyncio

import httpx

from main.llm.schemas import ModelRoute, NewsRoute


class UnknownModel(ValueError):
    pass


def choose(providers, route: ModelRoute | None):
    catalog = {p.key: p for p in providers if p.key}
    if not catalog and route is None:
        return providers
    route = route or ModelRoute()
    keys = [route.primary]
    if route.fallback == "auto":
        if isinstance(route, NewsRoute):
            # Paid summaries require an explicit cloud model selection.
            keys.extend(["local", "localBackup"])
        else:
            keys.extend(
                ["gpt-6-luna", "localBackup"] if route.primary == "local" else ["local", "localBackup"]
            )
    elif route.fallback != "none":
        keys.append(route.fallback)
    try:
        return [catalog[key] for key in dict.fromkeys(keys)]
    except KeyError as exc:
        raise UnknownModel("Unknown model selection") from exc


async def models(providers):
    # Never generate paid completions to populate a selector.
    async def discover(client, url, token):
        try:
            res = await client.get(
                url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {token}"}
            )
            res.raise_for_status()
            return [item["id"] for item in res.json()["data"] if item.get("id")]
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return []

    endpoints = {(p.base_url, p.api_key) for p in providers if p.resolve_local_model}
    async with httpx.AsyncClient(timeout=2.5) as client:
        found = await asyncio.gather(*(discover(client, *e) for e in endpoints))
    ids = dict(zip(endpoints, found))
    result = []
    for p in providers:
        if not p.key:
            continue
        name, available = p.model, p.enabled
        if p.resolve_local_model:
            local = ids[(p.base_url, p.api_key)]
            if name == "local-model" and local:
                name = local[0]
            available = name in local
        result.append(dict(id=p.key, name=name, local=p.resolve_local_model, available=available))
    return result
