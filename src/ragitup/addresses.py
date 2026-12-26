"""Checks the address of a service that the admin connects."""

import ipaddress
import re
import socket

import httpx

from ragitup.forms import FormError

MAX_URL = 2000
# Where cloud machines read their own credentials. The usual one, 169.254.169.254, is link-local.
_METADATA = {ipaddress.ip_address("fd00:ec2::254"), ipaddress.ip_address("100.100.100.200")}
# Wraps an IPv4 address. Some networks reach every IPv4 server this way, so look inside it.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def valid_address(text: str, example: str) -> str:
    """Return the address of a service that the admin chooses, without a slash at the end.

    Private addresses are allowed, because such services often run on the same machine.
    """
    text = text.strip().rstrip("/")
    problem = FormError(f"Enter an address such as {example}.")
    if len(text) > MAX_URL or not re.fullmatch(r"https?://[!-~]+", text):
        raise problem
    try:
        url = httpx.URL(text)
    except httpx.InvalidURL as error:
        raise problem from error
    if not url.host or url.userinfo or "?" in text or "#" in text:
        raise problem
    try:
        # Not url.host, which can lead Python to another server than the one httpx connects to.
        addresses = _look_up(url.raw_host.decode("ascii"))
    except UnicodeError as error:
        raise problem from error
    if any(_is_forbidden(address) for address in addresses):
        raise FormError("This address cannot be used.")
    return text


def _look_up(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    # shortcut: checked when saving, not for each request, so a name that later leads elsewhere
    # is not noticed. Pin the IP as in sources/network.py when others than the admin can save one.
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []  # The connection test that follows explains it.
    return [ipaddress.ip_address(str(entry[4][0]).partition("%")[0]) for entry in found]


def _is_forbidden(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address in _NAT64:
            address = ipaddress.IPv4Address(address.packed[-4:])
        else:
            address = address.ipv4_mapped or address.sixtofour or address
    return (
        address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address in _METADATA
    )
