"""Local, server-owned chat transcripts with idempotent model requests."""
import hashlib
import json
from pathlib import Path
import re
import threading
import uuid
from datetime import datetime, timezone

from educator.chat import continuation_reply, is_incomplete_turn, run_chat
from educator.context import validate_messages


def now():
    return datetime.now(timezone.utc).isoformat()


class ConversationError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def history_from_turns(turns):
    history = []
    for turn in turns:
        result = turn.get('result') or {}
        if turn['status'] != 'complete' or result.get('status') == 'model_error':
            continue
        if result.get('status') == 'clarification' or (
            result.get('status') in {'insufficient_evidence', 'verification_failed'}
            and is_incomplete_turn(turn['question'])
        ):
            continue
        if result.get('status') in {'general', 'greeting', 'study_plan'}:
            reply = result['answer']
        elif result.get('claims') or result.get('application'):
            reply = '\n'.join(c['text'] for c in result.get('claims', []))
            if result.get('application'):
                reply += '\n延伸分析（未做原文核验）：' + result['application']
            if result.get('follow_up'):
                reply += '\n继续思考：' + result['follow_up']
            reply = reply[:12000]
        else:
            reply = result.get('message') or ('本轮只检索原文，尚未生成讲解。' if result.get('status') == 'retrieval_only' else '本轮原文依据不足，暂未给出讲解。')
        history += [{'role':'user', 'content':turn['question']}, {'role':'assistant', 'content':reply}]
    return history


