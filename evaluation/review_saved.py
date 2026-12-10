"""Paired review experiment over saved drafts/evidence, with real provider calls.

No retrieval, generation, gold labels or cached review output are reused as a
new review. Old drafts are intentionally held fixed to isolate review changes.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from evaluation.run import ROOT, sha
from vendor import runner
from backend.engine import load_module
from backend.provider import call_review, review_payload
from backend.review_budget import ReviewBudget


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("draft_run",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--ids",nargs="+",required=True)
    p.add_argument("--mode",choices=["bounded","full"],default="bounded")
    args=p.parse_args()
    key=os.environ.get("DEEPSEEK_API_KEY")
    if not key:p.error("DEEPSEEK_API_KEY required")
    parent=json.loads((args.draft_run/"provenance.json").read_text(encoding="utf-8"))
    source=args.draft_run/"answers.jsonl"
    saved={r["id"]:r for r in runner.jsonl(source)}
    if not set(args.ids)<=saved.keys():p.error("unknown IDs")
    config=parent["config"]
    kit=ROOT/"vendor/pipeline";sys.path.insert(0,str(kit))
    full=load_module("budget_review_pipeline",kit/"run_full.py")
    full.verify_package()
    ab_raw,constants=full.ab_prompt_loader.load_source(ROOT/"prompts/ab_source.py")
    full.ab_prompt_loader.install(full.ab_review,constants)
    base=(ROOT/"prompts/REVIEW_PROMPT.txt").read_text(encoding="utf-8-sig")
    provenance={"parent_run":parent["run_fingerprint"],"drafts_sha256":sha(source),"ids":args.ids,
        "mode":args.mode,"model":config["model"],"base_url":config["base_url"],
        "review_budget_sha256":sha(ROOT/"backend/review_budget.py"),"script_sha256":sha(__file__),
        "base_prompt_sha256":runner.digest(base),"ab_source_sha256":runner.digest(ab_raw),
        "note":"Paired development review; structural validity is not semantic correctness."}
    fingerprint=runner.digest(json.dumps(provenance,sort_keys=True,ensure_ascii=False))
    provenance["run_fingerprint"]=fingerprint
    args.output.mkdir(parents=True,exist_ok=False)
    runner.dump(args.output/"provenance.json",provenance)
    original=full.ab_review.run_stage
    try:
        with (args.output/"reviews.jsonl").open("x",encoding="utf-8") as dest:
            for ident in args.ids:
                record=saved[ident]
                full.review.legacy.validate_input(record,parent["run_fingerprint"])
                budget=ReviewBudget(args.mode)
                def adapted(record,payload,provider,stage,*a,**kw):
                    payload=budget.payload(review_payload(payload,None,{},config["base_url"]),config["base_url"])
                    return original(record,payload,provider,stage,*a,**kw)
                full.ab_review.run_stage=adapted
                result=full.ab_review.process_ab(record,config["model"],base,full.effective_review_prompt(base),
                    lambda payload:budget.invoke(lambda p,t:call_review(p,key,config["base_url"],t,full.review.legacy),
                                                 payload,full.review.TIMEOUT),
                    effort="low",repair_attempts=1)
                result.update(run_fingerprint=fingerprint,review_budget=budget.summary())
                dest.write(json.dumps(result,ensure_ascii=False)+"\n");dest.flush()
                print(ident,result["status"],budget.summary(),flush=True)
    finally:full.ab_review.run_stage=original


if __name__=="__main__":main()
