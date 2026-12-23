"""Retrieval diagnostics, ablations and independent confirmation."""
import argparse
import json
import statistics
import time
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

from toolscale.discovery import Discovery, LocalModels
from toolscale.ranking import FROZEN_PROFILE, RankedDiscovery
from toolscale.registry import Tool, digest
from toolscale.store import Store

from .cases import suite
from .catalogues import SIZES, for_size
from .quality_cases import development_chains, fresh_suite
from .run import export, percentile

CUTS=(3,6,10,20)
VARIANTS = {
    "enriched":replace(FROZEN_PROFILE,reformulate=False,decompose=False,metadata=False,rerank=0,adaptive=False),
    "enriched_reformulated":replace(FROZEN_PROFILE,decompose=False,metadata=False,rerank=0,adaptive=False),
    "soft_metadata":replace(FROZEN_PROFILE,decompose=False,rerank=0,adaptive=False),
    "decomposed_rrf":replace(FROZEN_PROFILE,rerank=0,adaptive=False),
    "pool30":replace(FROZEN_PROFILE,candidates=30,adaptive=False),
    "pool100":replace(FROZEN_PROFILE,candidates=100,adaptive=False),
    "rerank50":replace(FROZEN_PROFILE,rerank=50,adaptive=False),
    "light_rerank":replace(FROZEN_PROFILE,rerank_weight=0.06),
    "fixed":replace(FROZEN_PROFILE,adaptive=False),
    "frozen":FROZEN_PROFILE,
}


def without_aliases(tool):
    return Tool.model_validate({**tool.model_dump(),"aliases":[]}) if tool.aliases else tool


def diagnose(output):
    cases={case.id:case for case in suite()}
    tools={tool.id:tool for tool in for_size(5000)}
    old=json.loads(Path("artifacts/retrieval/retrieval_trials.json").read_text())
    rows=[]
    for row in old:
        case=cases[row["case"]]
        candidates={item["id"]: (position,item) for position,item in enumerate(row["candidates"],1)}
        for wanted in case.actions:
            if wanted in row["shortlist"]:
                continue
            rank,record=candidates.get(wanted,(None,{}))
            reason="candidate_generation" if rank is None else (
                "outside_rerank_pool" if row["strategy"]=="C" and "rerank" not in record else "shortlist_ranking")
            if row["strategy"]=="C" and "rerank" in record:
                fused=sorted(row["candidates"],key=lambda item:(-item["rrf"],item["id"]))
                if wanted in {entry["id"] for entry in fused[:6]}:
                    reason="reranker_demoted_from_top6"
            rows.append({"size":row["size"],"strategy":row["strategy"],"case":case.id,"query":case.prompt,
                         "expected":tools[wanted].title,"expected_service":tools[wanted].service,
                         "observed_rank":rank,"stage":reason,"multi_step":len(case.actions)>1,
                         "synthetic_top6":sum(tools[i].synthetic for i in row["shortlist"]),
                         "retrieved":[tools[i].title for i in row["shortlist"]]})
    export(output,"failures",rows)
    counts=[{"size":size,"strategy":strategy,**Counter(row["stage"] for row in rows
             if (row["size"],row["strategy"])==(size,strategy))} for size in SIZES for strategy in "BC"]
    export(output,"failures_by_size",counts)


