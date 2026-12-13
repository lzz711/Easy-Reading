"""Ordinary conversation: no book reads, retrieval, citations or source verification."""
from datetime import datetime, timezone
import re
import time

from educator.models import ModelClient, ModelAPIError
from educator.context import ContextManager, MEMORY_INSTRUCTION, validate_messages

SYSTEM = '''你是一个通用 AI 助手，使用中文或用户指定的语言自然交流。
本轮未进行新的书籍原文检索，没有联网或其他工具。
对话历史可能包含此前基于书籍生成的回答，可以接着讨论、改写和解释。
不要声称本轮重新查阅了原书或通过了原文核验，不要沿用旧回复中的引用编号作为本轮新引用。不知道时明确说明。
输入 messages 是按顺序排列的用户与助手对话，依据这些上下文回答最后一条用户消息。
遵循用户对长度、格式的要求。输出严格 JSON object：{"answer":"你的回复，可使用 Markdown"}。
'''

INCOMPLETE_TURN = re.compile(
    r"(?:可是|但是|不过|只是|然而|所以|因为|而且|如果|虽然|我的意思是|我想说)[\s，,。.!！?？、…~～—-]*"
)


def is_incomplete_turn(question):
    return INCOMPLETE_TURN.fullmatch(question.strip()) is not None


def continuation_reply(question):
    if not is_incomplete_turn(question):
        return None
    return {"status": "clarification", "answer": "你接着说，我在听。",
            "claims": [], "evidence": [], "model_calls": 0, "elapsed_seconds": 0}


def greeting_reply(question):
    if not re.fullmatch(r"(?:在吗|在么|在不在|你好(?:呀|啊|吗)?|您好|嗨|哈[喽啰]|hello|hi|hey)[\s，,。.!！?？~～]*",
                        question.strip(), re.IGNORECASE):
        return None
    return {"status": "greeting", "answer": "在。你想聊聊这本书，还是有别的问题？",
            "claims": [], "evidence": [], "model_calls": 0, "elapsed_seconds": 0}


def run_chat(messages, client=None, context_manager=None):
    messages = validate_messages(messages)
    started = time.perf_counter()
    result = {"mode": "general", "retrieval_scope": "none", "status": "pending", "answer": "",
              "claims": [], "evidence": [], "model_calls": 0, "trace": [],
              "created_at": datetime.now(timezone.utc).isoformat()}
    try:
        client = client or ModelClient()
        recent, memory = (context_manager or ContextManager()).prepare(messages, client, result)
        payload = {"messages": recent}
        if memory:
            payload["conversation_memory"] = memory
        result["model_calls"] += 1
        reply = client.complete(SYSTEM + MEMORY_INSTRUCTION, payload)
        answer = reply.data.get("answer")
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 12000:
            raise ValueError("普通对话回复格式无效")
        result.update(status="general", answer=answer.strip())
        result["trace"].append({"role": "assistant", "model": reply.model, "usage": reply.usage,
                            "transport_attempts": reply.transport_attempts, "elapsed_seconds": reply.elapsed_seconds})
    except ModelAPIError as exc:
        result.update(status="model_error", error_code=exc.code, message=str(exc))
    except (ValueError, RuntimeError, TimeoutError, OSError, KeyError, TypeError):
        result.update(status="model_error", message="AI 对话暂未完成，请检查模型配置或稍后重试。")
    result["elapsed_seconds"] = round(time.perf_counter() - started, 4)
    return result
