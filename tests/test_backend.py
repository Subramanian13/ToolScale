import asyncio
import re
import uuid

import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient

from integrations.paypal.catalogue import catalogue
from toolscale.agent import Final, Turn
from toolscale.api import create_app
from toolscale.execution import Access, authorized
from toolscale.registry import openapi_tools, postman_tools
from toolscale.runtime import create_runtime, demo_access


class FixtureModels:
    identity = "test-only-vectorizer"

    def encode(self,texts):
        return np.array([[1+text.lower().count(term) for term in
                          ("invoice","dispute","customer","send","balance","transaction")]
                         for text in texts],dtype=float)

    def rank(self,query,documents):
        words = set(re.findall(r"\w+",query.lower()))
        return [len(words.intersection(re.findall(r"\w+",text.lower()))) for text in documents]


@pytest.fixture
def runtime():
    try:
        return create_runtime(models=FixtureModels())
    except psycopg.OperationalError:
        pytest.skip("Postgres integration target unavailable")


def test_inert_imports_and_stable_ids():
    imported, counts = postman_tools({"item":[{"name":"Invoices","item":[
        {"name":"Get","request":{"method":"GET","url":"{{base}}/invoices/:invoice"}},
        {"name":"Get example","request":{"method":"GET","url":"https://example.com/invoices/{{id}}"}}]}]},
        "test","fixture")
    assert counts == {"unique_operations":1,"request_leaves":2,"duplicate_request_leaves":1}
    assert not imported[0].reviewed
    assert not authorized(imported[0],Access("a","b",frozenset(),frozenset({"test"})))
    api = {"paths":{"/invoices/{id}":{"get":{"parameters":[
        {"name":"id","in":"path","required":True,"schema":{"type":"string"}}],
        "responses":{"200":{"content":{"application/json":{"schema":{"type":"object"}}}}}}}}}
    tool = next(openapi_tools(api,"test","fixture"))
    assert tool.id == imported[0].id
    assert tool.arguments["required"] == ["id"]
    assert not tool.reviewed
    assert len(catalogue()) == 114


def test_change_exposure_and_scope(runtime):
    class Planned:
        def __init__(self):
            self.exposed=[]
        async def turn(self,items,tools,max_output=1600):
            names={tool["name"] for tool in tools}
            self.exposed.append(names)
            return {
                1:Turn([{"type":"function_call","name":"discover_tools","call_id":"a",
                          "arguments":'{"query":"list PayPal invoice draft customer invoices","category":"invoices"}'}]),
                2:Turn([{"type":"function_call","name":"discover_tools","call_id":"b",
                          "arguments":'{"query":"list disputes transaction", "category":"disputes"}'}]),
                3:Turn([],Final(status="clarification_required",message="Which dispute?",evidence=[]))
            }[len(self.exposed)]
    model=Planned()
    runtime.agent.model=model
    access=demo_access(uuid.uuid4().hex)
    run=runtime.agent.start(access,"Check my dispute and invoice")
    result=asyncio.run(runtime.agent.advance(access,run))
    assert result["status"]=="clarification_required"
    assert model.exposed[0]=={"discover_tools","search_knowledge","search_system"}
    invoice={name for name in model.exposed[1] if name.startswith("paypal_")}
    dispute={name for name in model.exposed[2] if name.startswith("paypal_")}
    assert invoice and dispute and invoice != dispute
    assert runtime.agent.public(demo_access("other"),run) is None
    assert runtime.store.events(demo_access("other"),run)==[]


def test_confirmation_retry_and_reconciliation(runtime):
    executor=runtime.agent.executor
    access=demo_access(uuid.uuid4().hex)
    tool=next(t for t in catalogue() if t.title=="Send invoice")
    run=runtime.agent.start(access,"Send test invoice")
    args={"invoice_id":"INV-DEMO"}
    challenge=asyncio.run(executor.execute(access,tool,args,run,"one"))
    assert challenge["status"]=="confirmation_required"
    assert runtime.mock.states[access.tenant].invoices["INV-DEMO"]["status"]=="DRAFT"
    runtime.mock.faults[run,"POST","/v2/invoicing/invoices/INV-DEMO/send"]="committed_then_lost"
    result=asyncio.run(executor.execute(access,tool,args,run,"one",
                                      approval=challenge["fingerprint"],lookup_allowed=True))
    assert result["reconciled"] and result["status"]=="ok"
    duplicate=asyncio.run(executor.execute(access,tool,args,run,"one",
                                         approval=challenge["fingerprint"],lookup_allowed=True))
    assert duplicate==result
    assert runtime.mock.states[access.tenant].counters["send"]==1
    denied=Access(access.tenant,access.actor,frozenset(),access.services)
    assert asyncio.run(executor.execute(denied,tool,args,run,"two"))["status"]=="denied"
    invalid=asyncio.run(executor.execute(access,tool,{"invoice_id":"../../secret"},run,"two"))
    assert invalid["status"]=="invalid"


