"""Offline snapshot verification: python -m evaluation.adaptive.rescore

Each [chunk_id, char_end] pair identifies a half-open Unicode character span.
The ID includes doc_id, char_start and the first 12 hex digits of SHA-256.
'auto' appends 'added' to the full 'fast' list. Times are paired observations
from one warmed CPU pass, excluding model startup, generation and review.
"""

import json
import math
from pathlib import Path
from statistics import mean, median

from evaluation.build_set import evidence
from evaluation.run import load_cases, sha
from vendor import runner

HERE = Path(__file__).resolve().parent


def labels():
    old, corpus, manifest = load_cases()
    # Same v1.1 correction as evaluation.rescore_errata; leave v1 on disk intact.
    target = next(c for c in old if c["id"] == "E042")
    reset = evidence(corpus, "advanced-testing-dependencies", "app.dependency_overrides = {}")
    target["evidence_groups"].append(dict(id="g4", **reset))
    new = runner.jsonl(HERE / "cases-new.jsonl")
    cases = old + new
    runner.validate_questions(cases, corpus)
    if (len(old), len(new), len({c["question"] for c in cases})) != (52, 16, 68):
        raise ValueError("Missing or duplicate questions")
    corrected = "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in old)
    hashes = dict(
        corpus=manifest["corpus_sha256"],
        v1_1=runner.digest(corrected),
        new=sha(HERE / "cases-new.jsonl"),
        retrieval=sha(HERE / "retrieval.jsonl"),
    )
    return old, new, corpus, hashes


def resolve(pair, corpus):
    chunk_id, end = pair
    doc, suffix = chunk_id.rsplit("@", 1)
    start = int(suffix.split(":")[0])
    source = corpus[doc]["content"]
    if not 0 <= start < end <= len(source):
        raise ValueError(f"Invalid interval: {chunk_id}")
    if chunk_id != f"{doc}@{start}:{runner.digest(source[start:end])[:12]}":
        raise ValueError(f"Chunk hash mismatch: {chunk_id}")
    return dict(doc_id=doc, char_start=start, char_end=end)


def summarize(cases, records, corpus):
    missing = {"fast": {}, "auto": {}}
    times = {"fast": [], "auto": []}
    sizes = {"fast": [], "auto": []}
    triggered = 0
    for case in cases:
        key = case["id"]
        row = records[key]
        pairs = row["fast"] + row["added"]
        if not row["fast"] or len({cid for cid, _ in pairs}) != len(pairs):
            raise ValueError(f"Empty or duplicate context: {key}")
        if row["status"] == "ok":
            if not (row["reasons"] and 1 <= row["scored"] <= 12 and 1 <= len(row["added"]) <= 3):
                raise ValueError(f"Inconsistent reranking trace: {key}")
            triggered += 1
        elif row["status"] != "skipped" or row["scored"] or row["added"]:
            raise ValueError(f"Inconsistent reranking trace: {key}")
        if not 0 < row["fast_s"] <= row["auto_s"] < math.inf:
            raise ValueError(f"Invalid timing: {key}")

        chunks = [resolve(p, corpus) for p in pairs]
        for mode, context in (("fast", chunks[: len(row["fast"])]), ("auto", chunks)):
            times[mode].append(row[mode + "_s"])
            sizes[mode].append(
                sum(c["char_end"] - c["char_start"] for c in context) + 2 * (len(context) - 1)
            )
            checks = runner.evidence_hints(case, context)["group_checks"]
            gaps = [g["id"] for g in checks if not g["covered"]]
            if gaps:
                missing[mode][key] = gaps

    positives = sum(bool(c["evidence_groups"]) for c in cases)
    result = dict(total=len(cases), with_evidence=positives, triggered=triggered)
    for mode, values in times.items():
        p95 = sorted(values)[math.ceil(0.95 * len(values)) - 1]
        result[mode] = dict(
            covered=positives - len(missing[mode]),
            missing_groups=missing[mode],
            median_ms=round(1000 * median(values), 2),
            mean_ms=round(1000 * mean(values), 2),
            p95_ms=round(1000 * p95, 2),
            mean_context_chars=round(mean(sizes[mode]), 2),
        )
    return result


def rescore():
    old, new, corpus, hashes = labels()
    rows = runner.jsonl(HERE / "retrieval.jsonl")
    records = {row["id"]: row for row in rows}
    if len(rows) != len(records) or set(records) != {c["id"] for c in old + new}:
        raise ValueError("Missing, unknown or duplicate retrieval IDs")
    return dict(
        sha256=hashes,
        original=summarize(old, records, corpus),
        new=summarize(new, records, corpus),
        answer_accuracy=None,
    )


def main():
    actual = rescore()
    print(json.dumps(actual, indent=2))
    if actual != json.loads((HERE / "summary.json").read_text(encoding="utf-8")):
        raise SystemExit("Snapshot changed: recomputed metrics or input hashes differ")


if __name__ == "__main__":
    main()