def run(options):
    import tiktoken
    encoding=tiktoken.get_encoding("o200k_base")
    out=Path(options.output)
    if options.split=="dev":
        cases=[case for case in suite() if case.split=="dev" and case.actions]+development_chains()
    elif options.split=="fresh":
        cases=fresh_suite()
    else:
        cases=[case for case in suite() if case.split=="heldout" and case.actions]
    tools_by_size={size:for_size(size) for size in options.sizes}
    store=Store()
    store.initialize()
    models=LocalModels()
    rows=[]
    for size,tools in tools_by_size.items():
        store.publish(f"quality-{size}",tools)
        plain=[without_aliases(tool) for tool in tools]
        store.publish(f"quality-plain-{size}",plain)
        by_id={tool.id:tool for tool in tools}
        schema={t.id:len(encoding.encode(json.dumps(t.function(),separators=(",",":")))) for t in tools}
        discovery=RankedDiscovery(store,models)
        discovery.index(tools)
        discovery.index(plain)
        for variant in options.variants:
            hybrid=variant!="baseline_b"
            if variant.startswith("baseline"):
                engine=Discovery(store,models)
                eligible=plain
            elif variant=="no_enrichment":
                engine=RankedDiscovery(store,models,replace(FROZEN_PROFILE,enriched=False))
                eligible=plain
            else:
                engine=RankedDiscovery(store,models,VARIANTS[variant])
                eligible=tools
            for case in cases:
                target=set(case.actions)
                if not target<=by_id.keys():
                    continue
                start=time.perf_counter()
                selected,ranking=engine.search(case.prompt,eligible,hybrid)
                elapsed=(time.perf_counter()-start)*1000
                ids=[entry["id"] for entry in ranking]
                row={"case":case.id,"size":size,"variant":variant,"latency_ms":elapsed,"selected":len(selected),
                     "active_schema_tokens":sum(schema[i] for i in selected),
                     "candidate_recall":len(target&set(ids))/len(target),
                     "adaptive_recall":len(target&set(selected))/len(target),
                     "chain_at6":target<=set(ids[:6]),
                     "reranked":any("rerank" in entry for entry in ranking)}
                for k in CUTS:
                    row[f"r{k}"]=len(target&set(ids[:k]))/len(target)
                    row[f"tokens{k}"]=sum(schema[i] for i in ids[:k])
                if case.next_query and variant in {"frozen","fixed"}:
                    recent_start=time.perf_counter()
                    follow,_=engine.search(case.next_query,eligible,hybrid)
                    row["rediscovery_total_ms"]=elapsed+(time.perf_counter()-recent_start)*1000
                    row["rediscovery_union_recall"]=len(target&(set(selected)|set(follow)))/len(target)
                rows.append(row)
            print(options.split,size,variant,flush=True)
    aggregate=[]
    for size in options.sizes:
        for variant in options.variants:
            subset=[row for row in rows if row["size"]==size and row["variant"]==variant]
            if not subset:
                continue
            metrics={f"mean_{key}":round(statistics.mean(row[key] for row in subset),4) for key in
                     ["r3","r6","r10","r20","tokens3","tokens6","tokens10","tokens20",
                      "adaptive_recall","candidate_recall","active_schema_tokens","chain_at6","selected"]}
            values=[row["rediscovery_union_recall"] for row in subset if "rediscovery_union_recall" in row]
            times=[row["rediscovery_total_ms"] for row in subset if "rediscovery_total_ms" in row]
            aggregate.append({"split":options.split,"size":size,"variant":variant,"cases":len(subset),
                              "p50_ms":percentile([row["latency_ms"] for row in subset],.5),
                              "p95_ms":percentile([row["latency_ms"] for row in subset],.95),
                              "rediscovery_cases":len(values),
                              "rediscovery_union_recall":statistics.mean(values) if values else None,
                              "rediscovery_p95_ms":percentile(times,.95),**metrics})
    export(out,"manifest",{"split":options.split,"case_digest":digest([asdict(case) for case in cases]),
                           "frozen_profile":asdict(FROZEN_PROFILE),"tokenizer":"o200k_base",
                           "token_scope":"serialized API definitions, excluding meta-tools and provider framing"})
    export(out,"trials",rows)
    export(out,"summary",aggregate)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--split",choices=["dev","heldout","fresh","diagnose"],required=True)
    parser.add_argument("--output",required=True)
    parser.add_argument("--sizes",nargs="+",type=int,choices=SIZES,default=SIZES)
    parser.add_argument("--variants",nargs="+",choices=["baseline_b","baseline_c","no_enrichment",*VARIANTS],
                        default=["baseline_b","baseline_c","frozen"])
    options=parser.parse_args()
    if options.split=="diagnose":
        diagnose(Path(options.output))
    else:
        run(options)


if __name__=="__main__":
    main()
