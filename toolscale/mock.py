"""Stateful HTTP simulator. Provider routes are mounted by integration factories."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse


@dataclass
class Fixture:
    invoices: dict = field(default_factory=lambda: {
        "INV-DEMO":{"id":"INV-DEMO","status":"DRAFT"},
        "INV-SENT":{"id":"INV-SENT","status":"SENT"}})
    orders: dict = field(default_factory=lambda: {"ORDER-DEMO":{"id":"ORDER-DEMO","status":"APPROVED"}})
    payouts: dict = field(default_factory=dict)
    capture: dict = field(default_factory=lambda: {"CAP-DEMO":{"id":"CAP-DEMO","status":"COMPLETED",
                                                              "amount":{"value":"50.00","currency_code":"USD"}}})
    counters: Counter = field(default_factory=Counter)
    receipts: dict = field(default_factory=dict)


class MockServer:
    def __init__(self):
        self.app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        self.states = defaultdict(Fixture)
        self.faults = {}
        self.record_requests = False
        self.requests = defaultdict(list)
        self.attempts = Counter()
        self.transport = httpx.ASGITransport(app=self.app)

        @self.app.middleware("http")
        async def inject_failure(request: Request, call_next):
            run_id = request.headers.get("X-Mock-Run")
            key = (run_id, request.method, request.url.path)
            self.attempts[key] += 1
            fault = self.faults.get(key)
            if fault == "rate_limit_once" and self.attempts[key] == 1:
                return JSONResponse({"error":"rate limited"}, 429, headers={"Retry-After":"0"})
            if fault == "unavailable":
                return JSONResponse({"error":"unavailable"}, 503)
            if self.record_requests:
                body = await request.json() if request.headers.get("content-type") == "application/json" else None
                self.requests[run_id].append({"method":request.method,"path":request.url.path,
                                              "query":dict(request.query_params),"body":body})
            response = await call_next(request)
            if fault == "committed_then_lost" and self.attempts[key] == 1:
                return JSONResponse({"error":"response lost"}, 504)
            return response

    def state(self, request):
        return self.states[request.headers["X-Mock-Tenant"]]
