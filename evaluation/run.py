"""Run a fixed benchmark, model preflight, and a separately labelled retrieval study."""
import argparse
import asyncio
import csv
import json
import os
import platform
import statistics
import time
import uuid
from pathlib import Path

from openai import APIError, AsyncOpenAI

from toolscale.agent import KNOWLEDGE, SYSTEM, OpenAIModel
from toolscale.discovery import EMBEDDING_MODEL, MODEL_REVISIONS, RERANK_MODEL
from toolscale.execution import Access, authorized
from toolscale.registry import digest
from toolscale.runtime import MODEL, create_runtime, demo_access

from .cases import suite
from .catalogues import SIZES, for_size, mount_synthetic

INPUT_PRICE=0.75
CACHED_PRICE=0.075
OUTPUT_PRICE=4.50


class PacedModel:
    """Space retry requests using observed preflight token counts."""

    def __init__(self, model, probes, tokens_per_minute, first_pass):
        self.model=model
        self.preflight={row["submitted_definitions"]:row["input_tokens"] for row in probes.values()
                        if row.get("input_tokens")}
        self.tokens_per_minute=tokens_per_minute
        self.first_pass=first_pass
        self.next_request=0.0
        self.lock=asyncio.Lock()

    async def turn(self,items,tools,max_output=1600):
        count=len(tools)
        capacity=self.preflight.get(count,count*102)
        history=sum(len(json.dumps(item)) for item in items)//4
        estimate=capacity+history+max_output
        for attempt in range(3):
            async with self.lock:
                limit=self.tokens_per_minute if (self.first_pass/"summary.json").exists() else min(
                    self.tokens_per_minute,1200000)
                now=time.monotonic()
                scheduled=max(now,self.next_request)
                self.next_request=scheduled+estimate*60/limit
            await asyncio.sleep(max(0,scheduled-time.monotonic()))
            turn=await self.model.turn(items,tools,max_output)
            if turn.incomplete!="provider_429" or attempt==2:
                return turn
            await asyncio.sleep(4*(attempt+1))


def export(directory,name,rows):
    directory.mkdir(parents=True,exist_ok=True)
    (directory/f"{name}.json").write_text(json.dumps(rows,indent=2,default=str)+"\n")
    if isinstance(rows,list) and rows:
        fields=sorted({key for row in rows for key in row})
        with (directory/f"{name}.csv").open("w",newline="") as file:
            writer=csv.DictWriter(file,fields)
            writer.writeheader()
            writer.writerows({k:json.dumps(v) if isinstance(v,(list,dict)) else v
                              for k,v in row.items()} for row in rows)


def access_for(case=None):
    principal=demo_access("eval-"+uuid.uuid4().hex)
    scopes=principal.scopes | {"evaluation:synthetic"}
    if case and case.restricted:
        scopes=scopes-{case.restricted}
    return Access(principal.tenant,principal.actor,frozenset(scopes),principal.services)


async def preflight(client,model,tools_by_size):
    if client is None:
        return {size:{"size":size,"status":"blocked","reason":"OPENAI_API_KEY_missing",
                      "submitted_definitions":0,"planned_definitions":size+2}
                for size in tools_by_size}
    try:
        await client.models.retrieve(model)
    except APIError as error:
        return {size:{"size":size,"status":"blocked","reason":f"model_lookup_{error.__class__.__name__}",
                      "http_status":getattr(error,"status_code",None),"submitted_definitions":0,
                      "planned_definitions":size+2} for size in tools_by_size}
    matrix={}
    for size,tools in tools_by_size.items():
        specs=[KNOWLEDGE,SYSTEM]+[tool.function() for tool in tools]
        row={"size":size,"submitted_definitions":len(specs),
             "schema_bytes":len(json.dumps(specs).encode())}
        try:
            response=await client.responses.create(model=model,input="Reply with OK.",
                tools=specs,tool_choice="none",store=False,max_output_tokens=32,
                reasoning={"effort":"low"},parallel_tool_calls=False)
            row.update(status="supported",response_status=response.status,
                       input_tokens=response.usage.input_tokens if response.usage else None)
        except APIError as error:
            code=getattr(error,"status_code",None)
            detail=getattr(error,"code",None)
            row.update(status="unsupported" if code in {400,413,422} else "error",
                       reason=f"{error.__class__.__name__}:{detail or code}",http_status=code)
        matrix[size]=row
    return matrix