class Conversations:
    def __init__(self, workspace):
        self.workspace = workspace
        self.guard = threading.Lock()
        self.locks = {}
        with workspace.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY, book_id TEXT, chapter_id INTEGER, title TEXT,
                    draft TEXT, reference_chapter INTEGER, edit_revision INTEGER,
                    source_hash TEXT, created_at TEXT, updated_at TEXT, deleted_at TEXT);
                CREATE TABLE IF NOT EXISTS chat_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, request_id TEXT,
                    question TEXT, reference_chapter INTEGER, retrieval_mode TEXT,
                    status TEXT, result TEXT, created_at TEXT,
                    UNIQUE(session_id, request_id));
                CREATE INDEX IF NOT EXISTS chat_sessions_scope ON chat_sessions(book_id,chapter_id,updated_at);
                CREATE INDEX IF NOT EXISTS chat_turns_session ON chat_turns(session_id,id);
            ''')
            interrupted = json.dumps(self.failure('服务已重启，这轮未完成。可以重新发送；之前的对话已保留。'), ensure_ascii=False)
            db.execute("UPDATE chat_turns SET status='interrupted',result=? WHERE status='pending'", (interrupted,))

    @staticmethod
    def failure(message):
        return {'status':'model_error', 'message':message, 'claims':[], 'evidence':[], 'model_calls':0, 'elapsed_seconds':0}

    def _row(self, db, identity, include_deleted=False):
        row = db.execute('SELECT * FROM chat_sessions WHERE id=?', (identity,)).fetchone()
        if row is None or (row['deleted_at'] and not include_deleted):
            raise ConversationError('没有找到这条会话，可能已删除。', 404)
        return dict(row)

    def list(self, book_id='', chapter_id=None):
        clauses, values = ['s.deleted_at IS NULL'], []
        if book_id:
            clauses.append('s.book_id=?')
            values.append(book_id)
        if chapter_id is not None:
            clauses.append('s.chapter_id=?')
            values.append(chapter_id)
        with self.workspace.connect() as db:
            rows = db.execute('''SELECT s.id,s.book_id,s.chapter_id,s.title,s.updated_at,
                (SELECT COUNT(*) FROM chat_turns t WHERE t.session_id=s.id) AS turn_count
                FROM chat_sessions s WHERE '''+' AND '.join(clauses)+' ORDER BY s.updated_at DESC LIMIT 100', values)
            return [dict(row) for row in rows]

    def get(self, identity):
        with self.workspace.connect() as db:
            session = self._row(db, identity)
            turns = [dict(row) for row in db.execute('SELECT * FROM chat_turns WHERE session_id=? ORDER BY id', (identity,))]
        session['reference_chapter'] = bool(session['reference_chapter'])
        session['turns'] = [{**t, 'reference_chapter':bool(t['reference_chapter']), 'result':json.loads(t['result']) if t['result'] else None} for t in turns]
        try:
            book = self.workspace.book(session['book_id'])
            current = hashlib.sha256(Path(book['source']).read_bytes()).hexdigest()
            session['source_changed'] = current != session['source_hash']
        except (ValueError, OSError):
            session['source_changed'] = True
        return session

    def create(self, payload):
        book = self.workspace.book(payload.get('book_id', ''))
        chapter_id = payload.get('chapter_id')
        if type(chapter_id) is not int:
            raise ConversationError('请选择有效章节。', 400)
        self.workspace.chapter(book, chapter_id)
        identity = uuid.uuid4().hex
        created = now()
        fingerprint = hashlib.sha256(Path(book['source']).read_bytes()).hexdigest()
        with self.workspace.connect() as db:
            db.execute('INSERT INTO chat_sessions VALUES (?,?,?,?,?,?,?,?,?,?,NULL)',
                       (identity, book['id'], chapter_id, '新对话', '', 1, 0, fingerprint, created, created))
        return self.get(identity)

    def settings(self, identity, payload):
        changes = {}
        if 'title' in payload:
            title = payload['title']
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 80:
                raise ConversationError('会话名称需为1到80个字符。', 400)
            changes['title'] = title.strip()
        if 'draft' in payload:
            if not isinstance(payload['draft'], str) or len(payload['draft']) > 2000:
                raise ConversationError('草稿最多2000个字符。', 400)
            changes['draft'] = payload['draft']
        if 'reference_chapter' in payload:
            if type(payload['reference_chapter']) is not bool:
                raise ConversationError('原文开关无效。', 400)
            changes['reference_chapter'] = int(payload['reference_chapter'])
        if not changes or type(payload.get('edit_revision')) is not int:
            raise ConversationError('会话修改参数无效。', 400)
        with self.workspace.connect() as db:
            self._row(db, identity)
            assignments = ','.join(f'{key}=?' for key in changes)
            cursor = db.execute(f'UPDATE chat_sessions SET {assignments}, edit_revision=edit_revision+1,updated_at=? WHERE id=? AND edit_revision=? AND deleted_at IS NULL',
                                [*changes.values(), now(), identity, payload['edit_revision']])
            if cursor.rowcount != 1:
                raise ConversationError('会话已在另一页面修改，草稿仍保留在本页。请重新打开会话后再编辑。')
        return self.get(identity)

    def delete(self, identity, restore=False):
        with self.guard:
            lock = self.locks.setdefault(identity, threading.Lock())
        if not lock.acquire(blocking=False):
            raise ConversationError('这条会话还在生成回复，请完成后再删除。')
        try:
            with self.workspace.connect() as db:
                self._row(db, identity, include_deleted=restore)
                if db.execute("SELECT 1 FROM chat_turns WHERE session_id=? AND status='pending'", (identity,)).fetchone():
                    raise ConversationError('这条会话还在生成回复，请完成后再删除。')
                db.execute('UPDATE chat_sessions SET deleted_at=?,updated_at=? WHERE id=?', (None if restore else now(), now(), identity))
        finally:
            lock.release()
        return {'id':identity, 'deleted':not restore}

    def send(self, identity, payload, *, progress=None):
        question, request_id = payload.get('question'), payload.get('request_id')
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise ConversationError('问题需为1到2000字符。', 400)
        question = question.strip()
        if not isinstance(request_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}', request_id):
            raise ConversationError('发送标识无效。', 400)
        reference = payload.get('reference_chapter', True)
        if type(reference) is not bool or payload.get('retrieval_mode', 'bm25') not in {'bm25','hybrid','hybrid_rerank'}:
            raise ConversationError('问答设置无效。', 400)
        with self.guard:
            lock = self.locks.setdefault(identity, threading.Lock())
        if not lock.acquire(blocking=False):
            raise ConversationError('这条会话正在回复，稍后会自动恢复结果。')
        try:
            session = self.get(identity)
            previous = next((t for t in session['turns'] if t['request_id']==request_id), None)
            if previous:
                if previous['question'] != question or previous['reference_chapter'] != reference or previous['retrieval_mode'] != payload.get('retrieval_mode', 'bm25'):
                    raise ConversationError('发送标识已用于不同的问题。')
                return session
            if session['source_changed']:
                raise ConversationError('原书已变更。已保留历史回答与旧证据，请新建会话再提问。')
            if any(t['status']=='pending' for t in session['turns']):
                raise ConversationError('这条会话仍在回复，请稍候。')
            if type(payload.get('expected_turns')) is not int or payload['expected_turns'] != len(session['turns']):
                raise ConversationError('会话已有新回复，请重新打开会话再发送。')
            history = history_from_turns(session['turns'])
            validate_messages([*history, {'role':'user','content':question}])
            if len(session['turns']) >= 1000:
                raise ConversationError('本条会话已满1000轮，请新建会话。', 400)
            with self.workspace.connect() as db:
                self._row(db, identity)
                db.execute("INSERT INTO chat_turns(session_id,request_id,question,reference_chapter,retrieval_mode,status,result,created_at) VALUES (?,?,?,?,?,'pending',NULL,?)",
                           (identity, request_id, question, int(reference), payload.get('retrieval_mode','bm25'), now()))
                db.execute("UPDATE chat_sessions SET title=CASE WHEN title='新对话' THEN ? ELSE title END,updated_at=? WHERE id=?", (question[:30], now(), identity))
            steps = []

            def emit(kind, label):
                step = {"kind": kind, "label": label}
                steps.append(step)
                if progress:
                    progress(step)

            try:
                result = continuation_reply(question)
                if result is None and reference:
                    result = self.workspace.ask({'book_id':session['book_id'], 'chapter_id':session['chapter_id'],
                                                 'question':question, 'history':history, 'mode':'verified',
                                                 'retrieval_mode':payload.get('retrieval_mode','bm25')},
                                                interactive=True, emit=emit)
                elif result is None:
                    emit("assistant", "生成对话回复")
                    result = run_chat([*history, {'role':'user','content':question}],
                                      client=self.workspace.model_settings.client(), context_manager=self.workspace.context_manager)
            except Exception:
                # Do not leak provider exceptions, source paths or credentials.
                result = self.failure('这轮回复未完成，可以重新发送；已有对话已保留。')
            if steps:
                result["steps"] = steps
            with self.workspace.connect() as db:
                db.execute("UPDATE chat_turns SET status='complete',result=? WHERE session_id=? AND request_id=?",
                           (json.dumps(result, ensure_ascii=False), identity, request_id))
                db.execute('UPDATE chat_sessions SET updated_at=? WHERE id=?', (now(), identity))
            return self.get(identity)
        finally:
            lock.release()
