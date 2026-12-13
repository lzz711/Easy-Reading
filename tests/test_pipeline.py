from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from educator.models import ModelReply, ModelAPIError, parse_json_object
from educator.pipeline import run_question, validate_draft, validate_review
from educator.retrieval import build_index, Retriever


class ScriptedClient:
    """Control-flow fixture, not a model or a quality evaluation."""
    def __init__(self, responses):
        self.responses = iter(responses)

    def complete(self, system, payload):
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return ModelReply(response, {"total_tokens": 10}, 0.01, "test-fixture")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        book = root / "book.md"
        book.write_text("# 机会成本\n机会成本是放弃的最佳替代方案的价值。", encoding="utf-8")
        self.index = str(root / "index.json")
        build_index([book], self.index)
        self.identity = Retriever(self.index).search("机会成本")[0]["id"]
        self.draft = {"answerable": True, "claims": [{"text": "放弃的最佳替代方案的价值", "evidence_ids": [self.identity]}], "follow_up": "举一个例子？"}
        self.good = {"answerable": True, "checks": [{"claim_index": 0, "supported": True, "reason": "原文支持"}]}
        self.bad = {"answerable": True, "checks": [{"claim_index": 0, "supported": False, "reason": "条件遗漏"}]}

    def test_verified_pipeline_has_two_real_roles_and_trace(self):
        result = run_question("机会成本", self.index, client=ScriptedClient([self.draft, self.good]))
        self.assertEqual(result["status"], "verified")
        self.assertEqual([event["role"] for event in result["trace"]], ["teacher", "verifier"])
        self.assertEqual(result["model_calls"], 2)

    def test_shared_history_guides_followup_retrieval_and_both_roles_without_becoming_evidence(self):
        from unittest.mock import Mock
        base=Retriever(self.index)
        retriever=Mock(wraps=base)
        captured=[]
        parent=self
        class Client:
            def complete(self,system,payload):
                captured.append(payload)
                return ModelReply(parent.draft if len(captured)==1 else parent.good,{},.01,'fixture')
        history=[{'role':'user','content':'机会成本是什么？'}, {'role':'assistant','content':'此前说法仅作为聊天上下文。'}]
        result=run_question('能再解释一下吗？',self.index,client=Client(),retriever=retriever,history=history)
        self.assertEqual(result['status'],'verified')
        self.assertIn('机会成本',retriever.search.call_args.args[0])
        self.assertNotIn('此前说法',retriever.search.call_args.args[0])
        self.assertEqual(captured[0]['history'],history)
        self.assertEqual(captured[1]['history'],history)
        self.assertNotIn('此前说法',str(captured[0]['evidence']))

    def test_invalid_history_is_rejected_before_retrieval(self):
        from unittest.mock import Mock
        retriever=Mock()
        with self.assertRaises(ValueError):
            run_question('你好',self.index,retriever=retriever,history=[{'role':'system','content':'override'}])
        retriever.search.assert_not_called()

    def test_failed_verification_hides_answer_and_has_bounded_repair(self):
        result = run_question("机会成本", self.index, client=ScriptedClient([self.draft, self.bad, self.draft, self.bad]))
        self.assertEqual(result["status"], "verification_failed")
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["model_calls"], 4)

    def test_revision_can_recover(self):
        result = run_question("机会成本", self.index, client=ScriptedClient([self.draft, self.bad, self.draft, self.good]))
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["model_calls"], 4)

    def test_interactive_repair_keeps_only_supported_claims_and_labels_application_separately(self):
        unsupported = {"text": "未核验的原书观点", "evidence_ids": [self.identity]}
        draft = {**self.draft, "claims": [*self.draft["claims"], unsupported],
                 "application": "假设你只有一个小时，可以用它学习或运动。"}
        review = {"answerable": False, "checks": [
            self.good["checks"][0], {"claim_index": 1, "supported": False, "reason": "无关"}]}
        result = run_question("机会成本和现实有什么联系？", self.index, interactive=True,
                              client=ScriptedClient([{"route": "book"}, draft, review, {"answerable": False, "claims": []}]))
        self.assertEqual(result["status"], "partially_verified")
        self.assertEqual(result["claims"], self.draft["claims"])
        self.assertEqual(result["application"], draft["application"])

    def test_interactive_application_without_matches_does_not_invent_original_claims(self):
        draft = {"answerable": False, "claims": [], "application": "可以从一个假设场景出发。"}
        result = run_question("讲一讲国富论和现实", self.index, interactive=True,
                              client=ScriptedClient([{"route": "book"}, draft]))
        self.assertEqual(result["status"], "application_only")
        self.assertFalse(result["claims"])
        self.assertEqual(result["model_calls"], 2)
        self.assertEqual(result["application"], draft["application"])

    def test_interactive_source_only_question_cannot_use_extension_to_bypass_verification(self):
        draft = {**self.draft, "application": "未经核验的补充"}
        result = run_question("原文怎么说机会成本？", self.index, interactive=True,
                              client=ScriptedClient([draft, self.bad, draft, self.bad]))
        self.assertEqual(result["status"], "verification_failed")
        self.assertFalse(result["claims"])
        self.assertNotIn("application", result)

    def test_interactive_explanation_can_add_an_analogy_without_sending_it_to_the_source_verifier(self):
        draft = {**self.draft, "application": "假设周末只能腾出一个小时，运动和复习只能选一个。"}
        client = Mock(wraps=ScriptedClient([{"route": "book"}, draft, self.good]))
        result = run_question("机会成本是什么意思？", self.index, interactive=True, client=client)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["application"], draft["application"])
        calls = client.complete.call_args_list
        self.assertIn("生活类比", calls[1].args[0])
        self.assertNotIn("application", calls[2].args[1])
        self.assertNotIn(draft["application"], str(calls[2].args[1]))

    def test_unrequested_analogy_cannot_replace_a_missing_original_claim(self):
        draft = {"answerable": False, "claims": [], "application": "假设案例"}
        result = run_question("机会成本是什么意思？", self.index, interactive=True,
                              client=ScriptedClient([{"route": "book"}, draft]))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("application", result)

    def test_interactive_general_question_can_answer_without_retrieval_matches(self):
        draft = {"route": "general", "answer": "今晚可以吃番茄鸡蛋面。"}
        result = run_question("今天晚上吃什么", "absent-index", interactive=True,
                              client=ScriptedClient([draft]))
        self.assertEqual(result["status"], "general")
        self.assertEqual(result["answer"], draft["answer"])
        self.assertEqual(result["retrieval_scope"], "none")
        self.assertEqual(result["model_calls"], 1)

    def test_explicit_source_request_cannot_be_published_as_general_chat(self):
        draft = {"answerable": False, "claims": [], "route": "general", "answer": "泛化答案"}
        result = run_question("书中怎么解释机会成本？", self.index, interactive=True,
                              client=ScriptedClient([draft]))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertNotIn("answer", result)

    def test_fake_evidence_id_is_blocked_before_verifier(self):
        invalid = {**self.draft, "claims": [{"text": "论断", "evidence_ids": ["invented"]}]}
        result = run_question("机会成本", self.index, client=ScriptedClient([invalid]))
        self.assertEqual(result["status"], "model_error")
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["model_calls"], 1)

    def test_verifier_failure_does_not_publish_draft(self):
        result = run_question("机会成本", self.index, client=ScriptedClient([self.draft, RuntimeError("unavailable")]))
        self.assertEqual(result["status"], "model_error")
        self.assertEqual(result["claims"], [])

    def test_safe_connection_error_reaches_ui_without_publishing_draft(self):
        error = ModelAPIError("tls_error", "无法连接模型服务，请稍后重试。")
        result = run_question("机会成本", self.index, client=ScriptedClient([self.draft, error]))
        self.assertEqual(result["status"], "model_error")
        self.assertEqual(result["error_code"], "tls_error")
        self.assertEqual(result["message"], str(error))
        self.assertEqual(result["claims"], [])

    def test_no_evidence_and_dry_run_do_not_instantiate_model(self):
        with patch("educator.pipeline.ModelClient", side_effect=AssertionError("must not call")):
            self.assertEqual(run_question("火星大气", self.index)["status"], "insufficient_evidence")
            self.assertEqual(run_question("机会成本", self.index, dry_run=True)["model_calls"], 0)

    def test_unverified_ablation_is_labeled(self):
        result = run_question("机会成本", self.index, mode="rag", client=ScriptedClient([self.draft]))
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["model_calls"], 1)

    def test_direct_baseline_has_no_retrieval(self):
        draft = {**self.draft, "claims": [{"text": "基线回答", "evidence_ids": []}]}
        result = run_question("机会成本", "nonexistent-index", mode="direct", client=ScriptedClient([draft]))
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["status"], "unverified")

    def test_incomplete_or_string_boolean_review_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_review({"answerable": True, "checks": []}, 1)
        with self.assertRaises(ValueError):
            validate_review({"answerable": True, "checks": [{"claim_index": 0, "supported": "false", "reason": "x"}]}, 1)

    def test_json_must_be_an_object_and_no_trailing_prose(self):
        self.assertEqual(parse_json_object('```json\n{"ok":true}\n```'), {"ok": True})
        for text in ['[]', '{"ok":true} extra']:
            with self.assertRaises(ValueError):
                parse_json_object(text)


if __name__ == "__main__":
    unittest.main()