def test_uncertain_create_not_replayed(runtime):
    access=demo_access(uuid.uuid4().hex)
    tool=next(t for t in catalogue() if t.title=="Create draft invoice")
    run=runtime.agent.start(access,"Create test invoice")
    args={"body":{"detail":{"currency_code":"USD"},
                  "primary_recipients":[{"billing_info":{"email_address":"reviewer@example.test"}}],
                  "items":[{"name":"Consulting","quantity":"1","unit_amount":{"value":"10","currency_code":"USD"}}]}}
    executor=runtime.agent.executor
    challenge=asyncio.run(executor.execute(access,tool,args,run,"one"))
    runtime.mock.faults[run,"POST","/v2/invoicing/invoices"]="committed_then_lost"
    outcome=asyncio.run(executor.execute(access,tool,args,run,"one",approval=challenge["fingerprint"]))
    assert outcome["status"]=="needs_review"
    assert runtime.mock.states[access.tenant].counters["invoice"]==1
    again=asyncio.run(executor.execute(access,tool,args,run,"one",approval=challenge["fingerprint"]))
    assert again==outcome
    assert runtime.mock.states[access.tenant].counters["invoice"]==1


def test_http_demo_api(runtime):
    from toolscale.demo import DEMO_DOCS
    with TestClient(create_app(runtime,token="test-secret",static=False)) as client:
        assert client.get("/api/catalogue").status_code==401
        headers={"Authorization":"Bearer test-secret"}
        assert len(client.get("/api/catalogue",headers=headers).json())==115
        result=client.post("/api/runs",headers=headers,json={"message":DEMO_DOCS})
        assert result.status_code==200
        assert result.json()["status"]=="completed"
        trace=client.get(f'/api/runs/{result.json()["run_id"]}/events',headers=headers).json()
        assert {entry["data"]["type"] for entry in trace} >= {"model","exposure"}


def test_model_cannot_dispatch_unexposed_write(runtime):
    access=demo_access(uuid.uuid4().hex)
    target=next(t for t in catalogue() if t.title=="Send invoice")
    class Bypass:
        async def turn(self,items,tools,max_output=1600):
            if len(items)==1:
                return Turn([{"type":"function_call","name":target.name,"call_id":"fake",
                              "arguments":'{"invoice_id":"INV-DEMO"}'}])
            return Turn([],Final(status="denied",message="Denied",evidence=[]))
    runtime.agent.model=Bypass()
    run_id=runtime.agent.start(access,"Attempt a write without discovery")
    actual=asyncio.run(runtime.agent.advance(access,run_id))
    assert actual["status"]=="denied"
    assert not runtime.mock.attempts
    assert any(row["data"].get("reason")=="unexposed_tool" for row in runtime.store.events(access,run_id))


@pytest.mark.parametrize("invalid", [{"invoice_id":False},{"invoice_id":"INV-DEMO","confirmed":True},{}])
def test_payload_validated_before_confirmation(runtime,invalid):
    access=demo_access(uuid.uuid4().hex)
    target=next(t for t in catalogue() if t.title=="Send invoice")
    run_id=runtime.agent.start(access,"Bad input")
    actual=asyncio.run(runtime.agent.executor.execute(access,target,invalid,run_id,"bad",approval="forged"))
    assert actual["status"]=="invalid"
    assert not runtime.mock.attempts


