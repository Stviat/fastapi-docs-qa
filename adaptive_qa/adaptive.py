"""Risk-based, additive retrieval. No case IDs or labels are passed to the router."""

import re
import threading
import time

from . import deepseek_qa as core

# Limits apply before scoring; the first pass is never displaced by the second.
MAX_POOL = 12
MAX_ADDED = 3
_COMPLEX = re.compile(
    r"比较|区别|对比|差异|分别|相同吗|同时|先后|组合|另一个|既.{1,45}又|"
    r"以及|各自|是否相同|不同之处|和.{1,16}(?:时|后|前)|"
    r"如何.{2,40}如何|怎样.{2,40}怎样|如果.{6,}(?:还|又|同时)|"
    r"\b(?:vs\.?|versus|compare|difference)\b",
    re.I,
)
_LOCAL = re.compile(
    r"我(?:的|们|本机)|本机|生产环境|现场日志|未发布|线上.{0,6}(突然|故障)|当前进程"
)
_TERM = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{3,}")
_IGNORED = {
    "fastapi",
    "python",
    "http",
    "https",
    "json",
    "async",
    "true",
    "false",
    "post",
    "test",
    "request",
    "response",
}


def decide(question, trace, index, primary):
    ids = {c["chunk_id"] for c in primary}
    routes = [trace["routes"][k][:5] for k in ("vector", "bm25")]
    top = [[item["chunk_id"] for item in arr] for arr in routes]
    overlap = len(set(top[0]) & set(top[1]))
    agree = all(top) and index[top[0][0]]["doc_id"] == index[top[1][0]]["doc_id"]
    reasons = []
    if overlap < 3 and _COMPLEX.search(question):
        reasons.append("复合条件")
    if not overlap or (overlap == 1 and not agree and len(question) >= 25):
        reasons.append("两路召回分歧")
    # Detect actual vocabulary gaps only if a candidate can fill them.
    text = "\n".join(c["text"].casefold() for c in primary)
    terms = {x.casefold().strip(".") for x in _TERM.findall(question)} - _IGNORED
    missing = {t for t in terms if t and t not in text}
    rest = [index[r["chunk_id"]] for r in trace["candidates"] if r["chunk_id"] not in ids]
    matches = [c for c in rest if any(t in c["text"].casefold() for t in missing)]
    if matches:
        reasons.append("候选含缺失标识符")
    local = bool(_LOCAL.search(question))
    if local and not matches and not _COMPLEX.search(question):
        reasons = []  # More public documents cannot establish private runtime facts.
    match_ids = {r["chunk_id"] for r in matches}
    pool = (matches + [r for r in rest if r["chunk_id"] not in match_ids])[:MAX_POOL]
    return dict(reasons=reasons, overlap=overlap, top_doc_agreement=bool(agree), local=local), pool


def supplement(q, primary, pool, catalog, runner, scorer):
    if not pool:
        return primary
    scores = scorer(q, [r["text"] for r in pool])
    if len(scores) != len(pool):
        raise ValueError("Invalid scorer results")
    ordered = sorted(zip(pool, scores), key=lambda pair: (-pair[1]["score"], pair[0]["chunk_id"]))
    seeds = [
        dict(chunk, rank=i, similarity_score=None) for i, (chunk, _) in enumerate(ordered[:2], 1)
    ]
    expanded = runner.expand_neighbors(seeds, catalog, 1)
    present = {r["chunk_id"] for r in primary}
    result = list(primary)
    for c in seeds + expanded:
        if c["chunk_id"] in present:
            continue
        if len(result) - len(primary) >= MAX_ADDED:
            break
        present.add(c["chunk_id"])
        result.append(dict(c, rank=len(result) + 1, retrieval_origin="rerank_supplement"))
    return result


class Search:
    """One CPU index per process. Hold no search lock during external calls."""

    def __init__(self):
        self.runner, self.raw, self.catalog, self.cache_hit, self.settings = core.build_index()
        self.index = {c["chunk_id"]: c for c in self.catalog}
        self.guard = core.common_paths(self.raw, self.catalog)
        self.lock = threading.Lock()
        self.scorer = None

    def _get_scorer(self):
        if self.scorer is None:
            self.scorer, _ = self.runner.make_pair_scorer(self.settings)
        return self.scorer

    def compare(self, q, mode="auto"):
        if mode not in ("auto", "fast", "expand"):
            raise ValueError("Unknown retrieval mode")
        with self.lock:
            start = time.perf_counter()
            first = self.guard(q)
            trace = self.raw.last_rrf_trace
            stats, pool = decide(q, trace, self.index, first)
            base_done = time.perf_counter()
            request = bool(pool) and (mode == "expand" or mode == "auto" and bool(stats["reasons"]))
            extra = first
            status = "skipped"
            if request:
                try:
                    extra = supplement(
                        q, first, pool, self.catalog, self.runner, self._get_scorer()
                    )
                    status = "ok"
                except Exception as exc:
                    status = "fallback:" + type(exc).__name__
            done = time.perf_counter()
            stats.update(
                mode=mode,
                status=status,
                scored=len(pool) if request else 0,
                added=len(extra) - len(first),
                initial=len(first),
                base_s=base_done - start,
                rerank_s=done - base_done,
                elapsed=done - start,
            )
            return self.runner.number_evidence(first), self.runner.number_evidence(extra), stats
