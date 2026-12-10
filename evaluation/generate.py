"""Generate against saved evidence; optionally compare unchanged A/B review.

Labels never enter provider messages. Semantic ratings remain a separate step.
"""
import argparse
import json
import os
from pathlib import Path
import sys
from evaluation.run import ROOT,load_cases,sha
from vendor import runner
from backend.engine import load_module
from backend.provider import call_review,review_payload


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("retrieval_run",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--variant",default="neighbors")
    p.add_argument("--review-ids",nargs="*",default=[])
    args=p.parse_args()
    cases,_,manifest=load_cases()
    if not os.environ.get("DEEPSEEK_API_KEY"):p.error("DEEPSEEK_API_KEY is required")
    parent=json.loads((args.retrieval_run/"provenance.json").read_text(encoding="utf-8"))
    if parent["dataset"]!=manifest:raise ValueError("retrieval_dataset_mismatch")
    source=args.retrieval_run/args.variant/"results.jsonl"
    rows=runner.jsonl(source)
    saved={r["id"]:r for r in rows}
    if len(saved)!=len(cases) or len(saved)!=len(rows):raise ValueError("incomplete_or_duplicate_retrieval")
    for case in cases:
        old=saved[case["id"]]
        if old["question"]!=case["question"] or old["status"]!="retrieved_only":
            raise ValueError("incompatible_saved_retrieval")
    if not set(args.review_ids)<=set(saved):p.error("unknown review id")
    config=json.loads((args.retrieval_run/args.variant/"config.json").read_text(encoding="utf-8"))
    config.update(retrieval_only=False)
    kit=ROOT/"vendor/pipeline"
    sys.path.insert(0,str(kit))
    full=load_module("evaluation_full_pipeline",kit/"run_full.py")
    full.verify_package()
    template=full.inspect_runner((ROOT/"vendor/runner.py").read_bytes())
    ab_raw,constants=full.ab_prompt_loader.load_source(ROOT/"prompts/ab_source.py")
    full.ab_prompt_loader.install(full.ab_review,constants)
    base=(ROOT/"prompts/REVIEW_PROMPT.txt").read_text(encoding="utf-8-sig")
    provenance=dict(config=config,dataset=manifest,source_sha256=sha(source),
        answer_prompt_sha256=runner.digest(template),review_prompt_sha256=runner.digest(base),
        ab_source_sha256=runner.digest(ab_raw),generator_sha256=sha(__file__),
        runner_sha256=sha(ROOT/"vendor/runner.py"),review_ids=args.review_ids,
        note="Saved retrieval timing is separate. No automatic answer accuracy; review subset fixed before generation.")
    fingerprint=runner.digest(json.dumps(provenance,sort_keys=True,ensure_ascii=False))
    provenance["run_fingerprint"]=fingerprint
    args.output.mkdir(parents=True,exist_ok=False)
    runner.dump(args.output/"provenance.json",provenance)
    generate=runner.make_answer_generator(config)
    original=full.ab_review.run_stage
    def adapted(record,payload,provider,stage,*a,**kw):
        return original(record,review_payload(payload,None,{},config["base_url"]),provider,stage,*a,**kw)
    full.ab_review.run_stage=adapted
    try:
        with (args.output/"answers.jsonl").open("x",encoding="utf-8") as answers, \
             (args.output/"reviews.jsonl").open("x",encoding="utf-8") as reviews:
            for case in cases:
                old=saved[case["id"]]
                # Only user question and retrieved evidence go to generation.
                item={"id":case["id"],"question":case["question"],"evidence_groups":[]}
                result=runner.run_one(item,lambda question:old["retrieved"],generate)
                context=runner.format_evidence_context(result["retrieved"])
                result.update(run_fingerprint=fingerprint,generation_context=context,
                    generation_context_sha256=runner.digest(context),
                    original_retrieval_seconds=old["retrieval_seconds"],retrieval_reused=True)
                answers.write(json.dumps(result,ensure_ascii=False)+"\n");answers.flush()
                print(case["id"],"generation",result["status"],flush=True)
                if case["id"] not in args.review_ids:continue
                if result["status"]!="ok" or result["finish_reason"]!="stop":
                    final=dict(id=case["id"],status="generation_failed_review_skipped")
                else:
                    full.review.legacy.validate_input(result,fingerprint)
                    final=full.ab_review.process_ab(result,config["model"],base,full.effective_review_prompt(base),
                        lambda payload:call_review(payload,os.environ["DEEPSEEK_API_KEY"],config["base_url"],
                                                   full.review.TIMEOUT,full.review.legacy),effort="low",repair_attempts=1)
                final["run_fingerprint"]=fingerprint
                reviews.write(json.dumps(final,ensure_ascii=False)+"\n");reviews.flush()
    finally:
        full.ab_review.run_stage=original


if __name__=="__main__":main()
