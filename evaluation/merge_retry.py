"""Combine scored retries with the first pass while retaining both attempts."""
import argparse
import json
from pathlib import Path

from .run import aggregate, export


def load(directory,name):
    return json.loads((directory/f"{name}.json").read_text())


def trial_key(row):
    return row["size"],row["strategy"],row["case"]


def merge(first,recovery,output):
    manifest=load(first,"manifest")
    recovery_manifest=load(recovery,"manifest")
    if (manifest["model"]!=recovery_manifest["model"]
            or manifest["suite_digest"]!=recovery_manifest["suite_digest"]):
        raise ValueError("Cannot merge different models or case sets")
    for size,spec in recovery_manifest["catalogues"].items():
        if manifest["catalogues"][size]["digest"]!=spec["digest"]:
            raise ValueError(f"Mismatched catalogue at size {size}")
    originals=load(first,"task_trials")
    retry_rows=load(recovery,"retry_trials")
    retries={trial_key(row):row for row in retry_rows}
    combined=[]
    for original in originals:
        retry=retries.get(trial_key(original))
        recovered=retry and original["status"]=="model_error" and retry["status"]=="scored"
        chosen=retry if recovered else original
        combined.append({**chosen,"scored_from":"paced_retry" if recovered else original.get("scored_from","first_pass"),
                         "retry_status":retry["status"] if retry else original.get("retry_status"),
                         "first_pass_errors":original.get("first_pass_errors",original.get("model_errors",[]))})
    probes={row["size"]:row for row in load(first,"preflight")}
    summary=[]
    for size in probes:
        for strategy in manifest["strategy_order"]:
            row=aggregate(size,strategy,combined,probes[size],True,"full")
            group=[trial for trial in combined if (trial["size"],trial["strategy"])==(size,strategy)]
            row["recovered_trials"]=sum(trial["scored_from"]=="paced_retry" for trial in group)
            row["first_pass_errors"]=sum(bool(trial["first_pass_errors"]) for trial in group)
            summary.append(row)
    prior_cost=manifest.get("total_reported_usage_cost_estimate_usd")
    if prior_cost is None:
        prior_cost=sum((row.get("llm_cost_usd_estimate") or 0) for row in originals)
    total_cost=prior_cost+sum((row.get("llm_cost_usd_estimate") or 0) for row in retry_rows)
    export(output,"manifest",{**manifest,"first_pass":str(first),"paced_recovery":str(recovery),
                              "paced_tpm":recovery_manifest.get("pace_tpm"),
                              "total_reported_usage_cost_estimate_usd":total_cost})
    export(output,"preflight",list(probes.values()))
    export(output,"task_trials",combined)
    export(output,"strategy_summary",summary)
    unscored=sum(row["status"]=="model_error" for row in combined)
    export(output,"summary",{"mode":"native benchmark","status":"partial_provider_errors" if unscored else "completed",
                              "provider_error_trials":unscored,"rows":summary})
    print(f"Combined {len(combined)} trials with {sum(row['scored_from']=='paced_retry' for row in combined)} recoveries.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--first",type=Path,required=True)
    parser.add_argument("--recovery",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    merge(args.first,args.recovery,args.output)
