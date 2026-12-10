import unittest
from evaluation.run import load_cases,annotate,summarize
from evaluation.score_answers import aggregate
from vendor.runner import covers_span


class Evaluation(unittest.TestCase):
    def test_frozen_dataset_matches_actual_corpus(self):
        cases,corpus,manifest=load_cases()
        self.assertEqual(len(cases),52)
        self.assertEqual(sum(bool(c["evidence_groups"]) for c in cases),46)
        self.assertEqual(sum(c["category"]=="cross_source" for c in cases),6)
        self.assertTrue(all(c["must_cover"] and len(c["must_cover"])==3 for c in cases))

    def test_overlapping_chunks_need_complete_span(self):
        evidence={"doc_id":"d","char_start":10,"char_end":40}
        a={"doc_id":"d","char_start":0,"char_end":25}
        b={"doc_id":"d","char_start":20,"char_end":50}
        self.assertFalse(covers_span([a],evidence))
        self.assertTrue(covers_span([a,b],evidence))
        self.assertFalse(covers_span([a,{**b,"char_start":30}],evidence))
        self.assertFalse(covers_span([{**b,"doc_id":"wrong"}],evidence))

    def test_neighbors_cannot_inflate_seed_score(self):
        case=dict(family="x",category="single_source",evidence_groups=[dict(id="g",description="target",
             alternatives=[dict(doc_id="d",char_start=10,char_end=20)])])
        row=dict(retrieved=[dict(doc_id="d",char_start=10,char_end=20,retrieval_origin="neighbor")],
                 status="retrieved_only",retrieval_seconds=1)
        score=annotate(row,case)["evaluation"]
        self.assertFalse(score["seed_any_group_hit_at_5"])
        self.assertTrue(score["context_all_groups"])

    def test_missing_and_error_are_not_dropped(self):
        case=dict(family="x",category="single_source",evidence_groups=[dict(id="g",description="target",
             alternatives=[dict(doc_id="d",char_start=10,char_end=20)])])
        row=annotate(dict(retrieved=[],status="error",retrieval_seconds=None),case)
        report=summarize([row])
        self.assertEqual(report["errors"],1)
        self.assertEqual(report["context_all_groups"],0)
        self.assertIsNone(report["automatic_answer_accuracy"])

    def test_rating_count_and_review_damage_are_explicit(self):
        cases=[{"id":"a"},{"id":"b"},{"id":"c"}]
        row=dict(id="a",draft_correct=True,final_correct=False,citation_supported=False,
                 abstention_appropriate=None,reviewer="test",evidence_note="fixture",run_fingerprint="fixture")
        report=aggregate(cases,[row])
        self.assertEqual(report["review_damaged"],1)
        self.assertEqual(report["missing"],["b","c"])
        self.assertEqual(report["abstention"]["rated"],0)
        with self.assertRaises(ValueError):aggregate(cases,[row,row])
        with self.assertRaises(ValueError):aggregate(cases,[{**row,"final_correct":"yes"}])

    def test_unreviewed_final_is_not_a_failure_and_runs_cannot_mix(self):
        row=dict(id="a",draft_correct=True,final_correct=None,reviewer="test",
                 evidence_note="draft only",run_fingerprint="one")
        report=aggregate([{"id":"a"}],[row])
        self.assertEqual(report["final"]["rated"],0)
        self.assertEqual(report["paired_ratings"],0)
        self.assertEqual(report["review_damaged"],0)
        with self.assertRaises(ValueError):
            aggregate([{"id":"a"},{"id":"b"}],[row,{**row,"id":"b","run_fingerprint":"two"}])
