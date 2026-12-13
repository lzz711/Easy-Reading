"""Deterministic control-flow tests, not a real-model learning-quality evaluation."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from educator.learning import run_learning, validate_turn
from educator.models import ModelReply, ModelAPIError
from educator.web import Workspace


GOOD = {"safe": True, "claims_supported": True, "feedback_grounded": True, "question_sound": True, "reason": "fixture"}


class CoachFixture:
    def __init__(self):
        self.payloads = []
        self.failure = False
        self.bad_review = False

    def complete(self, system, payload):
        self.payloads.append(deepcopy(payload))
        if self.failure:
            raise RuntimeError("fixture outage")
        if "draft" in payload:
            data = {**GOOD, "question_sound": not self.bad_review}
        else:
            data = {"answerable": True, "claims": [], "feedback": [], "question": "", "scenario": ""}
            if payload["finishing"]:
                user = next(turn["text"] for turn in payload["history"] if turn["action"] == "respond")
                data["feedback"] = [{"quote": user, "note": "这是你的最初表达，尚需在新情境检验。"}]
            else:
                data["question"] = "这个概念成立需要什么条件？"
        return ModelReply(data, {"total_tokens": 10}, .01, "scripted-control-flow-fixture")


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Workspace(Path(self.temporary.name))
        self.client = CoachFixture()
        self.addCleanup(patch.stopall)
        patch("educator.learning.ModelClient", return_value=self.client).start()
        patch.object(self.workspace, "status", return_value={"model_configured": True}).start()
        self.count = 0

    def send(self, previous=None, mode="socratic", action="respond", text="我想理解需求", **extra):
        self.count += 1
        payload = {"book_id": "economics", "chapter_id": 1, "mode": mode, "action": action, "text": text,
                   "request_id": f"request-{self.count:04d}", "revision": previous["progress"]["revision"] if previous else 0,
                   "session_id": previous["session_id"] if previous else None, **extra}
        return self.workspace.learn(payload)

    def test_each_mode_has_distinct_server_plan_and_bounded_user_rounds(self):
        for mode in ["socratic", "feynman", "debate"]:
            previous = None
            steps = []
            for _ in range(5):
                previous = self.send(previous, mode)
                self.assertEqual(previous["status"], "verified")
                steps.append(previous["progress"]["step"])
            self.assertEqual(steps, [0, 1, 2, 3, 3])
            self.assertTrue(previous["progress"]["closed"])
            self.assertEqual(previous["recap"]["answers"], 5)
            self.assertFalse(previous["recap"]["early"])
            with self.assertRaises(ValueError):
                self.send(previous, mode)
        self.assertEqual({p["mode"] for p in self.client.payloads}, {"socratic", "feynman", "debate"})
        self.assertEqual(len({tuple(self.send(mode=m)["progress"]["steps"]) for m in ["socratic", "feynman", "debate"]}), 3)

    def test_hints_do_not_advance_and_assistance_is_bounded(self):
        previous = self.send()
        for action in ["hint", "explain", "hint"]:
            previous = self.send(previous, action=action, text="")
            self.assertEqual(previous["progress"]["responses"], 1)
            self.assertEqual(previous["progress"]["step"], 0)
        with self.assertRaises(ValueError):
            self.send(previous, action="hint", text="")
        previous = self.send(previous)
        self.assertEqual(previous["progress"]["assistance"], 0)
        self.assertEqual(previous["progress"]["step"], 1)

    def test_failed_call_and_failed_verification_never_advance_or_publish(self):
        previous = self.send()
        self.client.failure = True
        failed = self.send(previous)
        self.assertEqual(failed["status"], "model_error")
        self.assertEqual(failed["progress"], previous["progress"])
        self.client.failure = False
        self.client.bad_review = True
        failed = self.send(failed)
        self.assertEqual(failed["status"], "verification_failed")
        self.assertEqual(failed["model_calls"], 4)
        self.assertEqual(failed["progress"], previous["progress"])
        self.assertEqual(failed["question"], "")
        self.assertEqual(failed["feedback"], [])

    def test_history_is_server_owned_scope_bound_and_replay_survives_reload(self):
        first = self.send(request_id="same-request-0001", history=[{"text": "FAKE"}], responses=99, closed=True)
        self.assertEqual(self.client.payloads[0]["history"], [])
        with self.assertRaises(ValueError):
            self.send(first, revision=0)
        for override in [{"mode": "debate"}, {"chapter_id": 2}]:
            with self.assertRaises(ValueError):
                self.send(first, **override)
        before = len(self.client.payloads)
        reloaded = Workspace(self.workspace.root)
        replay = reloaded.learn({"book_id": "economics", "chapter_id": 1, "mode": "socratic", "text": "我想理解需求",
                                 "session_id": first["session_id"], "revision": 0, "request_id": "same-request-0001"})
        self.assertEqual(replay, first)
        self.assertEqual(len(self.client.payloads), before)
        initial_retry = reloaded.learn({"book_id": "economics", "chapter_id": 1, "mode": "socratic", "text": "我想理解需求",
                                       "revision": 0, "request_id": "same-request-0001"})
        self.assertEqual(initial_retry, first)
        self.assertEqual(len(self.client.payloads), before)
        second = self.send(first, text="我认为这里需要保持其他条件不变")
        self.assertEqual(self.client.payloads[-2]["history"][0]["text"], "我想理解需求")
        self.assertEqual(second["progress"]["responses"], 2)

    def test_early_recap_does_not_invent_later_expression(self):
        first = self.send(mode="debate", text="我认为原文观点有条件")
        last = self.send(first, mode="debate", action="finish", text="")
        self.assertTrue(last["progress"]["closed"])
        self.assertTrue(last["recap"]["early"])
        self.assertEqual(last["recap"]["initial"], last["recap"]["latest"])

    def test_missing_model_has_no_simulated_coaching_or_progress(self):
        with patch.object(self.workspace, "status", return_value={"model_configured": False}):
            result = self.send()
        self.assertEqual(result["model_calls"], 0)
        self.assertEqual(result["progress"]["responses"], 0)
        self.assertEqual(result["question"], "")
        self.assertFalse(self.client.payloads)

    def test_safe_model_error_is_visible_without_advancing_session(self):
        first = self.send()
        with patch.object(self.client, "complete", side_effect=ModelAPIError("timeout", "模型服务响应超时。")):
            failed = self.send(first)
        self.assertEqual(failed["error_code"], "timeout")
        self.assertEqual(failed["progress"], first["progress"])
        self.assertIn("模型服务响应超时", failed["message"])

    def test_learning_context_never_leaks_adjacent_chapters(self):
        book = self.workspace.import_book("bounds.md", "# Test\n## First\nFIRST ONLY\n## Second\nSECOND ONLY")
        book = self.workspace.book(book["id"])
        chapter = self.workspace.chapter(book, 2)
        evidence = self.workspace.learning_evidence(book, chapter, "FIRST")
        self.assertTrue(evidence)
        self.assertNotIn("FIRST ONLY", json.dumps(evidence))
        self.assertIn("SECOND ONLY", json.dumps(evidence))
        self.assertTrue(all(item["start_line"] >= chapter["start_line"] and item["end_line"] <= chapter["end_line"] for item in evidence))

    def test_validation_blocks_fake_citations_fake_user_quotes_and_multi_questions(self):
        draft = {"answerable": True, "claims": [], "feedback": [], "question": "原因是什么？", "scenario": ""}
        for bad in [{**draft, "claims": [{"text": "事实", "evidence_ids": ["fake"]}]},
                    {**draft, "feedback": [{"quote": "用户没说过", "note": "你已掌握"}]},
                    {**draft, "question": "原因是什么？边界呢？"}]:
            with self.assertRaises(ValueError):
                validate_turn(bad, [{"id": "real"}], ["真实表达"], False)


if __name__ == "__main__":
    unittest.main()