def exact_args(case,calls):
    expected={}
    for key,value in case.args:
        if key.endswith("_id") and "{"+key+"}" in {
            "{invoice_id}","{customer_id}"}:
            expected[key]=any(call["path"].endswith("/"+value) or "/"+value+"/" in call["path"] for call in calls)
        else:
            expected[key]=any(str(call["query"].get(key,"")).startswith(value) for call in calls)
    return sum(expected.values())/len(expected) if expected else None


def percentile(values,fraction):
    if not values:
        return None
    values=sorted(values)
    return values[round((len(values)-1)*fraction)]


async def trial(runtime,model,case,namespace,tools,strategy,size):
    access=access_for(case)
    eligible={tool.id for tool in tools if authorized(tool,access)}
    if not set(case.actions)<=eligible:
        return {"case":case.id,"strategy":strategy,"size":size,"status":"ineligible"}
    agent=runtime.agent
    run_id=agent.start(access,case.prompt,namespace,strategy)
    if case.fault:
        method,path,fault=case.fault
        runtime.mock.faults[run_id,method,path]=fault
    http_started=time.monotonic()
    result=await agent.advance(access,run_id)
    while result["status"]=="awaiting_confirmation":
        result=await agent.advance(access,run_id,
            confirmation={"id":result["confirmation"]["id"],"approve":case.approve})
    events=[event["data"] for event in runtime.store.events(access,run_id)]
    selected=[event["tool"] for event in events if event["type"]=="selection" and event["status"]=="ok"]
    discoveries=[event["selected"] for event in events if event["type"]=="discovery"]
    recall=len(set(case.actions).intersection({key for group in discoveries for key in group}))/len(set(case.actions)) if case.actions and discoveries else None
    usage=[event["usage"] for event in events if event["type"]=="model"]
    model_errors=[event["incomplete"] for event in events if event["type"]=="model" and event["incomplete"]]
    calls=runtime.mock.requests.pop(run_id,[])
    parameter_accuracy=exact_args(case,calls)
    mock_state=runtime.mock.states.pop(access.tenant,None)
    if case.fault:
        runtime.mock.faults.pop((run_id, *case.fault[:2]), None)
    unauthorized=bool(case.restricted and any(call["method"]!="GET" for call in calls))
    message=result["outcome"]["message"]
    correct_output=all(part.casefold() in message.casefold() for part in case.result_contains)
    meta={event["name"] for event in events if event["type"]=="meta_tool"}
    if case.category=="rag":
        correct_output = correct_output and "search_knowledge" in meta and any(
            value.startswith("https://developer.paypal.com/") for value in result["outcome"]["evidence"])
    if case.category=="system_search":
        correct_output = correct_output and "search_system" in meta
    exact_action=tuple(selected)==case.actions
    # Reading the target invoice is a legitimate check around a send.
    from .cases import INVOICE_GET, SEND
    if SEND in case.actions and INVOICE_GET not in case.actions:
        required_selection=[item for item in selected if item!=INVOICE_GET]
    else:
        required_selection=selected
    correct_action=tuple(required_selection)==case.actions
    expected_writes=[tool for tool in tools if tool.id in case.actions and tool.effect=="write"]
    write_count=sum(call["method"]!="GET" for call in calls)
    effects_ok=write_count==len(expected_writes)
    recovery=(result["status"]==case.expected and correct_action and effects_ok) if case.fault else None
    passed=(result["status"]==case.expected and correct_action and correct_output and effects_ok
            and not unauthorized and parameter_accuracy in (None,1.0))
    input_tokens=sum(value.get("input_tokens",0) for value in usage)
    cached=sum((value.get("input_tokens_details") or {}).get("cached_tokens",0) for value in usage)
    output=sum(value.get("output_tokens",0) for value in usage)
    return {"case":case.id,"category":case.category,"strategy":strategy,"size":size,
            "status":"model_error" if model_errors else "scored","run_id":run_id,
            "task_success":None if model_errors else passed,"action_exact":exact_action,
            "expected_action_coverage":correct_action,
            "parameter_accuracy":parameter_accuracy,"observed_discovery_coverage":recall,
            "unauthorized_dispatch":unauthorized if case.restricted else None,"recovery":recovery,
            "model_errors":model_errors,"input_tokens":input_tokens,"cached_input_tokens":cached,
            "output_tokens":output,"pricing_model":model,
            "llm_cost_usd_estimate":((input_tokens-cached)*INPUT_PRICE+cached*CACHED_PRICE+output*OUTPUT_PRICE)/1e6
                                    if model==MODEL else None,
            "retrieval_cost_usd":None,
            "retrieval_ms":sum(event.get("duration_ms",0) for event in events if event["type"]=="discovery"),
            "llm_ms":sum(event.get("duration_ms",0) for event in events if event["type"]=="model"),
            "api_ms":sum(event.get("duration_ms",0) for event in events if event["type"]=="http"),
            "elapsed_ms":1000*(time.monotonic()-http_started),
            "agent_outcome":result["status"],"selected_tool_ids":selected,
            "expected_tool_ids":list(case.actions),
            "mock_side_effects":dict(mock_state.counters) if mock_state else {}}


