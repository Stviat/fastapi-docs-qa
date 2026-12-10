"""Aggregate explicit human ratings, never infer correctness from citation IDs."""
import argparse
import json
from pathlib import Path
from evaluation.run import load_cases


def aggregate(cases,ratings):
    ids={c["id"] for c in cases}
    seen=set()
    fingerprints=set()
    for row in ratings:
        if row["id"] not in ids or row["id"] in seen:
            raise ValueError("unknown_or_duplicate_id")
        seen.add(row["id"])
        for key in ("draft_correct","final_correct"):
            if row.get(key) is not None and type(row[key]) is not bool:raise ValueError("explicit_boolean_required")
        if row.get("draft_correct") is None and row.get("final_correct") is None:
            raise ValueError("at_least_one_answer_rating_required")
        for key in ("citation_supported","abstention_appropriate"):
            if row.get(key) is not None and type(row[key]) is not bool:raise ValueError("invalid_rating")
        if not row.get("reviewer") or not row.get("evidence_note") or not row.get("run_fingerprint"):
            raise ValueError("rating_provenance_required")
        fingerprints.add(row["run_fingerprint"])
    if len(fingerprints)>1:raise ValueError("mixed_runs_not_comparable")
    metric=lambda key:dict(correct=sum(r.get(key) is True for r in ratings),
                            rated=sum(type(r.get(key)) is bool for r in ratings))
    return dict(expected=len(ids),rated=len(ratings),missing=sorted(ids-seen),
                draft=metric("draft_correct"),final=metric("final_correct"),
                citation=metric("citation_supported"),abstention=metric("abstention_appropriate"),
                paired_ratings=sum(type(r.get("draft_correct")) is bool and type(r.get("final_correct")) is bool for r in ratings),
                review_fixed=sum(r.get("draft_correct") is False and r.get("final_correct") is True for r in ratings),
                review_damaged=sum(r.get("draft_correct") is True and r.get("final_correct") is False for r in ratings),
                note="Unrated cases remain missing. Citation support requires checking the claim against its cited text.")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("ratings",type=Path)
    args=p.parse_args()
    cases,_,_=load_cases()
    ratings=[json.loads(line) for line in args.ratings.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(json.dumps(aggregate(cases,ratings),ensure_ascii=False,indent=2))
