"""Run the two retrieval paths on local CPU models. No chat or API requests."""

import json

from adaptive_qa.adaptive import Search
from vendor import runner

from .rescore import HERE, labels, summarize


def measure(search, question):
    first, expanded, trace = search.compare(question)
    if trace["status"].startswith("fallback"):
        raise RuntimeError(f"Reranker unavailable: {trace['status']}")

    def spans(rows):
        return [[r["chunk_id"], r["char_end"]] for r in rows]

    if spans(first) != spans(expanded[: len(first)]):
        raise ValueError("Supplement displaced initial evidence")
    return dict(
        fast=spans(first),
        added=spans(expanded[len(first) :]),
        status=trace["status"],
        scored=trace["scored"],
        reasons=trace["reasons"],
        fast_s=trace["base_s"],
        auto_s=trace["elapsed"],
    )


def main():
    old, new, corpus, _ = labels()
    expected = {row["id"]: row for row in runner.jsonl(HERE / "retrieval.jsonl")}
    search = Search()
    search.compare("FastAPI 如何声明查询参数？", mode="expand")
    rows, changed = {}, []
    for case in old + new:
        key = case["id"]
        row = rows[key] = measure(search, case["question"])
        if any(
            row[k] != expected[key][k] for k in ("fast", "added", "status", "scored", "reasons")
        ):
            changed.append(key)
    print(
        json.dumps(
            dict(
                original=summarize(old, rows, corpus),
                new=summarize(new, rows, corpus),
                different_from_snapshot=changed,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
