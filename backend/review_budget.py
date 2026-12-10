"""Per-job review admission and output limits; never promotes an unreviewed draft."""
from copy import deepcopy
from time import monotonic
from urllib.parse import urlsplit

FOCUS = """本次采用有限额审核。仅报告会改变当前问题答案、必要条件或引用支持的发现。
不要为了填满检查项扩展题外话。教学占位函数、示意返回值与抽象说明不自动构成资料冲突；
只有它们使本问题的同一断言在相同条件下互相矛盾时才报告，并逐字引用双方依据。
没有实质问题允许 findings 为空。quote 必须逐字复制对应片段，不得翻译、改写或拼接；
原文是英文则 quote 保留英文。修订的句子本身也要附上支持它的 S 编号。
保持既定 JSON 协议，简洁填写 note/reason，不输出思考过程。"""


class ReviewBudget:
    def __init__(self, mode="bounded", *, clock=monotonic):
        if mode not in {"bounded", "full"}:
            raise ValueError("unknown_review_mode")
        self.mode, self.clock = mode, clock
        self.started = clock()
        self.calls = 0
        self.stopped = None

    def payload(self, payload, base_url):
        value = deepcopy(payload)
        if self.mode == "bounded":
            value["max_tokens"] = min(value.get("max_tokens",4096),4096)
            value.pop("reasoning_effort",None)
            if urlsplit(base_url).hostname == "api.deepseek.com":
                value["thinking"] = {"type":"disabled"}
            # The frozen validator expects the user JSON at messages[1]. Keep
            # that contract instead of inserting another message before it.
            if not value.get("messages") or value["messages"][0].get("role")!="system":
                raise ValueError("review_system_message_missing")
            value["messages"][0]["content"] += "\n"+FOCUS
        return value

    def invoke(self, send, payload, legacy_timeout):
        remaining = 120 - (self.clock()-self.started)
        if self.mode == "bounded":
            if self.calls >= 5 or remaining <= 0:
                self.stopped = "call_limit" if self.calls >= 5 else "admission_deadline"
                raise RuntimeError("review_budget_exhausted")
            timeout = min(45, remaining)
        else:
            timeout = legacy_timeout
        self.calls += 1
        return send(payload, timeout)

    def summary(self):
        return {"mode":self.mode,"provider_calls":self.calls,"stop_reason":self.stopped,
                "max_calls":5 if self.mode=="bounded" else None,
                "max_output_tokens_per_call":4096 if self.mode=="bounded" else None,
                "admission_window_seconds":120 if self.mode=="bounded" else None,
                "elapsed_seconds":round(self.clock()-self.started,6),
                "timeout_semantics":"HTTP read timeout; admission window is not a hard wall-clock cancellation"}
