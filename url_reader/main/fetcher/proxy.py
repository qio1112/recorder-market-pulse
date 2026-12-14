"""CONNECT-only proxy on the reader's isolated network.

Only this process has an uplink. It resolves a destination once per tunnel,
checks the complete answer set and connects using a numeric address. TLS
still runs end-to-end between the reader and the original hostname.
"""

import asyncio
import os
import socket

import h11

from main.security.destination_policy import DestinationPolicy


def connect_host(data: bytes, policy: DestinationPolicy) -> str:
    parser = h11.Connection(h11.SERVER)
    parser.receive_data(data)
    request = parser.next_event()
    if not isinstance(request, h11.Request) or request.method != b"CONNECT":
        raise ValueError("destination_denied")
    headers = dict(request.headers)
    if (headers.get(b"host") != request.target or b"transfer-encoding" in headers
            or b"content-length" in headers):
        raise ValueError("destination_denied")
    host, _, port = request.target.decode("ascii").rpartition(":")
    if port != "443":
        raise ValueError("destination_denied")
    return policy.check_host(host)


async def open_public(host: str, policy: DestinationPolicy):
    # The absolute DNS name bypasses resolver search domains. Validate every
    # answer before attempting any connection, including alternate families.
    records = await asyncio.get_running_loop().getaddrinfo(
        host + ".", 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    addresses = dict.fromkeys(policy.check_address(address[0]) for *_, address in records)
    for address in addresses:
        try:
            return await asyncio.open_connection(str(address), 443, flags=socket.AI_NUMERICHOST)
        except OSError:
            continue
    raise OSError("No reachable public address")


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def _tunnel(client_in, client_out, remote_in, remote_out):
    streams = [
        asyncio.create_task(_relay(client_in, remote_out)),
        asyncio.create_task(_relay(remote_in, client_out)),
    ]
    try:
        await asyncio.wait(streams, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for stream in streams:
            stream.cancel()
        await asyncio.gather(*streams, return_exceptions=True)


async def serve_client(reader, writer, policy: DestinationPolicy, slots: asyncio.Semaphore):
    upstream = None
    try:
        if slots.locked():
            writer.write(b"HTTP/1.1 503 Busy\r\n\r\n")
            return
        async with slots, asyncio.timeout(15):
            try:
                async with asyncio.timeout(5):
                    host = connect_host(await reader.readuntil(b"\r\n\r\n"), policy)
                    response, upstream = await open_public(host, policy)
            except (h11.RemoteProtocolError, ValueError, asyncio.LimitOverrunError):
                writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                return
            except OSError:
                writer.write(b"HTTP/1.1 502 Unavailable\r\n\r\n")
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await _tunnel(reader, writer, response, upstream)
    except (OSError, asyncio.IncompleteReadError):
        pass  # Peer disconnect, transport failure or tunnel deadline.
    finally:
        if upstream is not None:
            upstream.close()
        writer.close()


async def main():
    policy = DestinationPolicy.from_env()
    slots = asyncio.Semaphore(8)
    server = await asyncio.start_server(
        lambda reader, writer: serve_client(reader, writer, policy, slots),
        os.getenv("URL_READER_PROXY_BIND", "0.0.0.0"), 3128, limit=8192,
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
