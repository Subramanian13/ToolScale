"""Reviewer-facing API and optional static frontend."""
import asyncio
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .demo import PROMPTS
from .runtime import create_runtime, demo_access


class Message(BaseModel):
    message: str = Field(min_length=1,max_length=4000)
    request_id: str | None = Field(default=None,pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class Confirmation(BaseModel):
    approve: bool


def create_app(runtime=None, *, token=None, static=True):
    expected = token or os.getenv("TOOLSCALE_DEMO_TOKEN","toolscale-local-review")

    @asynccontextmanager
    async def lifespan(app):
        app.state.runtime = runtime or await asyncio.to_thread(create_runtime)
        yield

    app = FastAPI(title="ToolScale",lifespan=lifespan)

    def auth(authorization: str=Header(default="")):
        if not hmac.compare_digest(authorization.encode(),("Bearer "+expected).encode()):
            raise HTTPException(401,"Invalid reviewer credential")
        environment = "sandbox" if os.getenv("TOOLSCALE_SANDBOX")=="1" else "mock"
        return demo_access(environment=environment)

    def runtime_for():
        return app.state.runtime

    @app.get("/api/health")
    def health():
        return {"status":"ok","mode":runtime_for().mode}

    @app.get("/api/demos")
    def demos(access=Depends(auth)):
        return {"prompts":PROMPTS, "mode":runtime_for().mode, "environment":access.environment}

    @app.post("/api/runs")
    async def start(payload: Message,access=Depends(auth)):
        agent = runtime_for().agent
        identifier = agent.start(access,payload.message,run_id=payload.request_id)
        return await agent.advance(access,identifier)

    @app.get("/api/runs/{identifier}")
    def run(identifier: str,access=Depends(auth)):
        result = runtime_for().agent.public(access,identifier)
        if result is None:
            raise HTTPException(404)
        return result

    @app.post("/api/runs/{identifier}/resume")
    async def resume(identifier: str,access=Depends(auth)):
        if not runtime_for().agent.public(access,identifier):
            raise HTTPException(404)
        return await runtime_for().agent.advance(access,identifier)

    @app.post("/api/runs/{identifier}/reply")
    async def reply(identifier: str,payload: Message,access=Depends(auth)):
        if not runtime_for().agent.public(access,identifier):
            raise HTTPException(404)
        return await runtime_for().agent.advance(access,identifier,reply=payload.message)

    @app.post("/api/runs/{identifier}/confirmations/{confirmation_id}")
    async def confirm(identifier: str,confirmation_id: str,payload: Confirmation,access=Depends(auth)):
        current = runtime_for().agent.public(access,identifier)
        if current is None:
            raise HTTPException(404)
        if not current["confirmation"] or current["confirmation"]["id"]!=confirmation_id:
            raise HTTPException(409,"Confirmation is no longer pending")
        return await runtime_for().agent.advance(access,identifier,
                    confirmation={"id":confirmation_id,"approve":payload.approve})

    @app.get("/api/runs/{identifier}/events")
    def events(identifier: str,after: int=0,access=Depends(auth)):
        if not runtime_for().agent.public(access,identifier):
            raise HTTPException(404)
        return runtime_for().store.events(access,identifier,after)

    @app.get("/api/catalogue")
    def catalogue(access=Depends(auth)):
        from .execution import authorized
        return [{"id":tool.id,"version":tool.version,"title":tool.title,"category":tool.category,
                 "service":tool.service,"method":tool.method,"path":tool.path,"origin":tool.origin,
                 "synthetic":tool.synthetic,"mock_supported":tool.mock,"executable":authorized(tool,access)}
                for tool in runtime_for().store.tools("demo") if tool.service in access.services]

    @app.get("/api/evaluation")
    def evaluation(access=Depends(auth)):
        native = Path("artifacts/llm-benchmark-final/summary.json")
        if not native.is_file():
            native = Path("artifacts/llm-benchmark/summary.json")
        default = native.parent if native.is_file() else Path("artifacts/evaluation")
        output = Path(os.getenv("TOOLSCALE_RESULTS",str(default)))/"summary.json"
        retrieval = Path(os.getenv("TOOLSCALE_RETRIEVAL_RESULTS","artifacts/retrieval"))/"summary.json"
        dashboard = json.loads(output.read_text()) if output.is_file() else {"status":"unavailable","rows":[]}
        frozen = Path("artifacts/retrieval-frozen/heldout/summary.json")
        if output == native and frozen.is_file():
            measured = {row["size"]:row for row in json.loads(frozen.read_text())}
            for row in dashboard["rows"]:
                if row["strategy"]=="C" and row["size"] in measured:
                    metrics = measured[row["size"]]
                    row["recall_at_k"] = metrics["mean_r6"]
                    row["retrieval_cases"] = metrics["cases"]
            dashboard["retrieval_status"] = "completed"
            return dashboard
        if retrieval.is_file():
            data = json.loads(retrieval.read_text())
            if not dashboard["rows"]:
                return data
            by_key = {(row["size"],row["strategy"]):row for row in data["rows"]}
            for row in dashboard["rows"]:
                matched = by_key.get((row["size"],row["strategy"]))
                if matched:
                    for field in ("recall_at_k","retrieval_cases","retrieval_p50_ms","retrieval_p95_ms"):
                        row[field] = matched[field]
            dashboard["retrieval_status"] = data["status"]
        return dashboard

    path = Path("frontend/dist")
    if static and path.is_dir():
        app.mount("/", StaticFiles(directory=path,html=True),name="frontend")
    return app


app = create_app()