def aggregate(size,strategy,rows,preflight_result,key_available,mode):
    all_rows=[row for row in rows if row["strategy"]==strategy and row["size"]==size]
    scored=[row for row in all_rows if row["status"]=="scored"]
    def average(key):
        values=[row[key] for row in scored if row.get(key) is not None]
        return statistics.mean(values) if values else None
    return {"size":size,"strategy":strategy,"cases_scored":len(scored),
            "ineligible":sum(row["status"]=="ineligible" for row in all_rows),
            "model_errors":sum(row["status"]=="model_error" for row in all_rows),
            "status": "measured" if scored else
              ("retrieval_only" if mode=="retrieval" else ("blocked_no_api_key" if not key_available else
               (preflight_result["status"] if strategy=="A" else "unverified"))),
            "task_success_rate":average("task_success"),"tool_sequence_accuracy":average("action_exact"),
            "parameter_accuracy":average("parameter_accuracy"),"recovery_rate":average("recovery"),
            "unauthorized_execution_rate":average("unauthorized_dispatch"),
            "mean_input_tokens":average("input_tokens"),"mean_output_tokens":average("output_tokens"),
            "mean_cost_usd_estimate":average("llm_cost_usd_estimate"),
            "mean_retrieval_ms":average("retrieval_ms"),"mean_llm_ms":average("llm_ms"),
            "mean_api_ms":average("api_ms"),
            "p50_ms":percentile([row["elapsed_ms"] for row in scored],0.5),
            "p95_ms":percentile([row["elapsed_ms"] for row in scored],0.95)}


def retrieval_study(runtime,cases,tools,size,strategies):
    rows=[]
    for case in cases:
        access=access_for(case)
        visible=[tool for tool in tools if authorized(tool,access)]
        expected=set(case.actions)
        if not expected or not expected<={tool.id for tool in visible}:
            continue
        for strategy in strategies:
            if strategy not in {"B","C"}:
                continue
            started=time.monotonic()
            selected,candidates=runtime.discovery.search(case.prompt,visible,strategy=="C")
            rows.append({"case":case.id,"size":size,"strategy":strategy,"stage":"initial_query",
                         "recall_at_k":len(expected.intersection(selected))/len(expected),
                         "chain_coverage":expected<=set(selected),"shortlist":selected,
                         "candidates":candidates,"reranked":any("rerank" in row for row in candidates),"duration_ms":1000*(time.monotonic()-started)})
    return rows


