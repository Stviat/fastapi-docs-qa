"""DeepSeek transport, request limits and response validation."""

import json
import re
import threading
import time

import httpx

from . import deepseek_qa as core

_RISK = re.compile(r"冲突(?:之处)?[：:，]|相互矛盾|说法不一致|互不相容|不能同时成立")
_GAP = re.compile(
    r"未(?:给出|涉及|说明|提供|覆盖)|缺少|无法确定|资料不足|不能判断|无法判断|没有提供|无法回答"
)
_QUALIFIER = re.compile(r"未见|不存在|没有|未发现|并无|无冲突|不冲突")
_TOKENS = re.compile(
    r"(?i)\bsk-[a-z0-9_-]{12,}|AKIA[A-Z0-9]{16}|github_pat_|ghp_[A-Za-z0-9]{12,}|BEGIN (?:RSA )?PRIVATE KEY|[a-z]:[\\/]users[\\/]"
)
_CITES = re.compile(r"\[S(\d+)\]")
CHECKS = {"A": ("coverage", "conditions", "conflict"), "B": ("support", "sources", "code")}
FOCUS = {
    "A": "核对是否漏答用户的问题、遗漏适用条件或例外、与资料或回答自身发生矛盾。资料确实不足且初答正确说明不足时不罚分。",
    "B": "核对具体结论是否有原文支持、引文是否指向正确的段落、代码与标识符是否写对。无需引用的澄清不罚分。",
}
LIMIT = 4


def guard(q, key):
    if (
        not isinstance(q, str)
        or not q.strip()
        or len(q) > 1600
        or _TOKENS.search(q)
        or (key and key in q)
    ):
        raise ValueError("问题无效或含可能的私有信息，请先脱敏。")


def unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def unpack(raw):
    o = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(o, dict):
        raise ValueError("object required")
    return o


def validate_merge(raw, issues, n):
    result = unpack(raw)
    if set(result) != {"answer", "actions"} or not isinstance(result["actions"], dict):
        raise ValueError("bad merge")
    if set(result["actions"]) != {x["id"] for x in issues}:
        raise ValueError("unmapped issue")
    if not all(v in ("corrected", "rejected", "unresolved") for v in result["actions"].values()):
        raise ValueError("bad disposition")
    text = result["answer"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty revision")
    refs = _CITES.findall(text)
    if not refs or not set(refs) <= {str(i) for i in range(1, n + 1)}:
        raise ValueError("invalid revision citation")
    return result


class Calls:
    def __init__(self, client, key):
        self.client = client
        self.key = key
        self.lock = threading.Lock()
        self.calls = []

    def post(self, stage, messages, cap):
        raw = json.dumps(messages, ensure_ascii=False)
        if not self.key or self.key in raw or _TOKENS.search(raw):
            raise ValueError("unsafe input")
        payload = dict(
            model=core.MODEL,
            messages=messages,
            thinking={"type": "disabled"},
            temperature=0.7 if stage == "draft" else 0,
            max_tokens=cap,
        )
        if stage != "draft":
            payload["response_format"] = {"type": "json_object"}
        with self.lock:
            if len(self.calls) >= LIMIT or any(r["stage"] == stage for r in self.calls):
                raise ValueError("request budget")
            row = {"stage": stage, "status": "error", "tokens": None, "http": None}
            self.calls.append(row)
        begin = time.perf_counter()
        try:
            response = self.client.post(
                core.ENDPOINT,
                json=payload,
                follow_redirects=False,
                headers={"Authorization": "Bearer " + self.key},
                timeout=httpx.Timeout(45, connect=9),
            )
            row["http"] = response.status_code
            response.raise_for_status()
            data = response.json()
            row["tokens"] = data["usage"]["total_tokens"]
            row["model"] = data["model"]
            (ch,) = data["choices"]
            text = ch["message"]["content"]
            if ch["finish_reason"] != "stop" or not text or not text.strip():
                raise ValueError("incomplete")
            if self.key in text or _TOKENS.search(text):
                raise ValueError("unsafe output")
            row["status"] = "ok"
            return text
        finally:
            row["seconds"] = time.perf_counter() - begin


def get_draft(runner, session, q, chunks):
    guard(q, session.key)
    prompt = runner.build_prompt(q, chunks)
    reply = session.post("draft", [dict(role="user", content=prompt)], 4096)
    return reply
