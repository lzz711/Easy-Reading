import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from educator.web import Workspace
from tests.http_fixture import running_api
from educator.models import ModelOutputError, ModelReply
from tests.test_book_import import epub_bytes, docx_bytes, pdf_bytes
from educator.ocr_import import write_json


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Workspace(Path(self.temporary.name))
        self.base = self.enterContext(running_api(self.workspace))

    def request(self, path, payload=None):
        request = Request(self.base + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    def test_existing_chapter_has_real_materials_and_verbatim_evidence(self):
        chapter = self.request("/api/books/wealth/chapters/2")
        self.assertIn("论分工", chapter["lesson"])
        self.assertEqual(len(chapter["overview"]["cards"]), 3)
        lines = Path(chapter["evidence"][0]["source"]).read_text(encoding="utf-8").splitlines()
        for evidence in chapter["evidence"]:
            self.assertIn(evidence["text"], lines[evidence["start_line"] - 1])
        self.assertIn("未经过", chapter["material_origin"])

    def test_atlas_draft_uses_only_book_metadata_and_terrain(self):
        text = "这是一段测试简介。" * 12 + "\n\n地图上的内湖对应作品里水边的生活。"
        with patch("educator.web.ModelClient") as factory:
            complete = factory.return_value.complete
            complete.return_value = ModelReply({"status": "ready", "summary": text}, {}, 0, "fixture")
            result = self.request("/api/atlas/summary", {
                "title": " 瓦尔登湖 ", "author": "梭罗", "terrain": "内湖与盆地", "other": "忽略",
            })
            self.assertEqual(result, {"status": "ready", "summary": text})
            self.assertEqual(complete.call_args.args[1],
                             {"title": "瓦尔登湖", "author": "梭罗", "terrain": "内湖与盆地"})

    def test_atlas_draft_validates_and_reports_model_availability(self):
        fields = {"title": "书名", "author": "作者", "terrain": "高山"}
        with patch("educator.web.ModelClient", side_effect=ValueError) as factory:
            with self.assertRaises(HTTPError) as invalid:
                self.request("/api/atlas/summary", {**fields, "terrain": "自造地形"})
            self.assertEqual(invalid.exception.code, 400)
            invalid.exception.close()
            factory.assert_not_called()
            with self.assertRaises(HTTPError) as unavailable:
                self.request("/api/atlas/summary", fields)
            self.assertEqual(unavailable.exception.code, 503)
            unavailable.exception.close()

    def test_builtin_book_outline_links_to_real_chapters_without_using_a_model(self):
        with patch.object(self.workspace.outlines, 'client_factory', side_effect=AssertionError):
            result = self.request('/api/books/wealth/outline')
        overview = result['overview']
        chapter_ids = {chapter['id'] for chapter in result['chapters']}
        self.assertEqual(overview['origin'], 'editorial')
        self.assertEqual(len(overview['threads']), 6)
        self.assertEqual(overview['threads'][0]['chapter_ids'], [2, 3, 4])
        self.assertTrue(all(set(thread['chapter_ids']) <= chapter_ids for thread in overview['threads']))

    def test_imported_outline_is_opt_in_rejects_unknown_chapters_and_caches_the_result(self):
        book = self.workspace.import_book('outline.md', '# 测试书\n## 概念\n材料足以解释基本概念。\n## 应用\n这里展示如何把概念应用到实际问题。')
        address = f'/api/books/{book["id"]}/outline'
        from tests.test_briefs import Client
        client = Client()
        valid = {'lead': '这本书从概念走向实际应用。', 'threads': [
            {'title': '从概念到应用', 'body': '先读概念，再看如何解决问题。', 'chapter_ids': [2, 1]}]}
        invalid = {**valid, 'threads': [{**valid['threads'][0], 'chapter_ids': [99]}]}
        replies = [ModelReply(value, {}, .01, client.model) for value in (invalid, valid)]
        with patch.object(self.workspace.outlines, 'client_factory', return_value=client), \
             patch.object(client, 'complete', side_effect=replies) as complete:
            initial = self.request(address)
            self.assertEqual(initial['overview']['status'], 'empty')
            self.assertEqual(len(initial['chapters']), 2)
            self.assertEqual(complete.call_count, 0)
            self.assertEqual(self.request(address, {})['overview']['status'], 'error')
            ready = self.request(address, {'retry': True})['overview']
            self.assertEqual(ready['threads'][0]['chapter_ids'], [1, 2])
            self.assertEqual(ready['sampled_chapters'], 2)
            self.assertTrue(self.request(address)['overview']['cached'])
            self.assertEqual(complete.call_count, 2)

    def test_book_guide_is_opt_in_and_cached_separately(self):
        book = self.workspace.import_book('guide.md', '# 测试书\n## 第一节\n'
                                          + '讲一个具体的例子。' * 18 + '\n## 第二节\n' + '解释例子的意义。' * 18)
        url = f'/api/books/{book["id"]}/guide'
        from tests.test_briefs import Client
        client = Client()
        guide = {'hook': '先从一个具体问题说起。', 'closing': '如果想弄清这个问题，可以从第一节读起。',
                 'start_chapter_id': 1, 'sections': [
                     {'title': '一个例子', 'body': '先看例子是如何展开的。', 'chapter_ids': [1]},
                     {'title': '例子背后的关系', 'body': '再看这个例子说明了什么。', 'chapter_ids': [2]}]}
        invalid = {**guide, 'start_chapter_id': 99}
        with patch.object(self.workspace.guides, 'client_factory', return_value=client), \
             patch.object(client, 'complete', side_effect=[ModelReply(data, {}, .1, client.model)
                                                            for data in (invalid, guide)]) as complete:
            self.assertEqual(self.request(url)['overview']['status'], 'empty')
            self.assertEqual(complete.call_count, 0)
            self.assertEqual(self.request(url, {})['overview']['status'], 'error')
            ready = self.request(url, {'retry': True})['overview']
            self.assertEqual(ready['sections'], guide['sections'])
            self.assertEqual(ready['sampled_chapters'], 2)
            self.assertTrue(self.request(url)['overview']['cached'])
            self.assertEqual(complete.call_count, 2)
        builtin = self.request('/api/books/wealth/guide')
        ids = {chapter['id'] for chapter in builtin['chapters']}
        self.assertEqual(builtin['overview']['origin'], 'editorial')
        for section in builtin['overview']['sections']:
            self.assertTrue(set(section['chapter_ids']) <= ids)

    def test_imported_lesson_keeps_raw_text_out_and_caches_structured_result(self):
        source = """# 测试书
## 学习任务
监督学习通过带标签的样本学习预测。
无监督学习寻找数据中的结构，训练样本通常没有预先定义的类别。
两类学习方法的目标与需要的数据都不同，选择时要先确定解决的问题。"""
        book = self.workspace.import_book('learning.md', source)
        address = f'/api/books/{book["id"]}/chapters/1'
        payload = {'book_id': book['id'], 'chapter_id': 1}
        output = {'lead': '先问训练样本里有没有现成答案。',
                  'extension': {'title': '没有标签时先做什么', 'body': '假设手上只有一批照片，可以先观察相似的照片怎样聚成组。'},
                  'questions': [{'question': '如果只有照片没有标签，你打算先做什么？', 'hint': '先想清楚手上有哪些信息。'}],
                  'sections': [
                      {'title': '有答案，学预测', 'key_idea': '标签告诉模型该学什么。',
                       'paragraphs': ['有标签时可以预测。\n\n- 给训练图片贴上**标签**。\n- 给新图片分类。'],
                       'quote': '监督学习通过带标签的样本学习预测。'},
                      {'title': '没答案，找结构', 'key_idea': '相似样本可以聚在一起。',
                       'paragraphs': ['训练阶段无需知道每张图片的类别。'],
                       'quote': '无监督学习寻找数据中的结构'}]}
        from tests.test_briefs import Client
        client = Client()
        with patch.object(self.workspace.lessons, 'client_factory', return_value=client), \
             patch.object(client, 'complete', return_value=ModelReply(output, {}, .01, client.model)) as complete:
            initial = self.request(address)
            self.assertEqual(initial['lesson'], '')
            self.assertIsNone(initial['walkthrough'])
            self.assertEqual(complete.call_count, 0)
            self.request('/api/materials/lesson', payload)
            lesson = self.request(address)['walkthrough']
            self.assertEqual(lesson['extension'], output['extension'])
            self.assertEqual(lesson['questions'], output['questions'])
            self.assertEqual(lesson['sections'][0]['paragraphs'], output['sections'][0]['paragraphs'])
            self.assertIn(lesson['evidence'][0]['text'], initial['original'])
            self.assertTrue(self.request('/api/materials/lesson', payload)['cached'])
            self.assertEqual(complete.call_count, 1)
            self.assertEqual(complete.call_args.args[1]['source'], [{'id': 'S1', 'text': initial['original'].strip()}])

    def test_import_and_notes_persist_across_workspace_instances(self):
        book = self.request("/api/books", {"filename": "new.md", "content": "# 测试书\n## 概念\n机会成本是最佳替代方案的价值。"})
        self.assertEqual(book['import_info']['generation_mode'], 'manual')
        chapters = self.request(f"/api/books/{book['id']}/chapters")
        self.assertEqual(chapters[0]["title"], "概念")
        self.request("/api/notes", {"book_id": book["id"], "chapter_id": 1, "body": "我自己的理解"})
        reloaded = Workspace(self.workspace.root)
        self.assertEqual(reloaded.notes()[0]["body"], "我自己的理解")
        self.assertTrue(any(item["id"] == book["id"] for item in reloaded.books()))

    def test_import_persists_automatic_generation_without_generating_on_the_server(self):
        with patch.object(self.workspace.briefs, 'generate', side_effect=AssertionError):
            book = self.request('/api/books', {'filename': 'read.md', 'content': '# 测试书\n## 章节\n原文内容。',
                                               'generation_mode': 'on_open'})
            chapter = self.request(f'/api/books/{book["id"]}/chapters/1')
        self.assertEqual(chapter['book']['import_info']['generation_mode'], 'on_open')
        self.assertIsNone(chapter['brief'])

    def test_weread_search_uses_official_links_and_keeps_credentials_server_side(self):
        safe = 'https://weread.qq.com/web/reader/fixture'
        payload = {'results': [{'books': [
            {'bookInfo': {'title': '书名', 'author': '作者', 'readerLink': safe}},
            {'bookInfo': {'title': '不安全的链接', 'readerLink': 'https://weread.qq.com.example.org/book'}},
        ]}]}
        with patch.dict('os.environ', {'WEREAD_API_KEY': 'wrk-fallback'}), \
             patch('educator.weread.build_opener') as opener:
            self.assertEqual(self.request('/api/weread/settings', {'api_key': 'wrk-fixture'}), {'configured': True})
            with self.assertRaises(HTTPError) as invalid:
                self.request('/api/weread/settings', {'api_key': 'invalid'})
            self.assertEqual(invalid.exception.code, 400)
            invalid.exception.close()
            opener.return_value.open.return_value = BytesIO(json.dumps(payload).encode())
            result = self.request('/api/weread/search', {'query': '书名'})
        self.assertEqual(result, {'status': 'ok', 'books': [{'title': '书名', 'author': '作者', 'url': safe}]})
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://i.weread.qq.com/api/agent/gateway')
        self.assertEqual(request.get_header('Authorization'), 'Bearer wrk-fixture')
        self.assertEqual(json.loads(request.data)['keyword'], '书名')

    def test_model_settings_test_save_reopen_and_use_for_atlas(self):
        path = self.workspace.root / 'model-settings.json'
        base = '/api/model/settings'
        metadata = {'title': '瓦尔登湖', 'author': '梭罗', 'terrain': '内湖与盆地'}
        key = 'unit-test-placeholder'
        with patch('educator.models.ModelClient.complete') as complete:
            complete.return_value = ModelReply({'translation': '书'}, {}, 0, 'deepseek-flash')
            tested = self.request(base + '/test', {'model': 'deepseek-flash', 'api_key': key})
            self.assertFalse(path.exists())
            self.assertEqual(complete.call_args.args[1]['word'], 'book')
            self.assertEqual(complete.call_args.kwargs['max_tokens'], 128)
            saved = self.request(base + '/save', tested)
            self.assertTrue(saved['model_status']['model_configured'])
            self.assertEqual(Workspace(self.workspace.root).model_client().model, 'deepseek-flash')
            self.assertNotIn(key, json.dumps(self.request('/api/state')))
            with self.assertRaises(HTTPError) as reused:
                self.request(base + '/save', tested)
            self.assertEqual(reused.exception.code, 409)
            reused.exception.close()

            complete.return_value = ModelReply({'status': 'ready', 'summary': '这是一段测试简介。' * 12}, {}, 0, 'deepseek-flash')
            self.assertEqual(self.request('/api/atlas/summary', metadata)['status'], 'ready')
            self.assertEqual(complete.call_args.args[1], metadata)

    def test_model_services_replace_active_settings_without_migrating_legacy_secrets(self):
        path = self.workspace.root / 'model-settings.json'
        path.write_text('{"model":"deepseek-flash","api_key":"legacy-fixture"}', encoding='utf-8')
        legacy = self.request('/api/state')['status']
        self.assertEqual(legacy['model_connection']['service'], 'deepseek')
        self.assertNotIn('legacy-fixture', json.dumps(legacy))

        payload = {'service': 'dashscope', 'model': 'qwen-plus', 'api_key': 'unit-test-placeholder'}
        with patch('educator.models.ModelClient.complete', autospec=True) as complete:
            complete.return_value = ModelReply({'ok': True}, {}, 0, 'qwen-plus')
            tested = self.request('/api/model/settings/test', payload)
            self.assertEqual(self.workspace.model_client().service, 'deepseek')
            tested_client = complete.call_args.args[0]
            self.assertEqual(tested_client.base_url, 'https://dashscope.aliyuncs.com/compatible-mode/v1')
            self.assertEqual(tested_client.thinking, 'auto')
            self.assertEqual(complete.call_args.args[2]['word'], 'book')
            saved = self.request('/api/model/settings/save', tested)['model_status']
        self.assertEqual(saved['model_connection']['service'], 'dashscope')
        self.assertEqual(saved['model'], 'qwen-plus')
        self.assertNotIn(payload['api_key'], json.dumps(saved))

        with patch('educator.models.ModelClient.complete') as complete:
            for address in ('http://remote.example/v1', 'https://user:pass@example.com/v1', 'https://example.com/v1?key=value'):
                with self.subTest(address=address), self.assertRaises(HTTPError) as rejected:
                    self.request('/api/model/settings/test', {**payload, 'service': 'custom', 'base_url': address})
                self.assertEqual(rejected.exception.code, 400)
                rejected.exception.close()
            complete.assert_not_called()

    def test_failed_model_test_preserves_settings_and_nonlocal_requests_are_denied(self):
        path = self.workspace.root / 'model-settings.json'
        path.write_text('{"model":"deepseek-flash","api_key":"previous-fixture"}', encoding='utf-8')
        previous = path.read_bytes()
        payload = {'model': 'deepseek-v4-pro', 'api_key': 'unit-test-placeholder'}
        url = self.base + '/api/model/settings/test'
        with patch('educator.models.ModelClient.complete', side_effect=RuntimeError('hidden fixture')):
            with self.assertRaises(HTTPError) as failed:
                self.request('/api/model/settings/test', payload)
            self.assertEqual(failed.exception.code, 502)
            self.assertNotIn(b'hidden fixture', failed.exception.read())
            failed.exception.close()
        with patch('educator.models.ModelClient.complete', side_effect=ModelOutputError('empty_response', '空白回复')):
            with self.assertRaises(HTTPError) as blank:
                self.request('/api/model/settings/test', payload)
            self.assertEqual(blank.exception.code, 502)
            message = json.load(blank.exception)['error']
            blank.exception.close()
            self.assertIn('空白回复', message)
            self.assertIn('高级选项', message)
        request = Request(url, data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json', 'Origin': 'https://remote.example'})
        with self.assertRaises(HTTPError) as denied:
            urlopen(request, timeout=5)
        self.assertEqual(denied.exception.code, 403)
        denied.exception.close()
        self.assertEqual(path.read_bytes(), previous)

    def test_weread_settings_rejects_nonlocal_host_and_cross_origin(self):
        for headers in ({'Host': 'remote.example'}, {'Origin': 'https://remote.example'}):
            request = Request(self.base + '/api/weread/settings', data=b'{"api_key":"wrk-fixture"}',
                              headers={'Content-Type': 'application/json', **headers})
            with self.assertRaises(HTTPError) as denied:
                urlopen(request, timeout=5)
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
        self.assertFalse((self.workspace.root / 'weread.key').exists())

    def test_import_keeps_opening_text_before_the_first_chapter_without_changing_ids(self):
        text = '# 测试书\n\n开篇说明：请先理解学习目标。\n\n## 第一章\n第一章正文。\n\n## 第二章\n第二章正文。'
        book = self.workspace.import_book('preface.md', text)
        chapters = self.workspace.chapters(self.workspace.book(book['id']))
        self.assertEqual([chapter['id'] for chapter in chapters], [1, 2])
        self.assertEqual([chapter['title'] for chapter in chapters], ['第一章', '第二章'])
        first = self.workspace.chapter_content(book['id'], 1)
        self.assertIn('开篇说明：请先理解学习目标。', first['original'])
        self.assertNotIn('第二章正文', first['original'])
        self.assertTrue(self.workspace.retriever(self.workspace.book(book['id'])).search('学习目标'))

    def test_binary_import_api_converts_all_three_formats_without_model_calls(self):
        with patch("educator.models.ModelClient.complete", side_effect=AssertionError("imports must stay local")):
            for filename, data in [("book.epub", epub_bytes()), ("book.docx", docx_bytes()), ("book.pdf", pdf_bytes())]:
                book = self.request("/api/books", {"filename": filename, "content_base64": base64.b64encode(data).decode("ascii")})
                self.assertEqual(book["chapter_count"], 2)
                self.assertEqual(book["import_info"]["format"], filename.split(".")[-1])
                self.assertNotIn("source", book)
                self.assertTrue(self.request(f"/api/books/{book['id']}/chapters/1")["original"])

    def test_scanned_pdf_error_is_specific_and_does_not_add_an_empty_book(self):
        count = len(self.workspace.books())
        with self.assertRaises(HTTPError) as caught:
            self.request("/api/books", {"filename": "scan.pdf", "content_base64": base64.b64encode(pdf_bytes(("",))).decode("ascii")})
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("OCR", json.loads(caught.exception.read())["error"])
        caught.exception.close()
        self.assertEqual(len(self.workspace.books()), count)

    def test_pdf_review_api_requires_confirmation_and_serves_scoped_page_images(self):
        with patch.object(self.workspace.import_jobs, "_launch"):
            job = self.request("/api/import-jobs", {"filename": "scan.pdf", "content_base64": base64.b64encode(pdf_bytes()).decode("ascii")})
        self.assertEqual(job["status"], "processing")
        folder = self.workspace.import_jobs.folder(job["id"])
        job.update(status="review")
        write_json(folder / "job.json", job)
        write_json(folder / "result.json", {"pages": [{"number": 1, "text": "OCR fixture", "method": "ocr", "low_confidence_lines": 0}], "warnings": []})
        (folder / "page-1.png").write_bytes(b"test-png-controller-fixture")
        review = self.request(f'/api/import-jobs/{job["id"]}')
        self.assertEqual(review["pages"][0]["text"], "OCR fixture")
        self.assertEqual(len(self.workspace.books()), 2)
        saved = self.request(f'/api/import-jobs/{job["id"]}/confirm', {"pages": ["校对后的机会成本解释"]})
        book = saved["book"]
        self.assertTrue(book["import_info"]["review_confirmed"])
        with urlopen(f'{self.base}/api/books/{book["id"]}/pages/1.png', timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(response.read(), b"test-png-controller-fixture")
        with self.assertRaises(HTTPError) as caught:
            self.request('/api/import-jobs/' + 'a' * 32)
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()

    def test_missing_model_returns_retrieval_without_fake_answer(self):
        with patch.object(self.workspace, "status", return_value={"model_configured": False}):
            result = self.request("/api/ask", {"book_id": "economics", "chapter_id": 1, "question": "需求和需求量有什么区别？"})
        self.assertEqual(result["status"], "retrieval_only")
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["model_calls"], 0)
        self.assertTrue(result["evidence"])

    def test_learning_endpoint_requires_mode_and_has_no_fake_fallback(self):
        with patch.object(self.workspace, "status", return_value={"model_configured": False}):
            result = self.request("/api/learn", {"book_id": "economics", "chapter_id": 1,
                                  "mode": "feynman", "text": "我的理解是需求有一定条件", "request_id": "http-test-0001"})
        self.assertEqual(result["progress"]["mode"], "feynman")
        self.assertEqual(result["progress"]["revision"], 0)
        self.assertEqual(result["model_calls"], 0)
        self.assertEqual(result["question"], "")
        with self.assertRaises(HTTPError) as caught:
            self.request("/api/learn", {"book_id": "economics", "chapter_id": 1, "mode": "invalid", "text": "x", "request_id": "http-test-0002"})
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()

    def test_cjk_question_can_inspect_selected_english_chapter_context(self):
        with patch.object(self.workspace, "status", return_value={"model_configured": False}):
            result = self.request("/api/ask", {"book_id": "wealth", "chapter_id": 2, "question": "为什么分工能提高生产力？"})
        self.assertTrue(result["evidence"])
        self.assertTrue(all(evidence["retrieval_method"] == "chapter_context" for evidence in result["evidence"]))
        self.assertEqual(result["retrieval_scope"], "selected_chapter")

    def test_invalid_book_chapter_and_upload_fail(self):
        for path, payload in [("/api/books", {"filename": "bad.exe", "content": "data"}), ("/api/books", {"filename": "empty.md", "content": ""}),
                              ("/api/notes", {"book_id": "wealth", "chapter_id": 999, "body": "text"}),
                              ("/api/ask", {"book_id": "missing", "chapter_id": 1, "question": "x"})]:
            with self.assertRaises(HTTPError) as caught:
                self.request(path, payload)
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()

    def test_retrieval_status_and_explicit_keyword_mode_need_no_remote_request(self):
        from educator.vector_search import RetrievalServiceError
        with patch.object(self.workspace, 'vector_cache', side_effect=RetrievalServiceError('not configured')):
            status = self.request('/api/books/economics/retrieval')
            self.assertFalse(status['configured'])
            self.assertEqual(status['strategy']['strategy'], 'structure')
            with patch.object(self.workspace, 'status', return_value={'model_configured':False}):
                result = self.request('/api/ask', {'book_id':'economics','chapter_id':1,'question':'需求量', 'retrieval_mode':'bm25'})
            self.assertEqual(result['retrieval']['actual'], 'bm25')
            self.assertTrue(result['evidence'])
            self.assertEqual(result['model_calls'], 0)

    def test_normal_chat_endpoint_does_not_read_or_retrieve_books(self):
        from educator.models import ModelReply
        with patch.object(self.workspace,'book',side_effect=AssertionError('ordinary chat must not load books')), \
             patch.object(self.workspace,'question_retriever',side_effect=AssertionError('ordinary chat must not retrieve')), \
             patch('educator.chat.ModelClient') as client:
            client.return_value.complete.return_value=ModelReply({'answer':'你好，有什么想聊的？'}, {}, .01, 'fixture')
            result=self.request('/api/chat',{'messages':[{'role':'user','content':'你好'}]})
            payload=client.return_value.complete.call_args.args[1]
        self.assertEqual(payload,{'messages':[{'role':'user','content':'你好'}]})
        self.assertEqual(result['status'],'general')
        self.assertEqual(result['evidence'],[])

    def test_cross_origin_post_and_project_secret_file_are_rejected(self):
        request = Request(self.base + "/api/books", data=b'{}', headers={"Content-Type": "application/json", "Origin": "https://example.org"})
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()
        for path in ["/../.env", "/.env", "/api/unknown"]:
            with self.assertRaises(HTTPError) as caught:
                urlopen(self.base + path, timeout=5)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()

    def test_conversation_http_lifecycle_and_stale_edits(self):
        created=self.request('/api/conversations',{'book_id':'economics','chapter_id':1})
        base='/api/conversations/'+created['id']
        saved=self.request(base+'/settings',{'title':'继续讨论','draft':'未发送的问题','reference_chapter':False,'edit_revision':0})
        self.assertEqual(self.request(base)['draft'],'未发送的问题')
        self.assertEqual(self.request('/api/conversations?book_id=economics&chapter_id=1')[0]['title'],'继续讨论')
        with self.assertRaises(HTTPError) as caught:self.request(base+'/settings',{'draft':'覆盖','edit_revision':0})
        self.assertEqual(caught.exception.code,409);caught.exception.close()
        self.assertEqual(saved['edit_revision'],1)
        self.request(base+'/delete',{})
        self.assertEqual(self.request('/api/conversations?book_id=economics'),[])
        self.request(base+'/restore',{})
        self.assertEqual(self.request(base)['draft'],'未发送的问题')

    def test_saved_chat_send_replay_uses_server_history_and_preserves_result(self):
        created=self.request('/api/conversations',{'book_id':'economics','chapter_id':1})
        base='/api/conversations/'+created['id']
        fixture={'status':'general','answer':'这是HTTP控制流程夹具','claims':[],'evidence':[],'model_calls':1,'elapsed_seconds':.01}
        payload={'question':'你好','request_id':'http-replay-0001','reference_chapter':False,'retrieval_mode':'bm25','expected_turns':0}
        with patch('educator.conversations.run_chat',return_value=fixture) as model:
            result=self.request(base+'/send',payload)
            self.assertEqual(self.request(base+'/send',payload)['turns'],result['turns'])
        self.assertEqual(model.call_count,1)
        self.assertEqual(self.request(base)['turns'][0]['result'],fixture)

    def test_chapter_chat_greeting_skips_retrieval_and_keeps_reference_preference(self):
        created = self.request('/api/conversations', {'book_id': 'wealth', 'chapter_id': 1})
        endpoint = '/api/conversations/' + created['id'] + '/send'
        payload = {'question': '在吗？', 'request_id': 'greeting-0001', 'reference_chapter': True,
                   'expected_turns': 0}
        with patch.object(self.workspace, 'question_retriever') as retrieve, \
             patch.object(self.workspace.model_settings, 'client') as client:
            turn = self.request(endpoint, payload)['turns'][0]
        retrieve.assert_not_called()
        client.assert_not_called()
        self.assertTrue(turn['reference_chapter'])
        self.assertEqual(turn['result']['status'], 'greeting')
        self.assertIn('在。', turn['result']['answer'])

    def test_chapter_chat_routes_casual_turn_then_returns_to_book_verification(self):
        created = self.request('/api/conversations', {'book_id': 'economics', 'chapter_id': 1})
        endpoint = '/api/conversations/' + created['id'] + '/send'
        flags = {'reference_chapter': True, 'retrieval_mode': 'bm25'}

        def reply(system, payload):
            if payload['question'] == '今天晚上吃什么':
                self.assertNotIn('evidence', payload)
                draft = {'route': 'general', 'answer': '可以吃番茄鸡蛋面。'}
            elif payload['question'] == 'jiushi':
                self.assertNotIn('evidence', payload)
                draft = {'route': 'clarify', 'answer': '你是想说「就是」吗？可以继续说。'}
            elif 'claims' in payload:
                draft = {'answerable': True, 'checks': [
                    {'claim_index': 0, 'supported': True, 'reason': 'fixture'}]}
            else:
                self.assertIn('evidence', payload)
                self.assertNotIn('jiushi', [message['content'] for message in payload['history']])
                draft = {'answerable': True, 'claims': [
                    {'text': '原文中的需求量定义', 'evidence_ids': [payload['evidence'][0]['id']]}]}
            return ModelReply(draft, {}, .01, 'fixture')

        with patch.object(self.workspace, 'status', return_value={'model_configured': True}), \
             patch.object(self.workspace.model_settings, 'client') as client, \
             patch.object(self.workspace, 'question_retriever', wraps=self.workspace.question_retriever) as retrieve:
            client.return_value.complete.side_effect = reply
            casual = self.request(endpoint, {**flags, 'question': '今天晚上吃什么',
                                               'request_id': 'routing-0001', 'expected_turns': 0})['turns'][0]
            unclear = self.request(endpoint, {**flags, 'question': 'jiushi',
                                                'request_id': 'routing-0002', 'expected_turns': 1})['turns'][1]
            retrieve.assert_not_called()
            book = self.request(endpoint, {**flags, 'question': '书中怎么解释需求量？',
                                             'request_id': 'routing-0003', 'expected_turns': 2})['turns'][2]
            retrieve.assert_called_once()
        self.assertTrue(casual['reference_chapter'])
        self.assertEqual(casual['result']['answer'], '可以吃番茄鸡蛋面。')
        self.assertEqual(casual['result']['evidence'], [])
        self.assertNotIn('retrieval', casual['result'])
        self.assertEqual(unclear['result']['status'], 'clarification')
        self.assertEqual(unclear['result']['retrieval_scope'], 'none')
        self.assertEqual(book['result']['status'], 'verified')
        self.assertEqual(client.return_value.complete.call_count, 4)

    def test_study_plan_streams_real_steps_before_model_completion_and_saves_the_plan(self):
        session = self.request('/api/conversations', {'book_id': 'wealth', 'chapter_id': 1})
        endpoint = '/api/conversations/' + session['id'] + '/send'
        payload = {'question': '我不知道怎么学习国富论', 'request_id': 'study-plan-0001',
                   'reference_chapter': True, 'expected_turns': 0}
        request = Request(self.base + endpoint, data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/x-ndjson'})
        resume = threading.Event()

        def plan(system, model_input):
            self.assertIn('怎样学', system)
            self.assertIn('论分工', model_input['contents'])
            self.assertNotIn('evidence', model_input)
            if not resume.wait(5):
                raise AssertionError('model returned before the client received progress')
            return ModelReply({'answer': '今天先读「论分工」，用自己的话解释一个分工例子。'}, {}, .01, 'fixture')

        with patch.object(self.workspace, 'status', return_value={'model_configured': True}), \
             patch.object(self.workspace.model_settings, 'client') as client, \
             patch.object(self.workspace, 'question_retriever') as retrieve:
            client.return_value.complete.side_effect = plan
            with urlopen(request, timeout=10) as response:
                try:
                    self.assertEqual(response.headers.get_content_type(), 'application/x-ndjson')
                    steps = [json.loads(response.readline()) for _ in range(2)]
                    self.assertEqual([event['type'] for event in steps], ['step', 'step'])
                    self.assertEqual([event['value']['kind'] for event in steps], ['contents', 'planner'])
                    saved = self.request('/api/conversations/' + session['id'])
                    self.assertEqual(saved['turns'][0]['status'], 'pending')
                finally:
                    resume.set()
                final = json.loads(response.readline())
            retrieve.assert_not_called()
        self.assertEqual(final['type'], 'result')
        result = final['value']['turns'][0]['result']
        self.assertEqual(result['status'], 'study_plan')
        self.assertIn('今天先读', result['answer'])
        self.assertEqual(result['steps'], [event['value'] for event in steps])


if __name__ == "__main__":
    unittest.main()
