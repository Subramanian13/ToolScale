"""Composition root. Provider modules plug into generic runtime components here."""
import os
from dataclasses import dataclass

from integrations import directory
from integrations.paypal import catalogue as paypal
from integrations.paypal.mock import mount as mount_paypal
from integrations.paypal.outputs import sales_page

from .agent import Agent, OpenAIModel
from .demo import DemoModel
from .discovery import Discovery, EMBEDDING_MODEL, LocalModels, RERANK_MODEL
from .execution import Access, Executor, Integration
from .mock import MockServer
from .ranking import FROZEN_PROFILE, RankedDiscovery
from .registry import digest
from .store import Store
from .telemetry import configure

MODEL = "gpt-5.4-mini-2026-03-17"


@dataclass
class Runtime:
    store: Store
    mock: MockServer
    discovery: Discovery
    agent: Agent
    mode: str


def base_tools():
    return paypal.catalogue()+directory.catalogue()


def create_runtime(*, mode=None, model=None, models=None, store=None, seed=True):
    configure()
    store = store or Store()
    store.initialize()
    mock = MockServer()
    mount_paypal(mock)
    directory.mount(mock)
    models = models or LocalModels(os.getenv("TOOLSCALE_EMBEDDING",EMBEDDING_MODEL),
                                  os.getenv("TOOLSCALE_RERANKER",RERANK_MODEL))
    from dataclasses import replace
    shortlist=int(os.getenv("TOOLSCALE_SHORTLIST","6"))
    if os.getenv("TOOLSCALE_RETRIEVAL")=="baseline":
        discovery = Discovery(store,models,candidates=int(os.getenv("TOOLSCALE_CANDIDATES","30")),
                              rerank=int(os.getenv("TOOLSCALE_RERANK","20")),shortlist=shortlist)
    else:
        profile=replace(FROZEN_PROFILE,candidates=int(os.getenv("TOOLSCALE_CANDIDATES",FROZEN_PROFILE.candidates)),
                        rerank=int(os.getenv("TOOLSCALE_RERANK",FROZEN_PROFILE.rerank)))
        discovery=RankedDiscovery(store,models,profile,shortlist=shortlist)
    mode = mode or ("openai" if os.getenv("OPENAI_API_KEY") else "scripted-demo")
    driver = model or (OpenAIModel(os.getenv("TOOLSCALE_MODEL",MODEL)) if mode=="openai" else DemoModel())
    providers = {"paypal":Integration(sandbox_origin="https://api-m.sandbox.paypal.com",
                  credential_prefix="PAYPAL_SANDBOX", outputs={("GET","/v1/reporting/transactions"):sales_page}),
                 "directory":Integration(), "synthetic":Integration()}
    if seed:
        store.publish("demo",base_tools())
        seed_knowledge(store,models)
    return Runtime(store,mock,discovery,Agent(store,discovery,Executor(store,providers,mock.transport),driver),mode)


def seed_knowledge(store, models):
    chunks = []
    for source,section,content in paypal.DOCS:
        words = content.split()
        for start in range(0,len(words),100):
            chunk = " ".join(words[start:start+120])
            chunks.append({"id":digest([source,section,chunk]),"source":source,"section":section,"content":chunk})
    store.add_chunks("public",chunks,models.identity,models.encode([item["content"] for item in chunks]))


def demo_access(tenant="reviewer", actor="reviewer", environment="mock"):
    scopes = frozenset(scope for tool in base_tools() for scope in tool.scopes)
    return Access(tenant,actor,scopes,frozenset({"paypal","directory","synthetic"}),environment)
