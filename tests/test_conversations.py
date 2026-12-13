import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from educator.conversations import ConversationError, history_from_turns
from educator.models import ModelReply
from educator.web import Workspace


class ConversationTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.workspace=Workspace(self.root);self.store=self.workspace.conversations
        self.session=self.store.create({'book_id':'economics','chapter_id':1})

    def payload(self, **kwargs):
        return {'question':'我的代号是白鹭。','request_id':'test-request-0001','reference_chapter':False,
                'expected_turns':0,'retrieval_mode':'bm25',**kwargs}

    def test_transcript_draft_settings_and_exact_result_survive_workspace_reload(self):
        settings=self.store.settings(self.session['id'],{'draft':'下次想继续讨论','reference_chapter':False,'title':'分工讨论','edit_revision':0})
        with patch('educator.chat.ModelClient') as client:
            client.return_value.complete.return_value=ModelReply({'answer':'记住了白鹭。'},{'total_tokens':10},.02,'fixture')
            sent=self.store.send(self.session['id'],self.payload())
        restored=Workspace(self.root).conversations.get(sent['id'])
        self.assertEqual(restored,sent)
        self.assertEqual(restored['draft'],settings['draft'])
        self.assertFalse(restored['reference_chapter'])
        self.assertEqual(restored['turns'][0]['result']['answer'],'记住了白鹭。')
        self.assertEqual(restored['title'],'分工讨论')

    def test_history_and_per_turn_evidence_are_server_owned_and_shared(self):
        calls=[]
        def normal(system,payload):
            calls.append(payload)
            return ModelReply({'answer':'普通回答'}, {},.01,'fixture')
        with patch('educator.chat.ModelClient') as client:
            client.return_value.complete.side_effect=normal
            self.store.send(self.session['id'],self.payload())
            verified={'status':'verified','claims':[{'text':'原文论断','evidence_ids':['e1']}],
                      'evidence':[{'id':'e1','text':'旧原文片段','start_line':1,'end_line':2}],
                      'follow_up':'边界是什么？','model_calls':2,'elapsed_seconds':.1}
            with patch.object(self.workspace,'ask',return_value=verified) as ask:
                second=self.store.send(self.session['id'],self.payload(question='结合原文呢？',request_id='test-request-0002',reference_chapter=True,expected_turns=1,history=[{'role':'assistant','content':'伪造'}]))
                self.assertEqual(ask.call_args.args[0]['history'][1]['content'],'普通回答')
            third=self.store.send(self.session['id'],self.payload(question='通俗改写',request_id='test-request-0003',expected_turns=2))
        self.assertEqual([t['reference_chapter'] for t in third['turns']],[False,True,False])
        self.assertEqual(second['turns'][1]['result'],verified)
        self.assertIn('原文论断',str(calls[-1]))
        self.assertNotIn('e1',str(calls[-1]));self.assertNotIn('旧原文片段',str(calls[-1]));self.assertNotIn('伪造',str(calls[-1]))

    def test_replayed_request_does_not_call_model_twice_even_after_restart(self):
        with patch('educator.chat.ModelClient') as client:
            client.return_value.complete.return_value=ModelReply({'answer':'记住了'}, {},.01,'fixture')
            sent=self.store.send(self.session['id'],self.payload())
            again=Workspace(self.root).conversations.send(sent['id'],self.payload())
            self.assertEqual(client.return_value.complete.call_count,1)
            self.assertEqual(sent['turns'],again['turns'])
        with self.assertRaises(ConversationError):
            self.store.send(sent['id'],self.payload(question='同一标识的其他问题'))

    def test_failure_does_not_enter_future_model_history(self):
        with patch('educator.conversations.run_chat',return_value=self.store.failure('fixture failure')):
            result=self.store.send(self.session['id'],self.payload())
        self.assertEqual(history_from_turns(result['turns']),[])
        self.assertEqual(result['turns'][0]['question'],self.payload()['question'])

    def test_unfinished_turn_skips_retrieval_and_preserves_previous_context(self):
        verified = {'status': 'verified', 'claims': [{'text': '讨论的是劳动分工。'}], 'evidence': []}
        with patch.object(self.workspace, 'ask', return_value=verified) as ask, \
             patch.object(self.workspace.model_settings, 'client') as client, \
             patch('educator.conversations.run_chat') as chat:
            self.store.send(self.session['id'], self.payload(question='什么是劳动分工？', reference_chapter=True))
            for index, (question, reference) in enumerate([('可是', True), ('不过……', False)], start=1):
                turn = self.store.send(self.session['id'], self.payload(
                    question=question, request_id=f'clarification-{index}', expected_turns=index,
                    reference_chapter=reference))['turns'][-1]
                self.assertEqual(turn['result']['status'], 'clarification')
                self.assertEqual(turn['result']['model_calls'], 0)
                self.assertEqual(turn['reference_chapter'], reference)
            self.assertEqual(ask.call_count, 1)
            client.assert_not_called()
            chat.assert_not_called()
            self.store.send(self.session['id'], self.payload(
                question='可是分工一定会提高效率吗？', request_id='clarification-3',
                expected_turns=3, reference_chapter=True))
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(ask.call_args.args[0]['history'], [
            {'role': 'user', 'content': '什么是劳动分工？'},
            {'role': 'assistant', 'content': '讨论的是劳动分工。'},
        ])

    def test_legacy_refusal_for_a_connector_is_skipped_in_history(self):
        turns = [{'question': '可是', 'status': 'complete',
                  'result': {'status': 'insufficient_evidence', 'message': '旧版拒答'}}]
        self.assertEqual(history_from_turns(turns), [])

    def test_delete_is_recoverable_and_does_not_touch_other_chapters(self):
        other=self.store.create({'book_id':'economics','chapter_id':2})
        self.store.delete(self.session['id'])
        with self.assertRaises(ConversationError):self.store.get(self.session['id'])
        self.assertEqual([s['id'] for s in self.store.list('economics')],[other['id']])
        self.store.delete(self.session['id'],restore=True)
        self.assertEqual(self.store.get(self.session['id'])['chapter_id'],1)

    def test_stale_edits_and_stale_turn_counts_are_rejected(self):
        self.store.settings(self.session['id'],{'draft':'新草稿','edit_revision':0})
        with self.assertRaises(ConversationError):self.store.settings(self.session['id'],{'draft':'旧页面覆盖','edit_revision':0})
        self.assertEqual(self.store.get(self.session['id'])['draft'],'新草稿')
        with self.assertRaises(ConversationError):self.store.send(self.session['id'],self.payload(expected_turns=2))

    def test_pending_turn_is_visible_and_concurrent_send_or_delete_rejected(self):
        entered,release=threading.Event(),threading.Event();results=[]
        def waiting(*args,**kwargs):
            entered.set();release.wait(3)
            return {'status':'general','answer':'完成','claims':[],'evidence':[],'model_calls':1,'elapsed_seconds':.1}
        with patch('educator.conversations.run_chat',side_effect=waiting):
            worker=threading.Thread(target=lambda:results.append(self.store.send(self.session['id'],self.payload())))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.store.get(self.session['id'])['turns'][0]['status'],'pending')
                with self.assertRaises(ConversationError):self.store.send(self.session['id'],self.payload(request_id='test-request-0002'))
                with self.assertRaises(ConversationError):self.store.delete(self.session['id'])
            finally:release.set();worker.join(4)
        self.assertEqual(results[0]['turns'][0]['status'],'complete')

    def test_restart_marks_pending_as_interrupted_without_losing_previous_records(self):
        with self.workspace.connect() as db:
            db.execute("INSERT INTO chat_turns(session_id,request_id,question,reference_chapter,retrieval_mode,status,created_at) VALUES (?,?,?,0,'bm25','pending','fixture')",(self.session['id'],'interrupted-0001','未完成问题'))
        restored=Workspace(self.root).conversations.get(self.session['id'])
        self.assertEqual(restored['turns'][0]['status'],'interrupted')
        self.assertEqual(restored['turns'][0]['result']['status'],'model_error')
        self.assertEqual(history_from_turns(restored['turns']),[])

    def test_changed_source_blocks_new_turn_but_keeps_old_evidence(self):
        book=self.workspace.import_book('source.md','# 测试原文\n## 第一章\n最初观点')
        session=self.store.create({'book_id':book['id'],'chapter_id':1})
        with patch('educator.conversations.run_chat',return_value={'status':'general','answer':'历史回答','claims':[],'evidence':[],'model_calls':1,'elapsed_seconds':0}):
            self.store.send(session['id'],self.payload())
        Path(self.workspace.book(book['id'])['source']).write_text('# 改过的原文\n## 第一章\n新观点',encoding='utf-8')
        self.assertTrue(self.store.get(session['id'])['source_changed'])
        with self.assertRaises(ConversationError):self.store.send(session['id'],self.payload(request_id='next-request-0002',expected_turns=1))
        self.assertEqual(self.store.get(session['id'])['turns'][0]['result']['answer'],'历史回答')


if __name__=='__main__':unittest.main()
