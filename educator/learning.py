"""Bounded learning conversations. Flow progress is not a mastery score."""
import hashlib
import time

from educator.models import ModelClient, ModelAPIError
from educator.pipeline import prompt

MODES = {
    "socratic": {"name": "引导思考", "steps": ["澄清概念", "寻找依据", "检验边界", "形成结论"]},
    "feynman": {"name": "我来讲", "steps": ["自己的解释", "补上缺口", "迁移应用", "重新讲述"]},
    "debate": {"name": "辩一辩", "steps": ["明确立场", "质疑与举证", "检验边界", "修订观点"]},
}
ACTIONS = {"respond", "hint", "explain", "finish"}


def progress(session):
    count = session["responses"]
    return {"mode": session["mode"], "revision": session["revision"],
            "steps": MODES[session["mode"]]["steps"], "step": min(max(0, count - 1), 3),
            "responses": count, "closed": session["closed"], "assistance": session["assistance"]}


def validate_turn(draft, evidence, user_texts, finishing):
    if type(draft.get("answerable")) is not bool:
        raise ValueError("缺少 answerable")
    if not draft["answerable"]:
        return {"answerable": False}
    claims, feedback = draft.get("claims"), draft.get("feedback")
    if not isinstance(claims, list) or len(claims) > 4 or not isinstance(feedback, list) or len(feedback) > 2:
        raise ValueError("学习回复结构无效")
    allowed = {item["id"] for item in evidence}
    for claim in claims:
        if not isinstance(claim, dict) or not isinstance(claim.get("text"), str) or not 0 < len(claim["text"].strip()) <= 600:
            raise ValueError("原文论断无效")
        ids = claim.get("evidence_ids")
        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids) or not set(ids) <= allowed:
            raise ValueError("引用不在本轮原文中")
    for item in feedback:
        if not isinstance(item, dict):
            raise ValueError("反馈结构无效")
        quote, note = item.get("quote"), item.get("note")
        if not isinstance(quote, str) or not 1 <= len(quote) <= 120 or not any(quote in text for text in user_texts):
            raise ValueError("反馈必须引用用户实际说过的话")
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 350:
            raise ValueError("反馈过长或缺失")
    for key, limit in [("question", 240), ("scenario", 350)]:
        if not isinstance(draft.get(key), str) or len(draft[key]) > limit:
            raise ValueError("问题或假设情境无效")
    if finishing:
        if draft["question"] or draft["scenario"]:
            raise ValueError("复盘时不再追加问题")
    elif not draft["question"].strip() or sum(draft["question"].count(c) for c in "?？") > 1:
        raise ValueError("每轮只提出一个聚焦问题")
    if not claims and not feedback and finishing:
        raise ValueError("复盘不能为空")
    return draft


def run_learning(session, action, text, evidence, client=None):
    started = time.perf_counter()
    finishing = action == "finish" or (action == "respond" and session["responses"] >= 4)
    target_step = min(session["responses"] if action == "respond" else max(0, session["responses"] - 1), 3)
    result = {"status": "pending", "claims": [], "feedback": [], "question": "", "scenario": "",
              "evidence": evidence, "model_calls": 0, "trace": [], "follow_up": "",
              "retrieval_scope": "selected_chapter", "finishing": finishing}

    def finish(status, message=""):
        result.update(status=status, message=message, elapsed_seconds=round(time.perf_counter() - started, 4))
        return result

    if not evidence:
        return finish("insufficient_evidence", "本章缺少可用原文，练习尚未推进。")
    history = session["turns"]
    user_texts = [turn["text"] for turn in history if turn["action"] == "respond"]
    if action == "respond":
        user_texts.append(text)
    payload = {"mode": session["mode"], "mode_name": MODES[session["mode"]]["name"],
               "step": MODES[session["mode"]]["steps"][target_step], "action": action,
               "finishing": finishing, "early_finish": action == "finish" and session["responses"] < 4,
               "history": history, "user_text": text, "evidence": evidence}

    def call(role, filename, value):
        instruction = prompt(filename)
        result["model_calls"] += 1
        reply = client.complete(instruction, value)
        result["trace"].append({"role": role, "model": reply.model, "usage": reply.usage,
                                "transport_attempts": reply.transport_attempts,
                                "elapsed_seconds": reply.elapsed_seconds,
                                "prompt_sha256": hashlib.sha256(instruction.encode()).hexdigest()})
        return reply.data

    try:
        client = client or ModelClient()
        draft = validate_turn(call("learning_teacher", "learning_teacher.md", payload), evidence, user_texts, finishing)
        for attempt in range(2):
            if not draft["answerable"]:
                return finish("insufficient_evidence", "现有原文不足以支持这一步，请换一个本章中的概念或观点。练习尚未推进。")
            review = call("learning_verifier", "learning_verifier.md", {**payload, "draft": draft})
            keys = ["safe", "claims_supported", "feedback_grounded", "question_sound"]
            if any(type(review.get(key)) is not bool for key in keys) or not isinstance(review.get("reason"), str):
                raise ValueError("核验结果格式无效")
            result["trace"][-1]["review"] = review
            if all(review[key] for key in keys):
                result.update({key: draft[key] for key in ["claims", "feedback", "question", "scenario"]})
                return finish("verified")
            if attempt == 0:
                draft = validate_turn(call("learning_repair", "learning_teacher.md", {**payload, "previous_draft": draft, "review": review}), evidence, user_texts, finishing)
        return finish("verification_failed", "这轮内容未通过依据检查，已隐藏回复。练习进度保留，可重试。")
    except ModelAPIError as exc:
        result["error_code"] = exc.code
        return finish("model_error", str(exc) + "这轮没有推进，已有进度保留。")
    except (ValueError, RuntimeError, TimeoutError, KeyError, TypeError):
        return finish("model_error", "模型连接或回复异常，这轮没有推进。请稍后重试，或检查本地模型配置。")
