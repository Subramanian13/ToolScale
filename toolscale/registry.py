"""Canonical registry contracts. Imported requests are inert until reviewed."""
import hashlib
import json
import re
from collections import Counter
from functools import cached_property
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, model_validator

METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def normalized_route(path):
    return re.sub(r"\{[^{}]+\}", "{}", path.rstrip("/") or "/")


class Tool(BaseModel):
    model_config = ConfigDict(frozen=True)
    service: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    category: str
    title: str
    method: str
    path: str
    description: str = ""
    origin: str = "custom"
    provenance: str = ""
    aliases: list[str] = Field(default_factory=list)
    arguments: dict | None = None
    response: dict | None = None
    scopes: list[str] = Field(default_factory=list)
    auth: str = "none"
    effect: str = "unknown"
    confirmed: bool = False
    mock: bool = False
    sandbox: bool = False
    synthetic: bool = False
    reviewed: bool = False
    idempotency_header: str | None = None
    idempotency_seconds: int | None = Field(default=None, gt=0)
    reconcile: dict | None = None
    dependencies: dict[str, str] = Field(default_factory=dict)
    pagination: dict | None = None

    @model_validator(mode="after")
    def check_contract(self):
        if self.method.lower() not in METHODS:
            raise ValueError("Unsupported HTTP method")
        if not self.path.startswith("/") or self.path.startswith("//") or any(
            char in self.path for char in "?#\\\r\n"
        ) or ".." in self.path.split("/"):
            raise ValueError("Operation must use a relative URL path")
        if self.reviewed:
            if self.arguments is None or self.response is None or self.effect not in {"read", "write"}:
                raise ValueError("Reviewed operations require schemas and a side-effect classification")
            if not self.scopes or self.auth not in {"none", "oauth_client_credentials"}:
                raise ValueError("Reviewed operations require scopes and an authentication policy")
            if self.effect == "write" and not self.confirmed:
                raise ValueError("Reviewed writes require confirmation")
            for schema in (self.arguments, self.response):
                Draft202012Validator.check_schema(schema)
                validate_local_refs(schema, schema)
            parameters = re.findall(r"\{([^{}]+)\}", self.path)
            if not set(parameters) <= set(self.arguments.get("required", [])):
                raise ValueError("Path parameters require validated arguments")
        return self

    @cached_property
    def id(self):
        return digest([self.service, self.method.upper(), normalized_route(self.path)])[:24]

    @cached_property
    def version(self):
        return digest(self.model_dump())[:20]

    @cached_property
    def name(self):
        stem = re.sub(r"[^a-z0-9_]", "_", f"{self.service}_{self.title.lower()}")[:37]
        return f"{stem}_{self.id[:10]}_{self.version[:8]}"

    @cached_property
    def document(self):
        fields = " ".join((self.arguments or {}).get("properties", {}))
        return " ".join([self.title, self.service, self.category, self.method, self.path,
                         self.description, *self.aliases, fields])

    def function(self):
        parameters = {**self.arguments, "additionalProperties": False}
        return {"type": "function", "name": self.name,
                "description": f"{self.title}. {self.description}"[:1000],
                "parameters": parameters, "strict": False}


def validate_local_refs(node, root):
    if isinstance(node, list):
        for member in node:
            validate_local_refs(member, root)
    if isinstance(node, dict):
        reference = node.get("$ref")
        if reference is not None:
            resolve_pointer(root, reference)
        for value in node.values():
            validate_local_refs(value, root)


def resolve_pointer(document, reference):
    if not reference.startswith("#/"):
        raise ValueError(f"External schema reference is disabled: {reference}")
    for piece in reference[2:].split("/"):
        document = document[piece.replace("~1", "/").replace("~0", "~")]
    return document


def postman_tools(collection, service, source):
    """Count request leaves separately from unique method/route identities."""
    routes = {}
    statistics = Counter()

    def visit(items, folders):
        for item in items:
            if "item" in item:
                visit(item["item"], (*folders, item["name"]))
            request = item.get("request")
            if not isinstance(request, dict):
                if request:
                    statistics["unsupported_request_leaves"] += 1
                continue
            statistics["request_leaves"] += 1
            url = request.get("url", "")
            url = url if isinstance(url, str) else url.get("raw", "")
            method = request.get("method", "").upper()
            url = re.sub(r"^\{\{[^{}]+\}\}", "", url)
            path = urlsplit(url).path
            path = re.sub(r"\{\{([^{}]+)\}\}|(?<=/):([\w-]+)", lambda m: "{" + (m[1] or m[2]) + "}", path)
            if method.lower() not in METHODS or not path.startswith("/"):
                statistics["unresolved_request_leaves"] += 1
                continue
            description = request.get("description") or ""
            if isinstance(description, dict):
                description = description.get("content", "")
            try:
                tool = Tool(service=service, category=" / ".join(folders), title=item["name"],
                            method=method, path=path, description=description[:4000],
                            origin="postman", provenance=source)
            except ValueError:
                statistics["unresolved_request_leaves"] += 1
                continue
            if tool.id in routes:
                statistics["duplicate_request_leaves"] += 1
            else:
                routes[tool.id] = tool

    visit(collection.get("item", []), ())
    return list(routes.values()), {"unique_operations": len(routes), **statistics}


def openapi_tools(document, service, source):
    """Import operation metadata and schema fragments for explicit enrichment."""
    def dereference(node, trail=()):
        if isinstance(node, list):
            return [dereference(value, trail) for value in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = node["$ref"]
            if ref in trail:
                raise ValueError(f"Recursive reference requires enrichment: {ref}")
            return dereference(resolve_pointer(document, ref), (*trail, ref))
        return {key: dereference(value, trail) for key, value in node.items()}

    for path, item in document.get("paths", {}).items():
        for method, operation in item.items():
            if method not in METHODS:
                continue
            schemas = {}
            try:
                parameters = { (p["in"], p["name"]): p for raw in
                    [*item.get("parameters", []), *operation.get("parameters", [])]
                    if (p := dereference(raw))["in"] in {"path", "query"} }
                properties = {p["name"]: p.get("schema", {}) for p in parameters.values()}
                required = [p["name"] for p in parameters.values() if p.get("required")]
                body = dereference(operation.get("requestBody", {}))
                if content := body.get("content", {}).get("application/json", {}).get("schema"):
                    properties["body"] = content
                    if body.get("required"):
                        required.append("body")
                schemas["arguments"] = {"type": "object", "properties": properties,
                                        "required": required, "additionalProperties": False}
                for status, response in operation.get("responses", {}).items():
                    if str(status).startswith("2"):
                        content = dereference(response).get("content", {})
                        if schema := content.get("application/json", {}).get("schema"):
                            schemas["response"] = schema
                            break
            except (KeyError, ValueError, TypeError):
                pass
            yield Tool(service=service, category=" / ".join(operation.get("tags", [])),
                       title=operation.get("summary") or operation.get("operationId") or path,
                       method=method.upper(), path=path, description=operation.get("description", ""),
                       origin="openapi", provenance=source, **schemas)