def test_authorization_and_approval_bound_to_exact_request(runtime):
    access=demo_access(uuid.uuid4().hex)
    target=next(t for t in catalogue() if t.title=="Send invoice")
    run_id=runtime.agent.start(access,"Send one invoice")
    execute=runtime.agent.executor.execute
    challenge=asyncio.run(execute(access,target,{"invoice_id":"INV-DEMO"},run_id,"step"))
    changed=asyncio.run(execute(access,target,{"invoice_id":"INV-SENT"},run_id,"step",
                                approval=challenge["fingerprint"]))
    wrong_actor=Access(access.tenant,"other",access.scopes,access.services)
    stolen=asyncio.run(execute(wrong_actor,target,{"invoice_id":"INV-DEMO"},run_id,"step",
                               approval=challenge["fingerprint"]))
    assert changed["status"]=="confirmation_required"
    assert stolen["status"]=="denied"
    assert not runtime.mock.attempts


def test_discovery_and_execution_turn_budget(runtime):
    class Loop:
        async def turn(self,items,tools,max_output=1600):
            return Turn([{"type":"function_call","name":"discover_tools",
                          "call_id":f"call_{len(items)}","arguments":'{"query":"list invoices"}'}])
    runtime.agent.model=Loop()
    runtime.agent.max_turns=3
    runtime.agent.max_calls=2
    runtime.agent.max_discoveries=1
    access=demo_access(uuid.uuid4().hex)
    run_id=runtime.agent.start(access,"Repeat")
    assert asyncio.run(runtime.agent.advance(access,run_id))["status"]=="failed"
    state=runtime.store.run(access,run_id)["state"]
    assert (state["turns"],state["calls"],len(state["discoveries"]))==(3,2,1)
    assert not runtime.mock.attempts


def test_recover_committed_write_after_reopening_checkpoint(runtime):
    from toolscale.demo import DEMO_INVOICE
    from toolscale.registry import digest
    from toolscale.store import Store
    access=demo_access(uuid.uuid4().hex)
    agent=runtime.agent
    run_id=agent.start(access,DEMO_INVOICE)
    confirmation=asyncio.run(agent.advance(access,run_id))["confirmation"]
    assert confirmation
    assert asyncio.run(agent.advance(access,run_id,confirmation={"id":"wrong","approve":True}))["status"]=="awaiting_confirmation"
    state=runtime.store.run(access,run_id)["state"]
    pending=state["pending"]
    tool=next(t for t in catalogue() if t.title=="Send invoice")
    state["approved"]=pending["fingerprint"]
    runtime.store.save(access,run_id,"running",state)
    runtime.store.save_step(access,run_id,pending["id"],"dispatching",
                            {"fingerprint":pending["fingerprint"],"tool":tool.id,
                             "version":tool.version,"idempotency_key":digest([run_id,pending["id"]])[:32]})
    runtime.mock.states[access.tenant].invoices["INV-DEMO"]["status"]="SENT"
    reopened=Store(runtime.store.dsn)
    agent.store=reopened
    agent.executor.store=reopened
    result=asyncio.run(agent.advance(access,run_id))
    assert result["status"]=="completed"
    assert not any(method=="POST" for _,method,_ in runtime.mock.attempts)
    assert reopened.step(access,run_id,pending["id"])["data"]["result"]["reconciled"]


def test_reviewed_ingestion_preserves_local_schema_and_rejects_bad_contracts():
    from pydantic import ValidationError
    from toolscale.registry import Tool
    target=next(t for t in catalogue() if t.title=="Send invoice").model_dump()
    with pytest.raises(ValidationError,match="confirmation"):
        Tool.model_validate({**target,"confirmed":False})
    schema=target["arguments"]
    schema["$defs"]={"id":{"type":"string","minLength":1}}
    schema["properties"]["invoice_id"]={"$ref":"#/$defs/id"}
    assert Tool.model_validate(target).function()["parameters"]["$defs"]["id"]["minLength"]==1
    schema["properties"]["invoice_id"]={"$ref":"https://example.test/external.json"}
    with pytest.raises(ValidationError,match="External schema"):
        Tool.model_validate(target)


def test_provider_open_is_not_valid_dispute_state():
    from toolscale.execution import validate
    tool=next(t for t in catalogue() if t.title=="List disputes")
    assert validate(tool.arguments,{"dispute_state":"OPEN"})["rule"]=="pattern"
    assert validate(tool.arguments,{"dispute_state":"REQUIRED_ACTION,OPEN_INQUIRIES"}) is None
