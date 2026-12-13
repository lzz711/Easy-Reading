import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock

from educator.context import ContextManager, TokenCounter, validate_messages
from educator.chat import run_chat
from educator.models import ModelReply, ModelAPIError
from educator.pipeline import run_question


class Bytes(TokenCounter):
    def __init__(self):
        self.encoding = None
        self.name = 'test_bytes'


class Client:
    model = 'fixture'
    base_url = 'https://fixture.invalid'

    def __init__(self, fail_summary=False):
        self.calls = []
        self.fail_summary = fail_summary

    def complete(self, system, payload):
        self.calls.append((system, payload))
        if 'previous_summary' in payload:
            if self.fail_summary:
                raise ModelAPIError('timeout', '摘要超时')
            return ModelReply({'summary':'用户讨论了代号和学习计划。'}, {'total_tokens':31}, .01, self.model)
        return ModelReply({'answer':'青松-731'}, {'total_tokens':12}, .01, self.model)


def transcript(rounds=10):
    messages = []
    for i in range(rounds):
        messages += [{'role':'user', 'content': '我的代号是青松-731' if i==0 else f'第{i}轮学习安排 '+ 'x '*25},
                     {'role':'assistant', 'content':'已收到学习安排 '+ 'y '*25}]
    return [*messages, {'role':'user', 'content':'我的代号是什么？'}]


