"""Decides which server a website address may lead to."""

import ipaddress
import socket
from typing import Any

import httpx

from ragitup.sources.origin import SourceError

# These wrap an IPv4 address, which could be a private one.
_TRANSLATED = [ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16")]


def pinned_request(url: str, private_sites: tuple[str, ...]) -> tuple[httpx.URL, dict[str, Any]]:
    """Return an address with the IP instead of the host name, and the options it needs.

    Looking up the name again for the connection could give another, unchecked IP.
    """
    try:
        named = httpx.URL(url)
        host = named.raw_host.decode()
    except httpx.InvalidURL as error:
        raise SourceError("The server could not be reached.") from error
    address = checked_address(host, private_sites)
    # Without "close", websites that share an IP could also share an encrypted connection.
    headers = {"Host": named.netloc.decode(), "Connection": "close"}
    options = {"headers": headers, "extensions": {"sni_hostname": host}}
    return named.copy_with(host=address), options


def checked_address(host: str, private_sites: tuple[str, ...]) -> str:
    """Return an IP address of a server. Raise SourceError if it has one that is not allowed."""
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(entry[4][0]) for entry in found]
    except (OSError, ValueError) as error:
        raise SourceError("The server could not be reached.") from error
    if host not in private_sites and not all(_is_public(address) for address in addresses):
        raise SourceError(
            "This address is not on the public internet. Whoever runs RagItUp can allow it with"
            " the setting RAGITUP_PRIVATE_SITES."
        )
    # IPv4 first, because containers often have no IPv6.
    return str(min(addresses, key=lambda address: address.version))


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            address = address.ipv4_mapped
        elif any(address in network for network in _TRANSLATED):
            return False
    return address.is_global and not address.is_multicast
