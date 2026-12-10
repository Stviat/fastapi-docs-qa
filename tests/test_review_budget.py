import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from backend.engine import PipelineEngine
from backend.review_budget import ReviewBudget


class BudgetTests(unittest.TestCase):
    def test_payload_limits_without_mutating_original(self):
        original={"max_tokens":65536,"thinking":{"type":"enabled"},"reasoning_effort":"high",
                  "messages":[{"role":"system","content":"protocol"},{"role":"user","content":"证据"}]}
        budget=ReviewBudget()
        value=budget.payload(original,"https://api.deepseek.com/v1")
        self.assertEqual(value["max_tokens"],4096)
        self.assertEqual(value["thinking"],{"type":"disabled"})
        self.assertNotIn("reasoning_effort",value)
        self.assertEqual(value["messages"][1],original["messages"][1])
        self.assertEqual(original["messages"][0]["content"],"protocol")
        self.assertEqual(original["max_tokens"],65536)

    def test_calls_and_failed_calls_share_one_budget(self):
        budget=ReviewBudget();send=Mock(side_effect=RuntimeError("provider failed"))
        for _ in range(5):
            with self.assertRaisesRegex(RuntimeError,"provider failed"):budget.invoke(send,{},300)
        with self.assertRaisesRegex(RuntimeError,"budget_exhausted"):budget.invoke(send,{},300)
        self.assertEqual(send.call_count,5)
        self.assertEqual(budget.summary()["stop_reason"],"call_limit")

    def test_admission_deadline_prevents_next_request(self):
        now=[0.0];budget=ReviewBudget(clock=lambda:now[0]);send=Mock(return_value="ok")
        now[0]=110
        self.assertEqual(budget.invoke(send,{},300),"ok")
        self.assertEqual(send.call_args.args[1],10)
        now[0]=121
        with self.assertRaisesRegex(RuntimeError,"budget_exhausted"):budget.invoke(send,{},300)
        self.assertEqual(send.call_count,1)

    def test_full_preserves_payload_and_legacy_timeout(self):
        budget=ReviewBudget("full");original={"max_tokens":5000,"messages":[]};send=Mock()
        self.assertEqual(budget.payload(original,"https://example.com"),original)
        budget.invoke(send,original,300)
        self.assertEqual(send.call_args.args[1],300)

    def test_engine_budget_failure_keeps_draft_without_final(self):
        engine=PipelineEngine(".",".")
        engine.config={"max_tokens":4096};engine.provenance={};engine.base="base"
        engine.catalog=SimpleNamespace(credentials=lambda _: ("https://api.deepseek.com","fixture-not-a-key"))
        engine.runner=SimpleNamespace(digest=lambda _:"fixture-sha",make_answer_generator=lambda _:None,
            run_one=lambda *a:{"status":"ok","finish_reason":"stop","answer":"draft",
                               "retrieved":[],"usage":{},"generation_seconds":0},
            format_evidence_context=lambda _:"context")
        legacy=SimpleNamespace(validate_input=lambda *a:None)
        ab=SimpleNamespace(run_stage=lambda record,payload,provider,stage:provider(payload))
        original=ab.run_stage
        def process(record,model,base,effective,provider,**kwargs):
            try:
                for i in range(6):
                    ab.run_stage(record,{"messages":[{"role":"system","content":"rules"},
                                  {"role":"user","content":"{}"}],"max_tokens":9999},provider,str(i))
            except RuntimeError:
                return {"status":"review_error","reviewed_answer":None,"error":"review_budget_exhausted"}
            self.fail("sixth call should have been refused")
        ab.process_ab=process
        engine.full=SimpleNamespace(review=SimpleNamespace(legacy=legacy,TIMEOUT=300),ab_review=ab,
                                    effective_review_prompt=lambda value:value)
        emitted=[]
        with patch("backend.engine.call_review",return_value={"status":"ok"}) as transport:
            engine.run({"id":"test","question":"q","answer_model":"m","review_model":"m",
                        "provider_config_id":"fixture","answer_model_info":{},"review_model_info":{},
                        "review_mode":"bounded"},lambda **fields:emitted.append(fields))
        self.assertEqual(transport.call_count,5)
        self.assertTrue(any(e.get("draft")=="draft" for e in emitted))
        self.assertEqual(emitted[-1]["status"],"review_error")
        self.assertIsNone(emitted[-1]["final"])
        self.assertEqual(emitted[-1]["review_budget"]["stop_reason"],"call_limit")
        self.assertIs(ab.run_stage,original)
