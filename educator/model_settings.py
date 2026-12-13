"""Local configuration for compatible chat model services."""

import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from educator.models import ModelAPIError, ModelClient, ModelOutputError
from pipeline_utils import atomic_text


TEST_PROMPT = (
    'A user will provide a word and its language. Return a JSON object containing '
    'its translation. Example input: {"word":"cat","target_language":"Chinese"}. '
    'Example JSON output: {"translation":"猫"}. Output only the JSON object.'
)
TEST_INPUT = {"word": "book", "target_language": "Chinese"}


PRESETS = {
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com",
                 "model": "deepseek-flash", "json_mode": True},
    "dashscope": {"label": "阿里云百炼 / 通义千问", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "model": "qwen-plus", "json_mode": True, "editable_url": True},
    "ollama": {"label": "本地 Ollama", "base_url": "http://127.0.0.1:11434/v1",
               "model": "", "json_mode": False, "key_optional": True},
    "custom": {"label": "自定义兼容接口", "base_url": "", "model": "", "json_mode": False,
               "editable_url": True},
}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def normalize_settings(payload):
    service = payload.get("service", "deepseek")
    if not isinstance(service, str) or service not in PRESETS:
        raise ValueError("请选择受支持的模型服务商。")
    preset = PRESETS[service]
    model = payload.get("model")
    if not isinstance(model, str) or not re.fullmatch(r"[!-~]{1,160}", model):
        raise ValueError("请输入服务商提供的模型名称或 ID。")
    base_url = payload.get("base_url", preset["base_url"]) if preset.get("editable_url") else preset["base_url"]
    if not isinstance(base_url, str) or not re.fullmatch(r"[!-~]{1,500}", base_url) or "\\" in base_url:
        raise ValueError("请输入有效的 API Base URL。")
    try:
        parsed = urlsplit(base_url)
        parsed.port  # Accessing the port validates its numeric range.
    except ValueError:
        raise ValueError("请输入有效的 API Base URL。") from None
    local = parsed.scheme == "http" and parsed.hostname in LOOPBACK
    if ((parsed.scheme != "https" and not (local and service != "dashscope"))
            or not parsed.hostname or parsed.username is not None or parsed.password is not None
            or "?" in base_url or "#" in base_url):
        raise ValueError("云端地址须使用 HTTPS，且不能包含账号、查询参数或片段。")
    base_url = base_url.rstrip("/")
    base_url = base_url.removesuffix("/chat/completions").rstrip("/")
    if base_url.endswith("/chat/completions"):
        raise ValueError("请填写模型服务的 API Base URL。")

    key = payload.get("api_key", "")
    if not isinstance(key, str) or (not key and not local) or (key and not re.fullmatch(r"[!-~]{1,256}", key)):
        raise ValueError("请输入有效的 API Key。本地 HTTP 服务可留空。")
    json_mode = payload.get("json_mode", preset["json_mode"])
    if type(json_mode) is not bool:
        raise ValueError("请选择有效的 JSON 输出设置。")
    return {"service": service, "model": model, "base_url": base_url, "api_key": key,
            "json_mode": json_mode, "thinking": "disabled" if service == "deepseek" else "auto",
            "local": local}


class ModelSettings:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.pending = None

    def client(self):
        try:
            settings = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        return self.build_client(normalize_settings(settings))

    @staticmethod
    def build_client(settings, timeout=None):
        return ModelClient(connection=settings, timeout=timeout)

    def test(self, payload):
        try:
            settings = normalize_settings(payload)
        except ValueError as exc:
            return {"error": str(exc)}, 400
        service = settings["service"]
        try:
            reply = self.build_client(settings, timeout=45 if settings["local"] else 25).complete(
                TEST_PROMPT, TEST_INPUT,
                max_tokens=128 if service == "deepseek" else None,
            )
            if not reply.data:
                return {"error": "模型返回的 JSON 对象没有内容，请重试。"}, 502
        except (ModelAPIError, ModelOutputError) as exc:
            message = str(exc)
            if settings["json_mode"] and exc.code in {"empty_response", "invalid_model_json"}:
                message += "如果再次出现，可在高级选项关闭 API 的 JSON 输出模式后再测试。"
            return {"error": message}, 502
        except (ValueError, RuntimeError, OSError, TypeError, AttributeError):
            return {"error": "模型连接测试未收到有效回复，请检查模型或稍后再试。"}, 502
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.pending = (token, time.monotonic() + 300, settings)
        return {"token": token}, 200

    def save(self, token):
        with self.lock:
            pending = self.pending
            if (not pending or pending[1] <= time.monotonic() or not isinstance(token, str)
                    or not token.isascii() or not secrets.compare_digest(pending[0], token)):
                return {"error": "请先完成连接测试。"}, 409
            atomic_text(self.path, json.dumps(pending[2]))
            self.pending = None
        return {"saved": True}, 200
