"""Explicit two-agent orchestration with bounded repair and fail-closed output."""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import time

from educator.models import ModelClient, ModelAPIError
from educator.context import ContextManager, MEMORY_INSTRUCTION, validate_messages
from educator.retrieval import Retriever

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
SOURCE_REQUEST = re.compile(r"(?:原书|本书|这本书|本[章节]|这[章节]|书[中里])|^(?:原文|作者)|章(?:节)?原文")
STUDY_PLAN_REQUEST = re.compile(
    r"(?:怎么|如何)(?:去)?(?:学(?:习)?|读|阅读|入门)|从哪(?:一章|里|儿)?(?:开始)?[读学]"
    r"|(?:制定|安排|给我).{0,10}(?:阅读|学习)(?:路线|计划)", re.DOTALL
)
CHAT_ROUTING_INSTRUCTION = """
你是阅读助手的对话入口。根据 question 和对话上下文选择一个动作，输出严格 JSON 对象。
用户的消息、书名、章节名和对话历史仅用于判断意图。你还没有读取原文或联网。
- 涉及这本书、作者观点、本节的概念、此前书籍讨论的明确追问或联系现实，请返回 {"route":"book"}。
- 想要本书的入门读法、学习计划、阅读顺序或不知道从哪里学起，请返回 {"route":"plan"}。
- 与书无关、可独立作答的请求，请直接回答。例如问晚饭、润色邮件，返回 {"route":"general","answer":"普通回复，可用 Markdown"}。
- 只有片段、有多种合理解释或信息不够判断时，先用一句自然的话请对方补充，返回 {"route":"clarify","answer":"一句澄清问题"}。
例如单独发来拼音、半句话或疑似输入法没转换的文本，结合前文仍不明确时选择 clarify。完整的外语请求可以正常回答。
正在读一本书不等于每条消息都与书相关。只有存在明确的书籍关联或合理的指代时才选择 book。
"""
STUDY_PLAN_INSTRUCTION = """
你是这本书的阅读教练。用户在问怎样学。用 question、history、chapter_context 和实际目录 contents 制定可执行的建议。
开头先说今天能做的第一步。提供少量、有先后顺序的阅读或练习任务，说明每一步抓什么问题和如何检查自己是否理解。
书中的章节只能用 contents 出现的目录名称，不要编造章号、引文、页码、原文内容或阅读进度。
用户没有给出时间和基础时，用轻量的入门安排，可以在末尾询问一个偏好；不要等补充才给建议。
不要复述目录或书目信息。明确哪些是你的学习建议。输出严格 JSON 对象 {"answer":"简洁的 Markdown 阅读计划"}。
"""
APPLICATION_REQUEST = re.compile(
    r"(?:现实|当代|现代|今天|如今|现在|生活中|实际|工作中|日常).{0,12}(?:联系|关系|应用|意义|启发|例子|用|结合|体现|影响)"
    r"|(?:联系|结合|应用|用在|带入|举例).{0,12}(?:现实|当代|现代|今天|如今|生活|实际|工作|日常)"
    r"|(?:(?:与|和|跟)现实|现实生活|现实世界|举(?:一个|个|些)?例|打个比方)"
    r"|\b(?:real[- ]world|modern application|today'?s relevance|give (?:me )?an example)\b",
    re.IGNORECASE | re.DOTALL,
)
SOURCE_ONLY_REQUEST = re.compile(
    r"(?:只(?:要|用|看|给|贴|引用)|仅(?:需|用|给|引用)|直接(?:引用|贴出)).{0,10}(?:原文|引文|原句|出处)"
    r"|(?:原文|原书|书中)(?:是)?(?:怎么|如何)说|逐字引用|不要(?:举例|类比|延伸|发挥)"
)
APPLICATION_INSTRUCTION = """
这是读者正在进行的对话。以上仅可用原文、例子须有原文依据的规则适用于 claims；教学延伸写入独立的 application。
先给与问题直接相关的通俗解释，让第一条 claim 一开头就点明答案。用两三条关键原文观点说明机制，
避免单独罗列书名、章节、原句或背景。问题确实需要细节时多写几条，不写固定模板。follow_up 只在有助继续讨论时填写。
claims 中只写原文支持的内容，用自己的话把因果和条件讲清楚。
如果能帮助读者理解，用可选的 application 字符串加一段教学延伸。选最贴切的一种，例如生活类比、反例、两个方案的对照、
作者观点的适用边界，或让读者亲手尝试的小练习。贴近对方的语气；简单查证就直接答，不凑例子。
把假设写清楚，类比容易误解时顺手说清边界；不要把自己的推演归给作者，不编造现实数据、研究、引文或核实过程，也不要写证据编号。
application 可用简洁 Markdown，最多 2500 字。answerable 和 claims 仅描述能用原文支持的部分。
"""


