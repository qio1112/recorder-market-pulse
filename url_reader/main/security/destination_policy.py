"""Destination policy shared by the reader and the proxy that opens the socket."""

import ipaddress
import os
from dataclasses import dataclass

import idna

# Explicitly exclude transition / special-use ranges whose is_global classification
# differs across Python releases. IPv6 is restricted to allocated unicast space.
_SPECIAL = tuple(map(ipaddress.ip_network, (
    "192.0.0.0/24", "192.88.99.0/24", "2001::/23", "2002::/16", "3fff::/20",
)))
_UNICAST_V6 = ipaddress.ip_network("2000::/3")
Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def normalize_host(host: str) -> str:
    try:
        name = idna.encode(host, uts46=True, std3_rules=True).decode("ascii").lower()
    except idna.IDNAError:
        raise ValueError("invalid_url") from None
    # A DNS name must have a non-numeric public suffix. This also rules out
    # shortened, octal and hexadecimal address forms accepted by some resolvers.
    suffix = name.rsplit(".", 1)[-1]
    if ("." not in name or not suffix or not suffix[0].isalpha()
            or suffix in {"internal", "localhost", "local", "onion", "arpa", "lan", "home"}):
        raise ValueError("destination_denied")
    return name


@dataclass(frozen=True)
class DestinationPolicy:
    mode: str
    hosts: frozenset[str]
    deny: tuple[Network, ...]

    @classmethod
    def from_env(cls):
        mode = os.getenv("URL_READER_MODE", "disabled")
        if mode not in {"disabled", "allowlist", "public_https"}:
            raise ValueError("Invalid URL_READER_MODE")
        hosts = frozenset(
            normalize_host(host.strip()) for host in os.getenv("URL_READER_ALLOWED_HOSTS", "").split(",")
            if host.strip()
        )
        deny = tuple(
            ipaddress.ip_network(network.strip())
            for network in os.getenv("URL_READER_DENY_CIDRS", "").split(",") if network.strip()
        )
        return cls(mode, hosts, deny)

    def check_host(self, host: str) -> str:
        name = normalize_host(host)
        if self.mode == "public_https" or (self.mode == "allowlist" and name in self.hosts):
            return name
        raise ValueError("destination_denied")

    def check_address(self, address: str) -> Address:
        ip = ipaddress.ip_address(address)
        if (
            not ip.is_global or ip.is_multicast or ip.is_reserved
            or (ip.version == 6 and ip not in _UNICAST_V6)
            or any(ip in block for block in (*_SPECIAL, *self.deny))
        ):
            raise ValueError("destination_denied")
        return ip
