"""Reproduce retrieval ablations; optional generation is explicit and uses an API."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess

from vendor import runner

ROOT=Path(__file__).resolve().parents[1]
VARIANTS={"bm25":("bm25",0),"vector":("vector",0),"rrf":("rrf",0),
          "rerank":("rrf_rerank",0),"neighbors":("rrf_rerank",1)}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_cases(root=ROOT):
    root=Path(root)
    path=root/"evaluation/cases-v1.jsonl"
    manifest=json.loads((root/"evaluation/manifest-v1.json").read_text(encoding="utf-8"))
    if sha(path)!=manifest["dataset_sha256"]:
        raise ValueError("dataset_hash_mismatch")
    corpus,corpus_sha=runner.read_corpus(root/"corpus")
    if corpus_sha!=manifest["corpus_sha256"]:
        raise ValueError("corpus_hash_mismatch")
    cases=runner.jsonl(path)
    runner.validate_questions(cases,corpus)
    if len(cases)!=manifest["count"] or len({r["question"] for r in cases})!=len(cases):
        raise ValueError("invalid_question_count_or_duplicates")
    return cases,corpus,manifest


def annotate(result,case):
    chunks=result["retrieved"]
    seeds=[c for c in chunks if c.get("retrieval_origin","seed")=="seed"][:5]
    seed=runner.evidence_hints(case,seeds)
    context=runner.evidence_hints(case,chunks)
    result["evaluation"]=dict(category=case["category"],family=case["family"],
        seed_any_group_hit_at_5=any(x["covered"] for x in seed["group_checks"]) if case["evidence_groups"] else None,
        seed_group_coverage_at_5=seed["annotated_span_coverage"],
        seed_all_groups_at_5=seed["all_annotated_groups_covered"],
        context_group_coverage=context["annotated_span_coverage"],
        context_all_groups=context["all_annotated_groups_covered"])
    return result


def summarize(rows):
    positives=[r for r in rows if r["evaluation"]["seed_any_group_hit_at_5"] is not None]
    mean=lambda values: statistics.mean(values) if values else None
    times=sorted(r["retrieval_seconds"] for r in rows if r["retrieval_seconds"] is not None)
    families=defaultdict(list)
    for r in positives:
        families[r["evaluation"]["family"]].append(r["evaluation"]["context_all_groups"])
    return dict(total=len(rows),answerable=len(positives),
        errors=sum(r["status"]=="error" for r in rows),
        seed_any_group_hit_at_5=mean([r["evaluation"]["seed_any_group_hit_at_5"] for r in positives]),
        seed_all_groups_at_5=mean([r["evaluation"]["seed_all_groups_at_5"] for r in positives]),
        context_all_groups=mean([r["evaluation"]["context_all_groups"] for r in positives]),
        family_macro_context_all_groups=mean([mean(v) for v in families.values()]),
        mean_context_characters=mean([r["retrieval_stats"]["context_characters"] for r in rows if "retrieval_stats" in r]),
        retrieval_p50_seconds=statistics.median(times) if times else None,
        retrieval_p95_seconds=times[math.ceil(.95*len(times))-1] if times else None,
        automatic_answer_accuracy=None,
        note="Span coverage of annotated evidence, not answer/citation correctness. Unanswerable cases excluded from recall denominator; errors count as misses. P95 uses nearest rank. Families contain related questions.")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--models-root",type=Path,default=ROOT/"models")
    p.add_argument("--variants",nargs="+",choices=VARIANTS,default=list(VARIANTS))
    p.add_argument("--generate",action="store_true",help="Explicitly call the configured answer API; no automatic correctness score")
    args=p.parse_args()
    if len(set(args.variants))!=len(args.variants):p.error("duplicate variants")
    cases,corpus,manifest=load_cases()
    if args.generate and not os.environ.get("DEEPSEEK_API_KEY"):
        p.error("--generate requires DEEPSEEK_API_KEY in the environment")
    os.environ["HF_HUB_OFFLINE"]="1"
    os.environ["TRANSFORMERS_OFFLINE"]="1"
    args.out.mkdir(parents=True,exist_ok=False)
    config=json.loads((ROOT/"backend/pipeline_config.json").read_text(encoding="utf-8"))
    config.update(retrieval_only=not args.generate, corpus_manifest_sha256=manifest["corpus_sha256"])
    config["embedding_model"]=str(args.models_root.resolve()/"embedding")
    config["rerank_settings"]["model"]=str(args.models_root.resolve()/"reranker")
    revision=subprocess.run(["git","rev-parse","HEAD"],cwd=ROOT,capture_output=True,text=True,check=True).stdout.strip()
    provenance=dict(created_utc=datetime.now(timezone.utc).isoformat(),dataset=manifest,git_base=revision,
                    runner_sha256=sha(ROOT/"vendor/runner.py"),evaluator_sha256=sha(__file__),
                    generation_enabled=args.generate,variants=args.variants,
                    model_manifest=json.loads((args.models_root/"manifest.json").read_text())
                    if (args.models_root/"manifest.json").exists() else None)
    runner.dump(args.out/"provenance.json",provenance)
    summaries={}
    failed=False
    for variant in args.variants:
        out=args.out/variant
        out.mkdir()
        retriever,radius=VARIANTS[variant]
        active={**config,"retriever":retriever,"neighbor_radius":radius}
        runner.dump(out/"config.json",active)
        try:
            retrieve,generate,setup=runner.native_pipeline(corpus,active,out)
            runner.dump(out/"setup.json",setup)
            records=[]
            with (out/"results.jsonl").open("x",encoding="utf-8") as f:
                for case in cases:
                    record=annotate(runner.run_one(case,retrieve,generate,retrieval_only=not args.generate),case)
                    f.write(json.dumps(record,ensure_ascii=False)+"\n")
                    f.flush()
                    records.append(record)
            summaries[variant]=summarize(records)
            failed=failed or bool(summaries[variant]["errors"])
            print(variant,json.dumps(summaries[variant],ensure_ascii=False),flush=True)
        except Exception as exc:
            failed=True
            summaries[variant]={"setup_error":runner.safe_error(exc)}
            print(variant,"setup failed",flush=True)
        runner.dump(args.out/"summary.json",summaries)
    raise SystemExit(1 if failed else 0)


if __name__=="__main__":main()
