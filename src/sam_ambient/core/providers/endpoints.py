"""Syntax checks shared by the local adapter and saved-route boundaries."""

from ipaddress import ip_address
from urllib.parse import urlsplit


def is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def is_local_provider_url(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        _ = parts.port
        return (
            parts.scheme in {"http", "https"}
            and is_loopback_host(parts.hostname or "")
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        return False
