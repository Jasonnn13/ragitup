"""Talks to Langfuse, in the OpenTelemetry format (OTLP as JSON)."""

import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from ragitup.tracing.trace import Step, Trace


class LangfuseError(Exception):
    """Langfuse could not be used. The message is shown on the page."""


class Langfuse:
    def __init__(self, http: httpx.Client, host: str, public_key: str, secret_key: str) -> None:
        self._http = http
        self._host = host
        # Accepted by old and new servers, with the public key or the project ID as the name.
        self._auth = httpx.BasicAuth(public_key, secret_key)

    def project(self) -> str:
        """Return the name of the project that the keys belong to."""
        try:
            projects = self._request("GET", "/api/public/projects").json()["data"]
            return str(projects[0]["name"])
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LangfuseError("No Langfuse project was found at this address.") from error

    def send(self, trace: Trace) -> None:
        # Without this version, a trace can take ten minutes to appear.
        headers = {"x-langfuse-ingestion-version": "4"}
        path = "/api/public/otel/v1/traces"
        self._request("POST", path, headers=headers, json=payload(trace))

    def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = self._http.request(
                method, self._host + path, auth=self._auth, timeout=15, **options
            )
        except httpx.HTTPError as error:
            raise LangfuseError("Langfuse could not be reached. Check the address.") from error
        if response.status_code in {401, 403}:
            raise LangfuseError(
                "Langfuse did not accept these keys. Check them, and that the address is the one"
                " of your region."
            )
        if response.status_code == 404:
            raise LangfuseError(
                "Langfuse was not found at this address, or its version is older than 3.22."
            )
        if not response.is_success:
            raise LangfuseError(f"Langfuse answered with an error (HTTP {response.status_code}).")
        return response


def payload(trace: Trace) -> dict[str, Any]:
    root = trace.steps[0]
    # Langfuse finds and groups steps by these, so every step carries them.
    shared = {"langfuse.trace.name": root.name}
    if trace.conversation:
        shared["langfuse.session.id"] = trace.conversation
    shared |= {f"langfuse.trace.metadata.{name}": text for name, text in trace.details.items()}
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attributes({"service.name": "ragitup"})},
                "scopeSpans": [
                    {
                        "scope": {"name": "ragitup"},
                        "spans": [_span(trace.id, step, shared) for step in trace.steps],
                    }
                ],
            }
        ]
    }


def _span(trace_id: str, step: Step, shared: dict[str, str]) -> dict[str, Any]:
    prefix = "langfuse.observation."
    values = shared | {f"{prefix}type": step.type}
    if step.input is not None:
        values[f"{prefix}input"] = _text(step.input)
    if step.output is not None:
        values[f"{prefix}output"] = _text(step.output)
    if step.model:
        values[f"{prefix}model.name"] = step.model
    if step.options:
        values[f"{prefix}model.parameters"] = _text(dict(step.options))
    if step.first_output:
        first = datetime.fromtimestamp(step.first_output / 1e9, UTC)
        values[f"{prefix}completion_start_time"] = first.isoformat().replace("+00:00", "Z")
    if step.error:
        values |= {f"{prefix}level": "ERROR", f"{prefix}status_message": step.error}
    span = {
        "traceId": trace_id,
        "spanId": step.id,
        "name": step.name,
        "kind": 1,
        "startTimeUnixNano": str(step.started),
        "endTimeUnixNano": str(step.ended or time.time_ns()),
        "attributes": _attributes(values),
        "status": {"code": 2, "message": step.error} if step.error else {},
    }
    return span | ({"parentSpanId": step.parent_id} if step.parent_id else {})


def _attributes(values: dict[str, str]) -> list[dict[str, Any]]:
    return [{"key": key, "value": {"stringValue": value}} for key, value in values.items()]


def _text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
