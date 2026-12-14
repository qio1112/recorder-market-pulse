import asyncio
import socket
from unittest.mock import AsyncMock

import pytest

from main.fetcher.proxy import connect_host, open_public, serve_client
from main.security.destination_policy import DestinationPolicy

POLICY = DestinationPolicy("allowlist", frozenset({"example.org"}), ())
CONNECT = b"CONNECT example.org:443 HTTP/1.1\r\nHost: example.org:443\r\n\r\n"


def test_connect_for_permitted_origin_only():
    assert connect_host(CONNECT, POLICY) == "example.org"
    for data in [
        CONNECT.replace(b"CONNECT", b"GET"), CONNECT.replace(b"443", b"80"),
        CONNECT.replace(b"example.org", b"other.example.org"),
        CONNECT.replace(b"example.org", b"other.example.org", 1),
        CONNECT.replace(b"\r\n\r\n", b"\r\nContent-Length: 10\r\n\r\n"),
    ]:
        with pytest.raises(ValueError, match="destination_denied"):
            connect_host(data, POLICY)


def test_all_dns_answers_checked_and_rechecked_before_numeric_connection(monkeypatch):
    async def exercise():
        v4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        v6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fd00::1", 443, 0, 0))
        resolve = AsyncMock(side_effect=[[v4], [v4, v6], []])
        connect = AsyncMock()
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        monkeypatch.setattr(asyncio, "open_connection", connect)
        await open_public("example.org", POLICY)
        with pytest.raises(ValueError, match="destination_denied"):
            await open_public("example.org", POLICY)
        with pytest.raises(OSError):
            await open_public("example.org", POLICY)
        assert resolve.await_count == 3
        assert resolve.await_args.args == ("example.org.", 443)
        connect.assert_awaited_once_with("93.184.216.34", 443, flags=socket.AI_NUMERICHOST)

    asyncio.run(exercise())


def test_denied_target_never_opens_tunnel(monkeypatch):
    class Client:
        closed = False

        def write(self, data):
            self.data = data

        def close(self):
            self.closed = True

    async def exercise():
        connect = AsyncMock()
        monkeypatch.setattr(asyncio, "open_connection", connect)
        reader = asyncio.StreamReader()
        reader.feed_data(CONNECT.replace(b"example.org", b"other.example.org"))
        writer = Client()
        await serve_client(reader, writer, POLICY, asyncio.Semaphore(1))
        assert writer.closed and writer.data.startswith(b"HTTP/1.1 403")
        connect.assert_not_called()

    asyncio.run(exercise())
