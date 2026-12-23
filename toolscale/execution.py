"""Only this module turns model-proposed operations into HTTP requests."""
import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from jsonschema import Draft202012Validator, FormatChecker
from opentelemetry import trace

from .registry import digest

TRACER = trace.get_tracer("toolscale.execution")
VALIDATOR = FormatChecker()


@dataclass(frozen=True)
class Access:
    tenant: str
    actor: str
    scopes: frozenset[str]
    services: frozenset[str]
    environment: str = "mock"


@dataclass(frozen=True)
class Integration:
    mock_origin: str = "http://mock.toolscale"
    sandbox_origin: str | None = None
    oauth_path: str = "/v1/oauth2/token"
    credential_prefix: str | None = None
    outputs: dict = field(default_factory=dict)


def authorized(tool, access):
    enabled = tool.mock if access.environment == "mock" else (
        tool.sandbox if access.environment == "sandbox" else False)
    return (tool.reviewed and enabled and tool.service in access.services
            and set(tool.scopes) <= access.scopes)


def validate(schema, instance):
    error = next(Draft202012Validator(schema, format_checker=VALIDATOR).iter_errors(instance), None)
    if error:
        return {"rule": error.validator, "path": list(error.absolute_path),
                "missing": [key for key in error.validator_value if key not in error.instance]
                if error.validator == "required" else []}
    return None


def render(path, arguments):
    def substitute(match):
        value = str(arguments[match[1]])
        if value in {".", ".."} or re.search(r"[/\\%?#\x00-\x20]", value):
            raise ValueError("Invalid route component")
        return quote(value, safe="")
    return re.sub(r"\{([^{}]+)\}", substitute, path)


