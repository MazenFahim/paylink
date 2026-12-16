from collections.abc import Awaitable, Callable
from typing import Any
import httpx

# Execute an async HTTP call using either an injected shared client or a scoped client.
async def send_http_request(
    *,
    method: str,
    url: str,
    timeout_seconds: float,
    http_client: httpx.AsyncClient | None = None,
    **kwargs: Any,
) -> httpx.Response:
    timeout = httpx.Timeout(timeout_seconds)
    if http_client is not None:
        return await http_client.request(method, url, timeout=timeout, **kwargs)
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.request(method, url, **kwargs)


# Extract a required customer input field from the request dictionary.
def require_input_field(
    customer_inputs: dict[str, str],
    candidates: tuple[str, ...],
    field_label: str,
) -> str:
    for key in candidates:
        value = customer_inputs.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise ValueError(f"Missing required biller input: {field_label}")
