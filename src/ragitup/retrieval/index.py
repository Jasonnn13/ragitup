import httpx


def is_reachable(client: httpx.Client, qdrant_url: str) -> bool:
    try:
        return client.get(f"{qdrant_url}/readyz", timeout=2).is_success
    except httpx.HTTPError:
        return False