class Executor:
    def __init__(self, store, integrations, mock_transport):
        self.store = store
        self.integrations = integrations
        self.mock_transport = mock_transport
        self.tokens = {}
        self.token_lock = asyncio.Lock()

    async def oauth(self, client, access, tool, integration, origin):
        if access.environment == "mock" or tool.auth == "none":
            return {}
        account = re.sub(r"[^A-Z0-9]", "_", access.tenant.upper())
        prefix = f"{integration.credential_prefix}_{account}"
        key = (access.tenant, tool.service, origin)
        async with self.token_lock:
            entry = self.tokens.get(key)
            if entry and entry[1] > time.monotonic():
                return {"Authorization": "Bearer " + entry[0]}
            identifier, secret = os.getenv(prefix+"_CLIENT_ID"), os.getenv(prefix+"_CLIENT_SECRET")
            if not identifier or not secret:
                raise ValueError("Sandbox credential is unavailable for this tenant")
            response = await client.post(origin+integration.oauth_path, auth=(identifier, secret),
                                         data={"grant_type":"client_credentials"})
            response.raise_for_status()
            token = response.json()
            self.tokens[key] = (token["access_token"], time.monotonic()+max(0, token["expires_in"]-30))
            return {"Authorization":"Bearer "+token["access_token"]}

    def _client(self, access, integration):
        if access.environment == "mock":
            return integration.mock_origin, httpx.AsyncClient(transport=self.mock_transport,
                timeout=5, follow_redirects=False, trust_env=False)
        if access.environment == "sandbox" and integration.sandbox_origin:
            return integration.sandbox_origin, httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False)
        raise ValueError("Integration environment is unavailable")

    async def reconcile(self, access, tool, arguments, run_id, lookup_allowed):
        policy = tool.reconcile
        if not policy or not lookup_allowed:
            return {"status":"needs_review", "reason":"write_outcome_uncertain"}
        integration = self.integrations[tool.service]
        origin, client = self._client(access, integration)
        try:
            async with client:
                headers = await self.oauth(client, access, tool, integration, origin)
                if access.environment == "mock":
                    headers.update({"X-Mock-Tenant":access.tenant, "X-Mock-Run":run_id})
                response = await client.get(origin+render(policy["path"], arguments), headers=headers)
                if response.is_success and response.json().get(policy["field"]) in policy["values"]:
                    return {"status":"ok", "data":response.json(), "reconciled":True}
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return {"status":"needs_review", "reason":"write_outcome_uncertain"}

    @TRACER.start_as_current_span("execute_operation")
    async def execute(self, access, tool, arguments, run_id, step_id, *, approval=None, lookup_allowed=False):
        if (not authorized(tool, access) or tool.service not in self.integrations
                or self.store.run(access,run_id) is None):
            return {"status":"denied", "reason":"operation_not_authorized"}
        if error := validate(tool.arguments, arguments):
            return {"status":"invalid", "validation":error}
        try:
            route = render(tool.path, arguments)
        except ValueError:
            return {"status":"invalid", "reason":"invalid_path_component"}

        fingerprint = digest([access.tenant, access.actor, access.environment, tool.id, tool.version, arguments])
        previous = self.store.step(access, run_id, step_id)
        if previous and previous["data"]["fingerprint"] != fingerprint:
            return {"status":"denied", "reason":"step_fingerprint_mismatch"}
        if previous and previous["status"] == "recorded":
            return previous["data"]["result"]
        if tool.confirmed and approval != fingerprint:
            return {"status":"confirmation_required", "fingerprint":fingerprint}

        step = {"fingerprint":fingerprint, "tool":tool.id, "version":tool.version,
                "idempotency_key":digest([run_id,step_id,fingerprint])[:32]}
        if previous and previous["status"] == "dispatching" and tool.effect == "write":
            result = await self.reconcile(access, tool, arguments, run_id, lookup_allowed)
        else:
            self.store.save_step(access, run_id, step_id, "dispatching", step)
            result = await self._send(access, tool, arguments, route, run_id, step, lookup_allowed)
        self.store.save_step(access, run_id, step_id, "recorded", {**step, "result":result})
        return result

    async def _send(self, access, tool, arguments, route, run_id, step, lookup_allowed):
        integration = self.integrations[tool.service]
        origin, client = self._client(access, integration)
        query = {key:value for key,value in arguments.items()
                 if key != "body" and "{"+key+"}" not in tool.path}
        async with client:
            try:
                headers = await self.oauth(client, access, tool, integration, origin)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                return {"status":"failed", "reason":"integration_authentication_failed"}
            if access.environment == "mock":
                headers.update({"X-Mock-Tenant":access.tenant, "X-Mock-Run":run_id})
            if tool.idempotency_header:
                headers[tool.idempotency_header] = step["idempotency_key"]
            for attempt in range(3 if tool.effect == "read" else 1):
                started = time.monotonic()
                response = None
                try:
                    response = await client.request(tool.method, origin+route, params=query,
                                                    json=arguments.get("body"), headers=headers)
                except httpx.RequestError:
                    pass
                self.store.event(access, run_id, {"type":"http", "tool":tool.id, "attempt":attempt+1,
                    "status_code":response.status_code if response is not None else None,
                    "duration_ms":round(1000*(time.monotonic()-started), 2)})
                if response is not None and response.is_success:
                    try:
                        data = response.json() if response.content else None
                        if not validate(tool.response, data):
                            transform = integration.outputs.get((tool.method,tool.path))
                            if transform:
                                data = transform(data)
                            return {"status":"ok", "data":data, "http_status":response.status_code}
                    except (ValueError, TypeError):
                        pass
                    if tool.effect == "read":
                        return {"status":"failed", "reason":"invalid_service_response"}
                transient = response is None or response.status_code in {429,500,502,503,504}
                if tool.effect == "write":
                    if transient or (response is not None and response.is_success):
                        return await self.reconcile(access, tool, arguments, run_id, lookup_allowed)
                    break
                if not transient or attempt == 2:
                    break
                delay = (attempt+1)*0.1
                if response is not None and (header := response.headers.get("Retry-After", "")):
                    if header.isdecimal():
                        delay = int(header)
                    if delay > 2:
                        break
                await asyncio.sleep(delay)
        return {"status":"failed", "reason":"upstream_failure",
                "http_status":response.status_code if response is not None else None}
