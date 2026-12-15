"""Offline contracts for adaptive retrieval and review, using synthetic passages."""

import json
import unittest
from unittest.mock import Mock

from adaptive_qa.adaptive import decide, supplement
from adaptive_qa.ask import Session
from adaptive_qa.checks import LiteralIndex, inspect_answer, parse_checks
from adaptive_qa.review import CHECKS, Calls, guard, validate_merge
from vendor import runner


def chunk(i, text):
    start = i * 100
    return {
        "chunk_id": f"c{i}",
        "doc_id": "fastapi-doc-routing",
        "source": "routing.md",
        "char_start": start,
        "char_end": start + len(text),
        "text": text,
    }


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.catalog = [chunk(i, f"段落 {i}") for i in range(16)]
        self.catalog.append(chunk(16, "设置 include_in_schema"))
        self.index = {c["chunk_id"]: c for c in self.catalog}
        self.first = self.catalog[:2]
        self.routes = {"vector": self.catalog[:5], "bm25": self.catalog[:5]}
        self.trace = {"routes": self.routes, "candidates": self.catalog}

    def route(self, question):
        return decide(question, self.trace, self.index, self.first)

    def test_disagreement_and_complexity_trigger_but_local_facts_do_not(self):
        self.assertFalse(self.route("如何声明路由？")[0]["reasons"])
        self.routes["bm25"] = self.catalog[3:8]
        stats, _ = self.route("两种路由有什么区别？")
        self.assertEqual(stats["overlap"], 2)
        self.assertIn("复合条件", stats["reasons"])
        self.routes["bm25"] = self.catalog[5:10]
        self.assertIn("两路召回分歧", self.route("如何声明路由？")[0]["reasons"])
        self.assertFalse(self.route("本机进程为何退出？")[0]["reasons"])

    def test_missing_term_must_be_recoverable_and_is_prioritized_before_cap(self):
        self.assertFalse(self.route("unknown_option 是什么？")[0]["reasons"])
        stats, pool = self.route("include_in_schema 是什么？")
        self.assertIn("候选含缺失标识符", stats["reasons"])
        self.assertEqual(len(pool), 12)
        self.assertEqual(pool[0]["chunk_id"], "c16")
        self.assertTrue({"c0", "c1"}.isdisjoint(c["chunk_id"] for c in pool))

    def test_real_neighbor_expansion_preserves_prefix_and_adds_three_unique_rows(self):
        question = "两种路由有什么区别？"
        _, pool = self.route(question)
        original = [c.copy() for c in self.first]
        # The first seed borders an existing row. Both seeds recur in the expansion.
        weights = {"段落 2": 9, "段落 5": 8}
        scorer = Mock(return_value=[{"score": weights.get(c["text"], 0)} for c in pool])
        result = supplement(question, self.first, pool, self.catalog, runner, scorer)
        scorer.assert_called_once_with(question, [c["text"] for c in pool])
        self.assertEqual(self.first, original)
        self.assertEqual(result[:2], original)
        self.assertEqual([c["chunk_id"] for c in result], ["c0", "c1", "c2", "c5", "c3"])
        self.assertEqual([c["rank"] for c in result[2:]], [3, 4, 5])

    def test_empty_pool_skips_scoring_and_partial_scores_are_rejected(self):
        scorer = Mock(return_value=[])
        self.assertEqual(supplement("q", self.first, [], self.catalog, runner, scorer), self.first)
        scorer.assert_not_called()
        with self.assertRaises(ValueError):
            supplement("q", self.first, self.catalog[2:3], self.catalog, runner, scorer)


