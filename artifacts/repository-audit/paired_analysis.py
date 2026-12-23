import json
import statistics
from collections import Counter
from pathlib import Path

from evaluation.cases import suite
from evaluation.catalogues import for_size
from evaluation.run import export, percentile
from toolscale.store import Store


def avg(values):
    return statistics.mean(values) if values else None


def analyse(directory,output):
    records=json.loads((directory/"task_trials.json").read_text())
    rows={(r["size"],r["case"],r["strategy"]):r for r in records}
    tools={t.id:t.title for t in for_size(5000)}
    cases={c.id:c for c in suite()}
    wanted=[r["run_id"] for r in records if r.get("run_id")]
    with Store().connection() as db:
        events=db.execute("""SELECT run_id, data - 'candidates' - 'tools' AS event FROM events
            WHERE run_id=ANY(%s) AND data->>'type' IN ('exposure','discovery','meta_tool','selection','model')
            ORDER BY seq""",(wanted,)).fetchall()
        terminal_outcomes={row["id"]:row["outcome"] for row in db.execute(
            "SELECT id,state->'outcome' AS outcome FROM runs WHERE id=ANY(%s)",(wanted,))}
    by_id={}
    for row in events:
        by_id.setdefault(row["run_id"],[]).append(row["event"])
    comparison=[]
    pairs=[]
    for size in sorted({r["size"] for r in records}):
        strategies="ABCD" if size<5000 else "BCD"
        matched=[c for c in cases if all(rows.get((size,c,s),{}).get("status")=="scored" for s in strategies)]
        for strategy in strategies:
            selected=[rows[size,c,strategy] for c in matched]
            exposure=[]
            for r in selected:
                expected=set(r["expected_tool_ids"])
                if expected:
                    actual={t for e in by_id.get(r["run_id"],[]) if e["type"]=="exposure"
                            for t in e.get("api_tool_ids",[])}
                    exposure.append(len(expected&actual)/len(expected))
            comparison.append({"size":size,"strategy":strategy,"matched_n":len(selected),
                               "task_success":avg([r["task_success"] for r in selected]),
                               "tool_accuracy":avg([r["action_exact"] for r in selected]),
                               "parameter_accuracy":avg([r["parameter_accuracy"] for r in selected
                                                         if r["parameter_accuracy"] is not None]),
                               "api_exposure_recall":avg(exposure),
                               "api_recall_cases":len(exposure),
                               "input_tokens":avg([r["input_tokens"] for r in selected]),
                               "output_tokens":avg([r["output_tokens"] for r in selected]),
                               "cost_usd":avg([r["llm_cost_usd_estimate"] for r in selected]),
                               "p50_ms":percentile([r["elapsed_ms"] for r in selected],0.5),
                               "p95_ms":percentile([r["elapsed_ms"] for r in selected],0.95)})
        for case in cases:
            c,d=(rows.get((size,case,s),{}) for s in "CD")
            if c.get("status")!="scored" or d.get("status")!="scored":
                continue
            pair={"size":size,"case":case,"category":cases[case].category,"question":cases[case].prompt,
                  "expected":[tools.get(t,t) for t in c["expected_tool_ids"]]}
            for strategy,row in (("C",c),("D",d)):
                trace=by_id.get(row["run_id"],[])
                needed=set(row["expected_tool_ids"])
                exposures=[e["api_tool_ids"] for e in trace if e["type"]=="exposure"]
                exposed={t for group in exposures for t in group}
                pair.update({f"{strategy}_run_id":row["run_id"],f"{strategy}_ok":row["task_success"],
                             f"{strategy}_outcome":row["agent_outcome"],
                             f"{strategy}_meta":[e["name"] for e in trace if e["type"]=="meta_tool"],
                             f"{strategy}_model_turns":sum(e["type"]=="model" for e in trace),
                             f"{strategy}_discovery_calls":sum(e["type"]=="discovery" for e in trace),
                             f"{strategy}_api_exposures":len(exposures),
                             f"{strategy}_full_exposure":needed<=exposed,
                             f"{strategy}_active_schema_sizes":[len(group) for group in exposures],
                             f"{strategy}_selected":[tools.get(t,t) for t in row["selected_tool_ids"]],
                             f"{strategy}_parameter_accuracy":row["parameter_accuracy"],
                             f"{strategy}_exact_action":row["action_exact"],
                             f"{strategy}_expected_action_coverage":row["expected_action_coverage"],
                             f"{strategy}_elapsed_ms":row["elapsed_ms"],
                             f"{strategy}_input_tokens":row["input_tokens"],
                             f"{strategy}_cost_usd":row["llm_cost_usd_estimate"]})
            if c["task_success"] and not d["task_success"]:
                if not pair["D_full_exposure"]:
                    reason="expected schema never exposed"
                elif not d["expected_action_coverage"]:
                    reason="schema exposed but expected action sequence absent"
                elif d["parameter_accuracy"] not in (None,1.0):
                    reason="arguments failed oracle"
                elif d["agent_outcome"]!=cases[case].expected:
                    reason="wrong terminal outcome after expected action"
                else:
                    reason="final content or side effects failed oracle"
                pair["C_win_reason"]=reason
                pair["D_final_message"]=terminal_outcomes[d["run_id"]]["message"]
            pairs.append(pair)
    assert all(r.get("run_id") in by_id for r in records if r["status"]=="scored")
    paired_summary=[]
    for size in sorted({r["size"] for r in pairs}):
        group=[r for r in pairs if r["size"]==size]
        reasons=Counter(r["C_win_reason"] for r in group if "C_win_reason" in r)
        outcomes=Counter((r["C_ok"],r["D_ok"]) for r in group)
        paired_summary.append({"size":size,"pairs":len(group),"C_only":outcomes[True,False],
                               "D_only":outcomes[False,True],"both_succeed":outcomes[True,True],
                               "both_fail":outcomes[False,False],
                               "C_win_reasons":dict(reasons),
                               "C_discovery_calls":avg([r["C_discovery_calls"] for r in group]),
                               "D_discovery_calls":avg([r["D_discovery_calls"] for r in group])})
    export(output,"matched_strategy_metrics",comparison)
    export(output,"paired_C_D_traces",pairs)
    export(output,"paired_C_D_summary",paired_summary)
    for row in paired_summary:
        print(row)


if __name__=="__main__":
    import sys
    analyse(Path(sys.argv[1]),Path(sys.argv[2]))
