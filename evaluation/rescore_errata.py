"""Add the missing E042 reset-override evidence and rescore saved retrieval.

This is an annotation correction, not a retriever/prompt change. V1 stays intact.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from evaluation.build_set import evidence
from evaluation.run import load_cases,annotate,summarize,sha
from vendor import runner


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("retrieval_run",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    original,corpus,manifest=load_cases()
    parent=json.loads((args.retrieval_run/"provenance.json").read_text(encoding="utf-8"))
    if parent["dataset"]!=manifest:raise ValueError("retrieval_dataset_mismatch")
    cases=deepcopy(original)
    target=next(c for c in cases if c["id"]=="E042")
    group=dict(id="g4",**evidence(corpus,"advanced-testing-dependencies","app.dependency_overrides = {}"))
    target["evidence_groups"].append(group)
    runner.validate_questions(cases,corpus)
    args.output.mkdir(parents=True,exist_ok=False)
    corrected="".join(json.dumps(c,ensure_ascii=False)+"\n" for c in cases)
    (args.output/"cases-v1.1.jsonl").write_bytes(corrected.encode())
    correction=dict(base_dataset=manifest,corrected_dataset_sha256=runner.digest(corrected),
        change={"id":"E042","added_group":group},reviewer="assistant",
        reason="The rubric requires clearing dependency overrides, but v1 did not annotate its source span.",
        limitations="Only this omission corrected. Independent full-dataset label review remains pending.")
    runner.dump(args.output/"errata.json",correction)
    result={}
    lookup={c["id"]:c for c in cases}
    for directory in args.retrieval_run.iterdir():
        source=directory/"results.jsonl"
        if not source.is_file():continue
        records=runner.jsonl(source)
        if len(records)!=len(lookup) or {r["id"] for r in records}!=set(lookup):
            raise ValueError("incomplete_or_duplicate_retrieval")
        if any(r["question"]!=lookup[r["id"]]["question"] for r in records):
            raise ValueError("question_mismatch")
        scored=[annotate(r,lookup[r["id"]]) for r in records]
        result[directory.name]={**summarize(scored),"source_sha256":sha(source)}
    runner.dump(args.output/"summary.json",result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":main()
