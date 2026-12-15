"""Interactive client. Only local retrieval uses the CPU. All answers use DeepSeek."""

import getpass
import os
import re
import sys
import time

import httpx

from .adaptive import Search
from .checks import LiteralIndex, inspect_answer
from .review import Calls, get_draft, guard

STATES = {
    "retained": "双路检查未指出实质问题，保留初答。模型审核仍可能漏错。",
    "skipped": "当前为初答，未经双路审核。可用 /check 复核。",
    "merged": "根据审核意见修订，仍请对照原文核验。",
    "new_draft": "补充官方原文后独立重答，尚未复核，请先核对引用。",
    "incomplete": "审核未完成。保留初答，不作为终稿。",
    "unresolved": "仍有未解决的问题。保留初答，请核对原文。",
}
HELP = """直接输入公开技术问题。/auto 按需补排和审核，每题 1–4 次 API 请求。
/fast   只取快速检索与初答，每题 1 次
/auto   恢复自适应方案
/check  对上一份未审核的初答单独复核，最多再调用 3 次，不重新生成初答
/source S2  查看当前问题的第 2 条证据原文
/help   命令说明      /exit   退出"""


def console(s):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", str(s))


class Session:
    def __init__(self, search, client, key):
        self.search = search
        self.runner = search.runner
        self.index = LiteralIndex(search.catalog)
        self.client = client
        self.key = key
        self.last = None

    def ask(self, q, mode="auto", emit=print):
        self.last = None
        guard(q, self.key)
        start = time.perf_counter()
        _, context, trace = self.search.compare(q, mode)
        if trace["status"] == "ok":
            emit(
                f"补排 {trace['scored']} 块，追加 {trace['added']} 块。触发原因：{'、'.join(trace['reasons'])}"
            )
        elif trace["status"] == "skipped":
            emit("保留快速检索结果。")
        else:
            emit("补排未完成，沿用初始证据。")
        calls = Calls(self.client, self.key)
        draft = get_draft(self.runner, calls, q, context)
        draft_seconds = time.perf_counter() - start
        emit(f"初答 · 未审核 · 检索 {trace['elapsed']:.2f} 秒 · 初答返回共 {draft_seconds:.2f} 秒")
        emit(console(draft))
        self.last = dict(
            q=q,
            draft=draft,
            trace=trace,
            context=context,
            calls=calls,
            sources=context,
            started=start,
            draft_seconds=draft_seconds,
            attempted=False,
        )
        self.verify("auto" if mode == "auto" else "off", emit)

    def verify(self, policy="force", emit=print):
        item = self.last
        if not item or item["attempted"]:
            emit("没有可复核的初答，未重复调用。")
            return
        calls = item["calls"]
        started = time.perf_counter()
        item["attempted"] = True
        check = inspect_answer(
            self.runner,
            calls,
            item["q"],
            item["context"],
            item["draft"],
            item["trace"],
            self.index,
            policy=policy,
        )
        item["review"] = check
        item["attempted"] = check["status"] != "skipped"
        extras = [self.search.index[cid] for cid in check["extra"]]
        item["sources"] = self.runner.number_evidence(item["context"] + extras)
        if item["attempted"]:
            emit(
                "双路检查 · "
                + "、".join(check["reasons"])
                + f" · 耗时 {time.perf_counter() - started:.2f} 秒"
            )
        emit(STATES[check["status"]])
        if check["status"] in ("merged", "new_draft"):
            emit(console(check.get("candidate") or check["final"]))
        elif check["status"] in ("incomplete", "unresolved"):
            emit("请重点核对下列意见。意见也可能有误。")
            for finding in check["findings"][:4]:
                emit(console(finding["issue"]))
        txt = check.get("candidate") or check["final"] or item["draft"]
        citations = self.runner.check_citation_ids(
            txt, self.runner.citation_source_map(item["sources"])
        )
        if citations["invalid_ids"]:
            emit("有无效引用，请勿直接使用。")
        if not citations["referenced_ids"]:
            emit("回答没有标注引文。")
        for c in item["sources"]:
            if c["citation_id"] in citations["valid_ids_used"]:
                emit(
                    console(
                        f"[{c['citation_id']}] {c['source']} · 字符 {c['char_start']}–{c['char_end']}"
                    )
                )
        total = sum(r["tokens"] or 0 for r in calls.calls)
        suffix = "，部分用量未知" if any(r["tokens"] is None for r in calls.calls) else ""
        emit(f"本题累计 {len(calls.calls)} 次模型请求 · {total:,} tokens{suffix}")

    def source(self, ident, emit=print):
        if self.last:
            for chunk in self.last["sources"]:
                if chunk["citation_id"] == ident.upper():
                    emit(console(chunk["source"] + "\n" + chunk["text"]))
                    return
        emit("没有找到该证据编号。")


def interactive(mode="auto"):
    print("FastAPI 文档问答 · DeepSeek 自适应版")
    print(
        "每题将问题和公开片段发往 DeepSeek，审核时还发送相应初答与意见。按调用计费，请勿输入隐私或密钥。"
    )
    print(HELP)
    key = os.environ.pop("DEEPSEEK_API_KEY", "").strip()
    if not key:
        if not sys.stdin.isatty():
            raise SystemExit("请在终端提供密钥。")
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                key = getpass.getpass("DeepSeek API Key（仅本次，输入隐藏）: ").strip()
            except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
                raise SystemExit("无法安全读取密钥，请设置 DEEPSEEK_API_KEY 后重试。") from None
    if not key:
        return
    app = None
    with httpx.Client(timeout=45, follow_redirects=False, trust_env=False) as client:
        while True:
            try:
                q = input(f"\n{mode} > ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if q in ("/quit", "/exit"):
                return
            if not q:
                continue
            if q in ("/fast", "/auto"):
                mode = q[1:]
                continue
            try:
                if q == "/help":
                    print(HELP)
                elif q == "/check":
                    if app:
                        app.verify()
                    else:
                        print("还没有初答。")
                elif q.startswith("/source "):
                    if app:
                        app.source(q.split()[-1])
                    else:
                        print("还没有证据。")
                elif q.startswith("/") and " " not in q:
                    print(HELP)
                else:
                    try:
                        guard(q, key)
                    except ValueError as exc:
                        print(exc)
                        continue
                    if app is None:
                        print("加载本地公开文档和 CPU 模型，首次启动需要等待。", flush=True)
                        app = Session(Search(), client, key)
                    app.ask(q, mode)
            except KeyboardInterrupt:
                print("本轮已停止，可能已有请求发出。")
                return
            except FileNotFoundError:
                print("请先运行 setup.cmd 或 python prepare_models.py，确认本机检索模型已安装。")
            except httpx.HTTPStatusError as exc:
                print("模型接口返回", exc.response.status_code, "，未重试。")
            except Exception as exc:
                print("问题未完成，未自动重试。", type(exc).__name__)


if __name__ == "__main__":
    interactive()
