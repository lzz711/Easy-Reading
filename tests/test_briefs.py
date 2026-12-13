from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from educator.briefs import Briefs, brief_budget, validate_brief
from educator.models import ModelReply


SOURCE = '## 三类学习\n本节比较三种学习任务，关注各自使用的信息和反馈。\n监督学习通过带标签的样本学习预测。\n无监督学习寻找数据中的结构。\n强化学习通过与环境交互获得奖励。'
DATA = {'lead': '本节区分三种学习任务及其使用的信息。', 'points': [
    {'title': '监督学习', 'body': '使用标签进行训练。', 'quote': '监督学习通过带标签的样本学习预测。'},
    {'title': '无监督学习', 'body': '从没有标签的数据中寻找结构。', 'quote': '无监督学习寻找数据中的结构。'},
    {'title': '强化学习', 'body': '根据环境反馈学习行动。', 'quote': '强化学习通过与环境交互获得奖励。'},
]}


class Client:
    provider, model, base_url = 'test', 'test-model', 'https://test.invalid'

    def __init__(self):
        self.calls = 0
        self.payloads = []

    def complete(self, system, payload):
        self.calls += 1
        self.payloads.append(payload)
        return ModelReply(DATA, {'total_tokens': 123}, .1, self.model)


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.client = Client()
        self.store = Briefs(Path(self.folder.name) / 'briefs.sqlite', lambda: self.client)
        self.book = {'id': 'test', 'title': '测试书'}
        self.chapter = {'id': 2, 'title': '三类学习', 'start_line': 40}

    def test_source_is_complete_cache_is_reused_and_source_changes_invalidate_it(self):
        first = self.store.generate(self.book, self.chapter, SOURCE)
        self.assertEqual(first['status'], 'ready')
        spans = self.client.payloads[0]['source']
        self.assertEqual(''.join(span['text'] for span in spans), SOURCE)
        self.assertEqual(spans[0]['id'], 'S1')
        self.assertIn('用自己的话复述', self.client.payloads[0]['reading_goal'])
        again = self.store.generate(self.book, self.chapter, SOURCE)
        self.assertTrue(again['cached'])
        self.assertEqual(again['new_model_calls'], 0)
        self.assertEqual(again['usage'], first['usage'])
        self.assertEqual(self.client.calls, 1)
        reopened = Briefs(self.store.database, lambda: self.client)
        self.assertEqual(reopened.peek(self.book, self.chapter, SOURCE)['status'], 'ready')
        self.assertIsNone(reopened.peek(self.book, self.chapter, SOURCE + '\n追加材料'))
        with patch('educator.briefs.SYSTEM', 'Different editorial instructions'):
            self.assertIsNone(reopened.peek(self.book, self.chapter, SOURCE))
        self.client.model = 'changed-model'
        self.assertIsNone(reopened.peek(self.book, self.chapter, SOURCE))

    def test_quote_offsets_refer_to_original_not_collapsed_pdf_lines(self):
        source = SOURCE.replace('标签', '标\n签')
        result = validate_brief(DATA, source, 40)
        citation = result['evidence'][0]
        self.assertEqual((citation['start_line'], citation['end_line']), (42, 43))
        self.assertEqual(citation['text'], '监督学习通过带标\n签的样本学习预测。')
        with self.assertRaises(ValueError):
            validate_brief(DATA, source.replace('奖励', '惩罚'), 40)

    def test_short_excerpt_does_not_require_padding_and_over_budget_is_rejected(self):
        budget = brief_budget(SOURCE)
        self.assertLess(budget['max_chars'], len(''.join(SOURCE.split())))
        self.assertEqual(brief_budget(SOURCE * 100)['max_chars'], 1800)
        one = {**DATA, 'points': DATA['points'][:1]}
        self.assertEqual(len(validate_brief(one, SOURCE, 40, budget)['points']), 1)
        too_long = {**one, 'points': [{**one['points'][0], 'body': '甲' * budget['max_chars']}]}
        with self.assertRaisesRegex(ValueError, 'brief too long'):
            validate_brief(too_long, SOURCE, 40, budget)

    def test_reference_sections_and_oversized_chapters_make_no_model_calls(self):
        self.assertEqual(self.store.generate(self.book, {**self.chapter, 'title': '目录'}, SOURCE)['status'], 'reference_only')
        with patch('educator.briefs.MAX_SOURCE_TOKENS', 10):
            result = self.store.generate(self.book, self.chapter, SOURCE)
        self.assertEqual(result['status'], 'too_long')
        self.assertEqual(self.client.calls, 0)

    def test_failed_validation_is_not_shown_or_automatically_repeated(self):
        with patch.object(self.client, 'complete', return_value=ModelReply({'lead': 'bad'}, {'total_tokens': 9}, .1, 'test')) as complete:
            result = self.store.generate(self.book, self.chapter, SOURCE)
            self.assertEqual(result['status'], 'error')
            self.assertNotIn('lead', result)
            self.assertEqual(result['usage']['total_tokens'], 18)
            self.store.generate(self.book, self.chapter, SOURCE)
            self.assertEqual(complete.call_count, 2)
        result = self.store.generate(self.book, self.chapter, SOURCE, retry=True)
        self.assertEqual(result['status'], 'ready')

    def test_older_brief_can_be_updated_without_losing_it_if_update_fails(self):
        with patch.object(Briefs, 'editorial_version', None):
            old = self.store.generate(self.book, self.chapter, SOURCE)
        self.assertTrue(self.store.peek(self.book, self.chapter, SOURCE)['can_refresh'])
        with patch.object(self.client, 'complete', return_value=ModelReply({}, {}, .1, 'test')):
            failed = self.store.generate(self.book, self.chapter, SOURCE, retry=True)
        self.assertEqual(failed['lead'], old['lead'])
        self.assertTrue(failed['refresh_error'])
        self.assertTrue(self.store.peek(self.book, self.chapter, SOURCE)['can_refresh'])
        newer = self.store.generate(self.book, self.chapter, SOURCE, retry=True)
        self.assertEqual(newer['editorial_version'], 3)
        self.assertNotIn('can_refresh', self.store.peek(self.book, self.chapter, SOURCE))

    def test_retry_repairs_unknown_source_id_and_preserves_exact_excerpt(self):
        invalid = {**DATA, 'points': [{'title': '监督学习', 'body': '使用标签训练。', 'source_id': 'S99'}]}
        valid = {**invalid, 'points': [{**invalid['points'][0], 'source_id': 'S1'}]}
        replies = [ModelReply(data, {'total_tokens': 10}, .2, 'test') for data in (invalid, valid)]
        with patch.object(self.client, 'complete', side_effect=replies) as complete:
            result = self.store.generate(self.book, self.chapter, SOURCE)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['new_model_calls'], 2)
        self.assertEqual(result['usage']['total_tokens'], 20)
        citation = result['evidence'][0]
        self.assertEqual(citation['text'], SOURCE)
        self.assertEqual((citation['start_line'], citation['end_line']), (40, 44))
        self.assertIn('引用编号或摘录无法定位', complete.call_args.args[0])

    def test_concurrent_request_does_not_duplicate_paid_generation(self):
        entered, release = threading.Event(), threading.Event()
        complete = self.client.complete
        def blocked(*args):
            entered.set()
            release.wait(3)
            return complete(*args)
        with patch.object(self.client, 'complete', side_effect=blocked), ThreadPoolExecutor() as pool:
            future = pool.submit(self.store.generate, self.book, self.chapter, SOURCE)
            try:
                self.assertTrue(entered.wait(2))
                waiting = self.store.generate(self.book, self.chapter, SOURCE)
                self.assertEqual(waiting['status'], 'generating')
                self.assertEqual(waiting['started_at_ms'], self.store.peek(self.book, self.chapter, SOURCE)['started_at_ms'])
            finally:
                release.set()
            result = future.result()
            self.assertEqual(result['status'], 'ready')
            self.assertGreaterEqual(result['generation_seconds'], 0)
        self.assertEqual(self.client.calls, 1)


if __name__ == '__main__':
    unittest.main()