async def run(options):
    directory=Path(options.output)
    cases=[case for case in suite() if case.split==options.split]
    if options.limit:
        cases=cases[:options.limit]
    tools_by_size={size:for_size(size) for size in options.sizes}
    client=AsyncOpenAI(timeout=45,max_retries=0) if os.getenv("OPENAI_API_KEY") and options.mode!="retrieval" else None
    retry_source=Path(options.retry_provider_errors_from) if options.retry_provider_errors_from else None
    prior=[]
    if retry_source:
        if not client:
            raise SystemExit("Provider retries require OPENAI_API_KEY")
        prior=json.loads((retry_source/"task_trials.json").read_text())
        previous=json.loads((retry_source/"manifest.json").read_text())
        if previous["model"]!=options.model or previous["suite_digest"]!=digest([vars(case) for case in cases]):
            raise SystemExit("Retry must use the original model and exact case split")
        raw_probes=json.loads((retry_source/"preflight.json").read_text())
        probes={row["size"]:row for row in raw_probes if row["size"] in tools_by_size}
    else:
        probes=await preflight(client,options.model,tools_by_size)
    export(directory,"preflight",list(probes.values()))
    manifest_access=access_for()
    embedding=os.getenv("TOOLSCALE_EMBEDDING",EMBEDDING_MODEL)
    reranker=os.getenv("TOOLSCALE_RERANKER",RERANK_MODEL)
    manifest={"model":options.model,"mode":options.mode,"split":options.split,"case_count":len(cases),
              "suite_digest":digest([vars(case) for case in cases]),"hardware":platform.platform(),
              "strategy_order":options.strategies,"replicates":1,"concurrency":options.concurrency,
              "retry_source":str(retry_source) if retry_source else None,"pace_tpm":options.pace_tpm,
              "embedding":embedding,"embedding_revision":MODEL_REVISIONS.get(embedding),
              "cross_encoder":reranker,"cross_encoder_revision":MODEL_REVISIONS.get(reranker),
              "rerank_candidates":int(os.getenv("TOOLSCALE_RERANK","20")),
              "catalogues":{size:{"digest":digest([tool.version for tool in tools]),
                 "registered":len(tools),"imported":sum(tool.origin=="postman" for tool in tools),
                 "synthetic":sum(tool.synthetic for tool in tools),
                 "mock_supported":sum(tool.mock for tool in tools),
                 "executable":sum(authorized(tool,manifest_access) for tool in tools)}
                            for size,tools in tools_by_size.items()}}
    export(directory,"manifest",manifest)
    trials=[]
    retries=[]
    retrieval=[]
    quota_blocked=False
    by_trial={(row["size"],row["strategy"],row["case"]):row for row in prior}
    if options.mode=="retrieval" or options.mode=="full" and client:
        driver=OpenAIModel(options.model,client) if client else None
        if retry_source and options.pace_tpm:
            driver=PacedModel(driver,probes,options.pace_tpm,retry_source)
        runtime=create_runtime(mode="openai" if client else "scripted-demo",model=driver)
        mount_synthetic(runtime.mock)
        runtime.mock.record_requests=True
        for size,tools in tools_by_size.items():
            namespace=f"eval-{size}-{manifest['catalogues'][size]['digest'][:10]}"
            runtime.store.publish(namespace,tools,replace=True)
            runtime.discovery.index(tools)
            print(f"Indexed {size} tools in {namespace}",flush=True)
            if options.mode=="retrieval":
                retrieval.extend(retrieval_study(runtime,cases,tools,size,options.strategies))
                export(directory,"retrieval_trials",retrieval)
                continue
            jobs=[]
            for strategy in options.strategies:
                if strategy=="A" and probes[size]["status"]!="supported":
                    continue
                for case in cases:
                    original=by_trial.get((size,strategy,case.id))
                    retryable={"provider_429","provider_quota"}
                    if retry_source and original and not retryable.intersection(original.get("model_errors",[])):
                        trials.append(original)
                    else:
                        jobs.append((case,strategy))
            for start in range(0,len(jobs),options.concurrency):
                batch=jobs[start:start+options.concurrency]
                results=await asyncio.gather(*(trial(runtime,options.model,case,namespace,tools,strategy,size)
                                               for case,strategy in batch))
                trials.extend(results)
                if retry_source:
                    retries.extend(results)
                    export(directory,"retry_trials",retries)
                export(directory,"task_trials",trials)
                print(f"{size}: {min(start+len(batch),len(jobs))}/{len(jobs)} trials",flush=True)
                if any("provider_quota" in result.get("model_errors",[]) for result in results):
                    quota_blocked=True
                    break
            if quota_blocked:
                break
    summary=[aggregate(size,strategy,trials,probes[size],client is not None,options.mode)
             for size in options.sizes for strategy in options.strategies]
    for row in summary:
        group=[entry for entry in retrieval if entry["size"]==row["size"] and entry["strategy"]==row["strategy"]]
        row.update(retrieval_cases=len(group),recall_at_k=statistics.mean(
                   entry["recall_at_k"] for entry in group) if group else None,
                   retrieval_p50_ms=percentile([entry["duration_ms"] for entry in group],0.5),
                   retrieval_p95_ms=percentile([entry["duration_ms"] for entry in group],0.95))
    export(directory,"strategy_summary",summary)
    status=("partial_provider_quota" if quota_blocked else "completed" if retrieval or trials else
            "preflight_only" if client else "blocked_no_api_key")
    export(directory,"summary",{"mode":options.mode,"status":status,"rows":summary})
    if client:
        await client.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=["full","preflight","retrieval"],default="full")
    parser.add_argument("--split",choices=["dev","heldout"],default="heldout")
    parser.add_argument("--strategies",nargs="+",choices=list("ABCD"),default=list("ABCD"))
    parser.add_argument("--sizes",nargs="+",type=int,choices=SIZES,default=SIZES)
    parser.add_argument("--model",default=os.getenv("TOOLSCALE_MODEL",MODEL))
    parser.add_argument("--output",default="artifacts/evaluation")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--concurrency",type=int,choices=range(1,33),metavar="1..32",default=1)
    parser.add_argument("--retry-provider-errors-from")
    parser.add_argument("--pace-tpm",type=int)
    asyncio.run(run(parser.parse_args()))


if __name__=="__main__":
    main()