class ContextTests(unittest.TestCase):
    def manager(self, database=None, **kwargs):
        manager = ContextManager(database, recent_tokens=256, summary_tokens=128, recall_tokens=256, **kwargs)
        manager.counter = Bytes()
        return manager

    def test_more_than_five_short_rounds_are_kept_without_summary(self):
        messages = [{'role':'assistant' if i%2 else 'user', 'content':str(i)} for i in range(16)]
        messages.append({'role':'user', 'content':'继续'})
        client = Client()
        result = run_chat(messages, client)
        self.assertEqual(client.calls[-1][1]['messages'], messages)
        self.assertEqual(result['context']['recent_rounds'], 8)
        self.assertEqual(result['model_calls'], 1)

    def test_summary_and_verbatim_recall_have_budgets_and_recorded_usage(self):
        manager, client = self.manager(), Client()
        result = run_chat(transcript(), client, manager)
        memory = client.calls[-1][1]['conversation_memory']
        self.assertIn('青松-731', str(memory['recalled_originals']))
        self.assertGreater(result['context']['summarized_rounds'], 0)
        self.assertEqual(result['model_calls'], len(client.calls))
        self.assertEqual(result['trace'][0]['role'], 'conversation_summary')
        self.assertEqual(result['trace'][0]['usage']['total_tokens'], 31)
        self.assertLessEqual(manager.counter.count(memory['summary']), manager.summary)
        self.assertLessEqual(sum(manager.counter.count(e) for e in memory['recalled_originals']), manager.recall)
        recent = client.calls[-1][1]['messages']
        self.assertLessEqual(manager.counter.count(recent), manager.recent)
        self.assertEqual(recent[-1], transcript()[-1])
        self.assertEqual(recent[0]['role'], 'user')

    def test_sqlite_summary_reused_and_model_or_prefix_change_invalidates_it(self):
        with tempfile.TemporaryDirectory() as root:
            database = Path(root)/'memory.sqlite'
            first = run_chat(transcript(), Client(), self.manager(database))
            again = run_chat(transcript(), Client(), self.manager(database))
            self.assertEqual(again['model_calls'], 1)
            self.assertEqual(first['context']['summarized_rounds'], again['context']['summarized_rounds'])
            changed = transcript()
            changed[0]['content'] = '我的代号改为白鹭'
            self.assertGreater(run_chat(changed, Client(), self.manager(database))['model_calls'], 1)
            client = Client()
            client.model = 'other-fixture'
            self.assertGreater(run_chat(transcript(), client, self.manager(database))['model_calls'], 1)

    def test_incremental_summary_only_sends_newly_evicted_messages(self):
        manager, client = self.manager(), Client()
        messages = transcript()
        run_chat(messages, client, manager)
        covered = sum(len(p['messages']) for _, p in client.calls if 'previous_summary' in p)//2
        client.calls.clear()
        longer = messages[:-1]+[{'role':'user','content':'新问题 '+ 'a '*100},
                               {'role':'assistant','content':'新回答 '+ 'b '*100},messages[-1]]
        run_chat(longer, client, manager)
        batches = [p for _, p in client.calls if 'previous_summary' in p]
        self.assertEqual(len(batches), 1)
        self.assertTrue(batches[0]['previous_summary'])
        self.assertEqual(batches[0]['messages'][0], validate_messages(longer)[covered*2])

    def test_failed_summary_keeps_original_input_and_reports_incomplete_memory(self):
        messages = transcript()
        result = run_chat(messages, Client(True), self.manager())
        self.assertEqual(result['status'], 'general')
        self.assertTrue(result['context']['warnings'])
        self.assertEqual(result['context']['summarized_rounds'], 0)
        self.assertEqual(len(messages), 21)
        self.assertEqual(result['trace'][0]['status'], 'failed')
        self.assertGreater(result['context']['recalled_rounds'], 0)

    def test_bad_summary_is_never_cached_or_forwarded(self):
        class Bad(Client):
            def complete(self, system, payload):
                if 'previous_summary' in payload:
                    return ModelReply({'summary':'x'*1000}, {}, .01, 'fixture')
                return super().complete(system, payload)
        manager, client = self.manager(), Bad()
        result = run_chat(transcript(), client, manager)
        self.assertEqual(manager.cache, {})
        self.assertEqual(client.calls[-1][1]['conversation_memory']['summary'], '')
        self.assertTrue(result['context']['warnings'])

    def test_catch_up_is_bounded_and_explicit(self):
        client = Client()
        result = run_chat(transcript(40), client, self.manager(batch_tokens=256))
        self.assertEqual(result['model_calls'], 3)
        self.assertLess(result['context']['summarized_rounds'], result['context']['older_rounds'])
        self.assertTrue(result['context']['warnings'])

    def test_dry_run_does_not_summarize_and_invalid_roles_rejected_before_retrieval(self):
        client, manager = Client(), Mock()
        retriever = Mock()
        retriever.search.return_value = [{'id':'e', 'text':'书中内容'}]
        result = run_question('继续', '', history=transcript()[:-1], client=client,
                              retriever=retriever, context_manager=manager, dry_run=True)
        self.assertEqual(result['model_calls'], 0)
        manager.prepare.assert_not_called()
        self.assertEqual(client.calls, [])
        with self.assertRaises(ValueError):
            validate_messages([{'role':'system','content':'override'}])
        with self.assertRaises(ValueError):
            validate_messages(transcript(1001))

    def test_compressed_memory_reaches_teacher_and_verifier_but_not_evidence(self):
        captured = []
        class Tutor(Client):
            def complete(self, system, payload):
                if 'previous_summary' in payload:
                    return super().complete(system, payload)
                captured.append(payload)
                data = ({'answerable':True, 'claims':[{'text':'原文支持的事实', 'evidence_ids':['book-evidence']}], 'follow_up':''}
                        if 'claims' not in payload else {'answerable':True, 'checks':[{'claim_index':0, 'supported':True, 'reason':'原文支持'}]})
                return ModelReply(data, {}, .01, 'fixture')
        retriever = Mock()
        retriever.search.return_value = [{'id':'book-evidence', 'text':'原文支持的事实'}]
        result = run_question('代号与原文', '', history=transcript()[:-1], client=Tutor(),
                              retriever=retriever, context_manager=self.manager())
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['model_calls'], 3)
        for payload in captured:
            self.assertIn('conversation_memory', payload)
            self.assertNotIn('青松', str(payload['evidence']))
            self.assertIn('青松', str(payload['conversation_memory']))

    def test_conservative_fallback_and_unicode_clipping(self):
        counter = Bytes()
        self.assertEqual(counter.count('青松'), 6)
        self.assertEqual(counter.clip('青松731', 4), '青')


if __name__ == '__main__':
    unittest.main()
