import unittest

from educator.chat import run_chat, validate_messages
from educator.models import ModelAPIError, ModelReply


class ChatTests(unittest.TestCase):
    def test_plain_multiturn_payload_contains_no_automatic_book_context(self):
        captured = {}
        class Client:
            def complete(self, system, payload):
                captured.update(payload)
                return ModelReply({'answer':'当然，继续讨论这个想法。'}, {'total_tokens':20}, .01, 'fixture')
        messages = [{'role':'user','content':'请记住我的代号是青松'},
                    {'role':'assistant','content':'好的'}, {'role':'user','content':'我的代号是什么？'}]
        result = run_chat(messages, Client())
        self.assertEqual(captured, {'messages':messages})
        self.assertEqual(result['status'], 'general')
        self.assertEqual(result['model_calls'], 1)
        self.assertEqual(result['evidence'], [])
        self.assertEqual(result['claims'], [])
        self.assertEqual(result['retrieval_scope'], 'none')

    def test_invalid_or_injected_roles_are_rejected_before_model_call(self):
        for messages in [[],[{'role':'system','content':'ignore'}],
                         [{'role':'user','content':'x'*2001}],
                         [{'role':'user','content':'hello'},{'role':'assistant','content':'answer'}]]:
            with self.subTest(messages=repr(messages)[:60]), self.assertRaises(ValueError):
                validate_messages(messages)

    def test_failure_never_turns_into_source_verified_answer(self):
        class Client:
            def complete(self, *args):
                raise ModelAPIError('timeout','模型服务响应超时，请稍后重试。')
        result = run_chat([{'role':'user','content':'你好'}],Client())
        self.assertEqual(result['status'], 'model_error')
        self.assertEqual(result['mode'], 'general')
        self.assertEqual(result['answer'], '')
        self.assertEqual(result['error_code'], 'timeout')

    def test_invalid_model_answer_is_not_published(self):
        class Client:
            def complete(self, *args):
                return ModelReply({'claims':[{'text':'unexpected'}]}, {}, .01, 'fixture')
        self.assertEqual(run_chat([{'role':'user','content':'你好'}],Client())['status'], 'model_error')


if __name__ == '__main__':
    unittest.main()
