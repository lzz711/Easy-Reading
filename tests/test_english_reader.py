from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock

from educator.english_reader import EnglishReader, build_edition
from educator.web import Workspace


class EnglishReaderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Workspace(Path(self.temp.name))
        self.service = self.workspace.english

    def test_demo_and_library_are_scoped_and_persistent(self):
        data = self.workspace.chapter_content('economics',1)
        edition = self.service.get(data)['edition']
        self.assertEqual(len(edition['paragraphs']),3)
        self.assertEqual(edition['origin'],'sample')
        sentence = edition['paragraphs'][0]['sentences'][0]
        payload = {'edition':edition['id'],'kind':'word','sentence_id':sentence['id'],'term':'Demand'}
        item = self.service.save(payload)
        self.assertEqual(self.service.save(payload)['id'],item['id'])
        with self.assertRaises(ValueError):
            self.service.save({**payload,'sentence_id':'not in edition'})
        reopened = EnglishReader(Path(self.temp.name))
        self.assertEqual(reopened.saved()[0]['sentence'],sentence['text'])
        self.assertEqual(reopened.get(data)['edition']['id'],edition['id'])
        self.assertTrue(reopened.get({**data,'original':data['original']+'Updated'},selected=edition['id'])['source_changed'])
        self.assertEqual(reopened.get(self.workspace.chapter_content('economics',2),selected=edition['id'])['status'],'unavailable')

    def test_translation_reuses_chinese_brief_and_cached_edition(self):
        data = self.workspace.chapter_content('economics',2)
        data['brief'] = {'status':'ready', 'points':[{'body':'需求价格弹性衡量敏感程度。','title':'弹性','evidence_id':'a'}],
                         'evidence':[{'id':'a','start_line':10,'end_line':10}]}
        client = Mock()
        client.complete.return_value.data = {'title':'Elasticity','paragraphs':[{'id':'p1','sentences':['Elasticity measures responsiveness.']}]}
        client.complete.return_value.usage = {'total_tokens':50}
        self.service.model_factory = lambda: client
        self.assertEqual(self.service.get(data)['status'],'empty')
        entered, release = threading.Event(), threading.Event()
        def translate(*args):
            entered.set()
            if not release.wait(5):
                raise AssertionError('Translation test did not release')
            return client.complete.return_value
        client.complete.side_effect = translate
        with ThreadPoolExecutor() as executor:
            future = executor.submit(self.service.get, data, generate=True)
            try:
                self.assertTrue(entered.wait(5))
                waiting = self.service.get(data)
                self.assertEqual(waiting['status'], 'generating')
                self.assertEqual(waiting, self.service.get(data, generate=True))
            finally:
                release.set()
            result = future.result()
        self.assertGreaterEqual(result['edition']['generation_seconds'], 0)
        self.assertEqual(result['edition']['paragraphs'][0]['zh'],data['brief']['points'][0]['body'])
        self.assertEqual(result['edition']['paragraphs'][0]['sentences'][0]['id'],'p1-s1')
        self.assertEqual(self.service.get(data,generate=True),result | {'source_changed':False})
        client.complete.assert_called_once()

    def test_reordered_translation_is_rejected(self):
        paragraphs = [{'id':'p1'},{'id':'p2'}]
        model = {'title':'Test','paragraphs':[{'id':'p2'},{'id':'p1'}]}
        with self.assertRaisesRegex(ValueError,'错位'):
            build_edition({}, {}, 'src', paragraphs, model,'model')

    def test_curated_dictionary_fallback(self):
        self.assertEqual(self.service.lookup('Policies')['term'],'policy')
        self.assertIn('需求曲线',self.service.lookup('demand curve')['definition'])
        self.assertNotIn('definition',self.service.lookup('not_a_real_word'))
