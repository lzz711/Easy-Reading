"""Manual UI control-flow fixture. No real AI calls or learning-quality claims.

Run: python -m tests.serve_learning_fixture --port 8766
Uses a temporary database; NEVER point this fixture at the personal workspace.
"""
import argparse
import uvicorn
import tempfile
from unittest.mock import patch

from educator.models import ModelReply
from educator.web import Workspace
from educator.api import create_app


class FixtureClient:
    def complete(self, system, payload):
        if "draft" in payload:
            data = {"safe": True, "claims_supported": True, "feedback_grounded": True,
                    "question_sound": True, "reason": "脚本响应，仅检查界面控制流"}
        else:
            users = [t["text"] for t in payload["history"] if t["action"] == "respond"]
            if payload["action"] == "respond":
                users.append(payload["user_text"])
            source = payload["evidence"][0]
            data = {"answerable": True, "claims": [{"text": source["text"][:240], "evidence_ids": [source["id"]]}],
                    "feedback": [{"quote": users[-1][:100], "note": "脚本响应：此处展示针对用户原句的反馈样式，不评估学习内容。"}],
                    "question": "", "scenario": ""}
            if not payload["finishing"]:
                data["question"] = f'脚本响应：在“{payload["step"]}”这一步，你会怎样解释？'
                if payload["mode"] == "feynman" and payload["step"] == "迁移应用":
                    data["scenario"] = "纯虚构测试情境：假设你要给同学讲解这个概念，请尝试换一个例子。"
        return ModelReply(data, {"total_tokens": 0}, 0.01, "UI-SCRIPT-FIXTURE-NOT-AI")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="educator-ui-fixture-") as directory:
        workspace = Workspace(directory)
        workspace.status = lambda: {"model_configured": True, "model": "UI-SCRIPT-FIXTURE-NOT-AI", "test_fixture": True}
        with patch("educator.learning.ModelClient", return_value=FixtureClient()), patch("educator.pipeline.ModelClient", side_effect=ValueError("此夹具仅测试交互学习")):
            uvicorn.run(create_app(workspace, serve_static=True), host="127.0.0.1", port=args.port,
                        access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
