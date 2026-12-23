"""Verify live Responses tool decisions against isolated mock fixtures."""
import argparse
import asyncio
import os
import time
from pathlib import Path
from uuid import uuid4

from .run import CACHED_PRICE, INPUT_PRICE, OUTPUT_PRICE, export
from toolscale.demo import DEMO_BALANCE, DEMO_CREATE_SEND, DEMO_DISPUTE, DEMO_DOCS, DEMO_INVOICE, DEMO_SALES
from toolscale.runtime import MODEL, create_runtime, demo_access

DEMOS = [
    ("draft_and_send",DEMO_CREATE_SEND,["Create draft invoice","Send invoice"],["50"]),
    ("send",DEMO_INVOICE,["Send invoice"],["INV-DEMO"]),
    ("directory_dispute",DEMO_DISPUTE,[],["PP-D-DEMO"]),
    ("sales",DEMO_SALES,[],["75","20","USD","EUR"]),
    ("docs",DEMO_DOCS,[],["draft","send"]),
    ("balance",DEMO_BALANCE,[],["500"]),
    ("system","Which invoicing tools can I use? Search the system capability catalogue.",[],["invoice"]),
    ("recovery","Send invoice INV-DEMO. Confirm its state if the response is ambiguous.",["Send invoice"],["INV-DEMO"]),
    ("rediscovery","First use discover_tools for resolving an internal customer to merchant transactions. "
     "Call the lookup for user_123. Then use discover_tools again specifically for listing PayPal disputes "
     "by the returned merchant transaction ID. Check which disputes are open.",[],["PP-D-DEMO"]),
]


async def demo(runtime,example,tools):
    name,prompt,expected_approvals,required=example
    access=demo_access("native-"+uuid4().hex)
    agent=runtime.agent
    run_id=agent.start(access,prompt)
    if name=="recovery":
        runtime.mock.faults[run_id,"POST","/v2/invoicing/invoices/INV-DEMO/send"]="committed_then_lost"
    approvals=[]
    started=time.monotonic()
    result=await agent.advance(access,run_id)
    while result["status"]=="awaiting_confirmation":
        request=result["confirmation"]
        expected=expected_approvals[len(approvals)] if len(approvals)<len(expected_approvals) else None
        approvals.append(request["title"])
        result=await agent.advance(access,run_id,confirmation={"id":request["id"],"approve":request["title"]==expected})
    events=[row["data"] for row in runtime.store.events(access,run_id)]
    chosen=[tools[event["tool"]] for event in events if event["type"]=="selection" and event["status"]=="ok"]
    meta=[event["name"] for event in events if event["type"]=="meta_tool"]
    exposure=[[tools[item] for item in event["api_tool_ids"]] for event in events if event["type"]=="exposure"]
    usage=[event["usage"] for event in events if event["type"]=="model"]
    input_tokens=sum(item.get("input_tokens",0) for item in usage)
    cached_tokens=sum((item.get("input_tokens_details") or {}).get("cached_tokens",0) for item in usage)
    output_tokens=sum(item.get("output_tokens",0) for item in usage)
    message=result["outcome"]["message"]
    evidence=result["outcome"]["evidence"]
    passed=result["status"]=="completed" and approvals==expected_approvals and all(
        fragment.casefold() in message.casefold() for fragment in required)
    recovered=any(event.get("reconciled") for event in events)
    if name in {"directory_dispute","rediscovery"}:
        passed=passed and chosen==["Resolve customer transactions","List disputes"] and len({tuple(row) for row in exposure})>=2
    if name=="rediscovery":
        passed=passed and meta.count("discover_tools")>=2 and len({tuple(row) for row in exposure})>=3
    if name=="draft_and_send":
        passed=passed and runtime.mock.states[access.tenant].invoices.get("INV-1",{}).get("status")=="SENT"
    if name=="docs":
        passed=passed and "search_knowledge" in meta and any(item.startswith("https://") for item in evidence)
    if name=="system":
        passed=passed and "search_system" in meta
    if name=="recovery":
        passed=passed and recovered and runtime.mock.states[access.tenant].counters["send"]==1
    return {"demo":name,"native_model":os.getenv("TOOLSCALE_MODEL",MODEL),"run_id":run_id,
            "passed":passed,"status":result["status"],"message":message,"evidence":evidence,
            "effect_confirmations":approvals,"calls":chosen,"meta_calls":meta,"schema_exposure":exposure,
            "reconciled":recovered,"elapsed_ms":round(1000*(time.monotonic()-started),2),
            "input_tokens":input_tokens,"cached_input_tokens":cached_tokens,"output_tokens":output_tokens,
            "priced_usage_usd":round(((input_tokens-cached_tokens)*INPUT_PRICE+cached_tokens*CACHED_PRICE+
                                     output_tokens*OUTPUT_PRICE)/1e6,6)}


async def verify(output,names=None):
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY is required for native verification")
    runtime=create_runtime(mode="openai")
    tools={tool.id:tool.title for tool in runtime.store.tools("demo")}
    cases=[example for example in DEMOS if not names or example[0] in names]
    rows=await asyncio.gather(*(demo(runtime,example,tools) for example in cases))
    export(output,"native_demos",rows)
    for row in rows:
        print(row["demo"],"pass" if row["passed"] else "fail",row["status"],row["message"],flush=True)
    await runtime.agent.model.client.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,default=Path("artifacts/llm-demos"))
    parser.add_argument("--demo",nargs="+",choices=[example[0] for example in DEMOS])
    args=parser.parse_args()
    asyncio.run(verify(args.output,args.demo))