def checks(stage, sources=(1,)):
    return {
        name: {"verdict": "ok", "reason": "证据可核对", "sources": list(sources)}
        for name in CHECKS[stage]
    }


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.question = "怎样隐藏 router 的一条路由？"
        self.catalog = [
            chunk(0, "router 可以注册路由。"),
            chunk(1, "在 router 的单条路由上设置 include_in_schema=False。"),
        ]
        self.context = runner.number_evidence(self.catalog[:1])
        self.draft = "可以用 router 注册路由。[S1]"
        self.trace = {"status": "skipped", "elapsed": 0, "added": 0, "reasons": []}
        self.model = Mock(key="offline-fixture")
        self.responses = {stage: json.dumps(checks(stage)) for stage in ("A", "B")}
        self.model.post.side_effect = self.respond

    def respond(self, stage, messages, cap):
        reply = self.responses[stage]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def review(self, policy="auto"):
        return inspect_answer(
            runner,
            self.model,
            self.question,
            self.context,
            self.draft,
            self.trace,
            LiteralIndex(self.catalog),
            policy=policy,
        )

    def test_auto_skip_then_independent_clear_checks_retain_without_merge(self):
        skipped = self.review()
        self.assertEqual((skipped["status"], skipped["final"]), ("skipped", None))
        self.model.post.assert_not_called()
        result = self.review("force")
        self.assertEqual((result["status"], result["final"]), ("retained", self.draft))
        calls = self.model.post.call_args_list
        self.assertCountEqual([call.args[0] for call in calls], ["A", "B"])
        self.assertEqual(calls[0].args[1][-1]["content"], calls[1].args[1][-1]["content"])

    def test_one_failed_check_blocks_merge_and_redacts_error_details(self):
        self.responses["B"] = TimeoutError("private provider body")
        result = self.review("force")
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["final"])
        self.assertEqual(result["errors"], {"B": "TimeoutError"})
        self.assertEqual(self.model.post.call_count, 2)

    def test_out_of_range_draft_cannot_pass_even_if_both_checks_are_clear(self):
        self.draft = "可用 router 注册路由。[S2]"
        result = self.review()
        self.assertEqual(result["status"], "unresolved")
        self.assertIsNone(result["final"])
        self.assertEqual(self.model.post.call_count, 2)

    def test_invalid_sources_and_unmapped_revisions_are_rejected(self):
        for ids in ([2], [0], [True], [1, 1], []):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                parse_checks("A", json.dumps(checks("A", ids)), 1)
        for text, actions in (("说明 [S2]", {"F1": "corrected"}), ("说明 [S1]", {})):
            with self.subTest(text=text), self.assertRaises(ValueError):
                raw = json.dumps({"answer": text, "actions": actions})
                validate_merge(raw, [{"id": "F1"}], 1)

    def test_merge_requires_resolution_of_each_finding(self):
        review = checks("A")
        review["coverage"].update(verdict="fix", reason="未说明证据不足")
        self.responses["A"] = json.dumps(review)
        revised = "片段仅说明如何注册路由，未说明如何隐藏。[S1]"
        for action, status, final in (
            ("corrected", "merged", revised),
            ("unresolved", "unresolved", None),
        ):
            with self.subTest(action=action):
                self.responses["merge"] = json.dumps(
                    {
                        "answer": revised,
                        "actions": {"F1": action},
                    }
                )
                result = self.review("force")
                self.assertEqual((result["status"], result["final"]), (status, final))
                self.assertEqual(result["actions"], {"A.coverage": action})

    def test_missing_symbol_gets_independent_draft_from_official_passage_only(self):
        self.draft = "设置 include_in_schema 即可。[S1]"
        candidate = "在单条路由上设置 include_in_schema=False。[S2]"
        self.responses["recheck"] = json.dumps({"answer": candidate})
        result = self.review()
        self.assertEqual(result["status"], "new_draft")
        self.assertIsNone(result["final"])
        self.assertEqual(result["candidate"], candidate)
        self.assertEqual(result["extra"], ["c1"])
        stage, messages, _ = self.model.post.call_args.args
        self.assertEqual(stage, "recheck")
        self.assertEqual(
            json.loads(messages[-1]["content"]),
            {
                "question": self.question,
                "documents": {"S2": self.catalog[1]["text"]},
            },
        )

    def test_recheck_cannot_cite_unfocused_or_nonexistent_sources(self):
        self.draft = "设置 include_in_schema 即可。[S1]"
        for source in ("S1", "S3"):
            with self.subTest(source=source):
                self.responses["recheck"] = json.dumps({"answer": f"设置参数。[{source}]"})
                result = self.review()
                self.assertEqual(result["status"], "unresolved")
                self.assertIsNone(result["final"])

    def test_check_reuses_fast_draft_and_repeated_check_or_source_costs_nothing(self):
        search = Mock(runner=runner, catalog=self.catalog)
        search.compare.return_value = self.context, self.context, self.trace

        def send(url, **kwargs):
            payload = kwargs["json"]
            text = self.draft
            if "response_format" in payload:
                stage = "A" if "coverage" in payload["messages"][0]["content"] else "B"
                text = self.responses[stage]
            response = Mock(status_code=200)
            response.json.return_value = {
                "model": "offline",
                "usage": {"total_tokens": 10},
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            }
            return response

        http = Mock()
        http.post.side_effect = send
        app = Session(search, http, self.model.key)
        emit = Mock()
        app.ask(self.question, "fast", emit)
        self.assertEqual(http.post.call_count, 1)
        app.verify(emit=emit)
        self.assertEqual(app.last["review"]["final"], self.draft)
        self.assertEqual(http.post.call_count, 3)
        app.verify(emit=emit)
        app.source("S1", emit)
        self.assertIn(self.catalog[0]["text"], emit.call_args.args[0])
        self.assertEqual(http.post.call_count, 3)
        search.compare.assert_called_once_with(self.question, "fast")


class RequestTests(unittest.TestCase):
    def test_failed_attempts_count_towards_four_and_stages_cannot_repeat(self):
        http = Mock()
        http.post.side_effect = TimeoutError()
        calls = Calls(http, "offline-fixture")
        for stage in ("draft", "A", "B", "merge"):
            with self.assertRaises(TimeoutError):
                calls.post(stage, [], 10)
            with self.assertRaises(ValueError):
                calls.post(stage, [], 10)
        with self.assertRaises(ValueError):
            calls.post("recheck", [], 10)
        self.assertEqual(http.post.call_count, 4)
        self.assertEqual(len(calls.calls), 4)

    def test_question_and_outgoing_payload_cannot_echo_the_key(self):
        http = Mock()
        calls = Calls(http, "offline-fixture")
        with self.assertRaises(ValueError):
            guard("contains offline-fixture", calls.key)
        with self.assertRaises(ValueError):
            calls.post("draft", [{"role": "user", "content": calls.key}], 10)
        http.post.assert_not_called()


class SnapshotTests(unittest.TestCase):
    def test_snapshot_matches_corpus_and_metrics(self):
        from evaluation.adaptive.rescore import HERE, rescore

        expected = json.loads((HERE / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(rescore(), expected)

    def test_reject_wrong_chunk_digest(self):
        from evaluation.adaptive.rescore import resolve

        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            resolve(["doc@0:000000000000", 3], {"doc": {"content": "abc"}})


if __name__ == "__main__":
    unittest.main()