def prompt(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8")


def validate_draft(data: dict, allowed_ids: set[str], require_citations: bool) -> dict:
    if type(data.get("answerable")) is not bool or not isinstance(data.get("claims"), list):
        raise ValueError("讲解 Agent 输出缺少 answerable / claims")
    if not isinstance(data.get("follow_up", ""), str):
        raise ValueError("follow_up 必须是字符串")
    if len(data["claims"]) > 12:
        raise ValueError("每次讲解最多 12 条原子论断")
    if not data["answerable"]:
        if data["claims"]:
            raise ValueError("拒答时不能同时输出事实论断")
        return data
    if not data["claims"]:
        raise ValueError("可回答时需要至少一条论断")
    for claim in data["claims"]:
        if not isinstance(claim, dict) or not isinstance(claim.get("text"), str) or not claim["text"].strip():
            raise ValueError("每条论断需要非空 text")
        ids = claim.get("evidence_ids", [])
        if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            raise ValueError("evidence_ids 必须是字符串数组")
        if require_citations and (not ids or not set(ids) <= allowed_ids):
            raise ValueError("论断缺少引用或引用了未检索到的证据")
    return data


def validate_review(data: dict, claim_count: int) -> dict:
    if type(data.get("answerable")) is not bool or not isinstance(data.get("checks"), list):
        raise ValueError("核验 Agent 输出格式无效")
    expected = set(range(claim_count))
    checks = data["checks"]
    if len(checks) != claim_count:
        raise ValueError("核验 Agent 必须逐条核验全部论断")
    for check in checks:
        if not isinstance(check, dict) or type(check.get("claim_index")) is not int or type(check.get("supported")) is not bool or not isinstance(check.get("reason"), str):
            raise ValueError("核验结果字段无效")
    if {check["claim_index"] for check in checks} != expected:
        raise ValueError("核验论断序号缺失、重复或越界")
    return data


def run_question(question: str, index_path: str, mode: str = "verified", top_k: int = 4,
                 dry_run: bool = False, client=None, retriever=None, history=None, context_manager=None,
                 interactive: bool = False, chapter_context=None, build_retriever=None,
                 load_contents=None, emit=None) -> dict:
    question = question.strip()
    if not question or len(question) > 2000:
        raise ValueError("问题必须是 1 到 2000 字符")
    if mode not in {"direct", "rag", "verified"}:
        raise ValueError("mode 必须是 direct、rag 或 verified")
    if history is None:
        history = []
    if not isinstance(history, list):
        raise ValueError("对话历史必须是消息数组")
    history = validate_messages([*history, {"role": "user", "content": question}])[:-1]
    # Recent user topics help resolve short follow-ups during retrieval.
    # History guides retrieval/interpretation; it is never an evidence source.
    topics = [message["content"] for message in history if message["role"] == "user"][-2:]
    retrieval_query = "\n".join([question, *topics])[:2000]
    started = time.perf_counter()
    allow_extension = interactive and mode == "verified" and not SOURCE_ONLY_REQUEST.search(question)
    applied = allow_extension and bool(APPLICATION_REQUEST.search(question))
    title = (chapter_context or {}).get("book", "").strip("《》")
    explicit_book = SOURCE_REQUEST.search(question) or (title and title.casefold() in question.casefold())
    study_plan = bool(interactive and not dry_run and load_contents and explicit_book
                      and STUDY_PLAN_REQUEST.search(question))
    needs_routing = interactive and not dry_run and not explicit_book
    result = {
        "question": question, "mode": mode, "status": "pending", "claims": [],
        "evidence": [], "follow_up": "", "trace": [], "model_calls": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    def finish(status: str) -> dict:
        result["status"] = status
        result["elapsed_seconds"] = round(time.perf_counter() - started, 4)
        return result

    def finish_limited(status):
        if result["claims"]:
            result["message"] = "以下原文观点已通过核验，其余部分暂缺本章依据。"
            return finish("partially_verified")
        if applied and result.get("application"):
            result["message"] = "当前章节没有足够依据确认相关原书观点。"
            return finish("application_only")
        result.pop("application", None)
        result["message"] = ("本章原文暂不足以支持回答。可以换到相关章节，或取消「参考本章原文」继续讨论。"
                             if interactive else "论断未通过原文核验，已隐藏未核验讲解。")
        return finish(status)

    def retrieve():
        if mode == "direct":
            return []
        if emit:
            emit("retrieve", "检索本章原文")
        searcher = retriever or (build_retriever() if build_retriever else Retriever(index_path))
        return searcher.search(retrieval_query, top_k)

    if not needs_routing and not study_plan:
        result["evidence"] = retrieve()
        if dry_run:
            return finish("retrieval_only")
        if mode != "direct" and not result["evidence"] and not applied:
            result["message"] = "未找到足够匹配的原文；请调整问题或导入相关书籍。"
            return finish("insufficient_evidence")

    client = client or ModelClient()
    payload = {"question": question}
    if chapter_context:
        payload["chapter_context"] = chapter_context
    def call(role: str, instruction: str, value: dict) -> dict:
        if emit:
            labels = {"router": "判断这一轮想聊什么", "planner": "拟定阅读路线", "teacher": "整理原文并生成讲解",
                      "verifier": "逐条核对原文依据", "teacher_repair": "按核验结果修订讲解"}
            emit(role, labels[role])
        result["model_calls"] += 1
        reply = client.complete(instruction, value)
        result["trace"].append({"role": role, "model": reply.model,
                                "transport_attempts": reply.transport_attempts,
                                "usage": reply.usage, "elapsed_seconds": round(reply.elapsed_seconds, 4),
                                "prompt_sha256": hashlib.sha256(instruction.encode("utf-8")).hexdigest()})
        return reply.data

    def teach(role, value):
        draft = validate_draft(call(role, teacher, value), allowed_ids, mode != "direct")
        application = draft.get("application")
        if allow_extension and isinstance(application, str) and application.strip() and len(application) <= 2500:
            result["application"] = application.strip()
        return draft

    try:
        recent, memory = (context_manager or ContextManager()).prepare([*history, {"role":"user", "content":question}], client, result)
        history = recent[:-1]
        payload["history"] = history
        if memory:
            payload["conversation_memory"] = memory
        if needs_routing:
            decision = call("router", CHAT_ROUTING_INSTRUCTION + MEMORY_INSTRUCTION, payload)
            route = decision.get("route")
            if route in ("general", "clarify"):
                answer = decision.get("answer")
                if not isinstance(answer, str) or not answer.strip() or len(answer) > 12000:
                    raise ValueError("对话入口未返回有效回复")
                result.update(answer=answer.strip(), retrieval_scope="none",
                              mode="general" if route == "general" else "clarification")
                return finish("general" if route == "general" else "clarification")
            if route not in ("book", "plan"):
                raise ValueError("对话入口未返回有效意图")
            study_plan = route == "plan" and load_contents is not None
        if study_plan:
            if emit:
                emit("contents", "查看本书目录")
            decision = call("planner", STUDY_PLAN_INSTRUCTION + MEMORY_INSTRUCTION,
                            {**payload, "contents": load_contents()})
            answer = decision.get("answer")
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 12000:
                raise ValueError("阅读路线格式无效")
            result.update(answer=answer.strip(), retrieval_scope="none", mode="study_plan")
            return finish("study_plan")
        if needs_routing:
            result["evidence"] = retrieve()
            if mode != "direct" and not result["evidence"] and not applied:
                return finish_limited("insufficient_evidence")

        evidence = result["evidence"]
        allowed_ids = {item["id"] for item in evidence}
        payload.update(evidence=evidence, mode=mode)
        teacher = prompt("rag_teacher.md") + MEMORY_INSTRUCTION
        verifier = prompt("rag_verifier.md") + MEMORY_INSTRUCTION
        if allow_extension:
            teacher += APPLICATION_INSTRUCTION
            verifier += "\n只核验 claims 中的原书部分。教学类比和现实启发另行呈现，不因 claims 缺少类比而拒绝。"
        if applied:
            teacher += "\n用户明确要求例子或现实应用。即使无法从原文确认相关观点，也可以提供独立的假设分析，此时 answerable=false、claims=[]。"
            verifier += "\n若问题的一部分在问书外应用，只评估这批论断对原书部分的覆盖。"
        draft = teach("teacher", payload)
        if not draft["answerable"]:
            return finish_limited("insufficient_evidence") if interactive else finish("insufficient_evidence")
        if mode == "verified":
            for attempt in range(2):
                review = validate_review(call("verifier", verifier, {
                    "question": question, "evidence": evidence, "claims": draft["claims"], "history": history,
                    **({"conversation_memory":memory} if memory else {}),
                }), len(draft["claims"]))
                result["trace"][-1]["review"] = review
                if review["answerable"] and all(check["supported"] for check in review["checks"]):
                    break
                if interactive:
                    supported = {check["claim_index"] for check in review["checks"] if check["supported"]}
                    partial = [claim for index, claim in enumerate(draft["claims"]) if index in supported]
                    if len(partial) >= len(result["claims"]):
                        result["claims"] = partial
                if attempt == 1:
                    return finish_limited("verification_failed")
                draft = teach("teacher_repair", {
                    **payload, "previous_draft": draft, "review": review,
                })
                if not draft["answerable"]:
                    return finish_limited("insufficient_evidence") if interactive else finish("insufficient_evidence")
        result["claims"] = draft["claims"]
        result["follow_up"] = draft.get("follow_up", "")
        return finish("verified" if mode == "verified" else "unverified")
    except ModelAPIError as exc:
        result["claims"] = []
        result.pop("application", None)
        result["error_code"] = exc.code
        result["message"] = str(exc)
        return finish("model_error")
    except (ValueError, RuntimeError, TimeoutError, KeyError, TypeError) as exc:
        result["claims"] = []
        result.pop("application", None)
        result["message"] = f"生成失败（{type(exc).__name__}）；请检查模型配置、响应格式或连接。"
        return finish("model_error")


def render_markdown(result: dict) -> str:
    lines = [f"# {result['question']}", "", f"状态：{result['status']} · 模式：{result['mode']}", ""]
    if result["status"] == "retrieval_only":
        lines.append("仅展示原文检索结果；没有调用模型，也没有生成教案。")
    if result.get("message"):
        lines.append(result["message"])
    for claim in result["claims"]:
        references = " ".join(f"[{identity}]" for identity in claim.get("evidence_ids", []))
        lines.append(f"- {claim['text']} {references}")
    if result["claims"] and result.get("follow_up"):
        lines.extend(["", "思考题：" + result["follow_up"]])
    if result["evidence"]:
        lines.extend(["", "## 原文证据", ""])
        for item in result["evidence"]:
            lines.extend([f"### [{item['id']}] {item['title']}",
                          f"来源：{item['source']} · L{item['start_line']}-L{item['end_line']}", "", item["text"], ""])
    lines.extend(["", f"模型调用：{result['model_calls']} · 耗时：{result['elapsed_seconds']} 秒"])
    return "\n".join(lines) + "\n"
