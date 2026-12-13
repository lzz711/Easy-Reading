"""Real model adapters; configuration failures never yield simulated answers."""
import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request


@dataclass(frozen=True)
class ModelReply:
    data: dict
    usage: dict
    elapsed_seconds: float
    model: str
    transport_attempts: int = 1


class ModelAPIError(RuntimeError):
    """Safe provider diagnostics, without response bodies or credentials."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ModelOutputError(RuntimeError):
    """An unusable response that callers may repair through another prompt."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def parse_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("模型必须返回 JSON object")
    return data


class ModelClient:
    def __init__(self, *, connection=None, timeout=None):
        # Only load the project .env; unrelated directory secrets are not searched.
        try:
            from dotenv import load_dotenv
            load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
        except ImportError:
            pass
        self.provider = os.environ.get("EDUCATOR_PROVIDER", "openai-compatible")
        self.model = os.environ.get("EDUCATOR_MODEL", "").strip()
        self.base_url = os.environ.get("EDUCATOR_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.api_key = os.environ.get("EDUCATOR_API_KEY", "")
        self.timeout = float(os.environ.get("EDUCATOR_TIMEOUT", "90"))
        self.json_mode = os.environ.get("EDUCATOR_JSON_MODE", "true").lower() == "true"
        self.thinking = os.environ.get("EDUCATOR_THINKING", "auto").lower()
        self.service = None
        self.local = False
        if connection is not None:
            self.provider = "openai-compatible"
            self.service = connection["service"]
            self.base_url = connection["base_url"]
            self.model = connection["model"]
            self.api_key = connection["api_key"]
            self.json_mode = connection["json_mode"]
            self.thinking = connection["thinking"]
            self.local = connection["local"]
        if timeout is not None:
            self.timeout = timeout
        if self.thinking not in {"auto", "enabled", "disabled"}:
            raise ValueError("EDUCATOR_THINKING 应为 auto、enabled 或 disabled")
        if self.provider not in {"openai-compatible", "agent-sdk"}:
            raise ValueError("EDUCATOR_PROVIDER 仅支持 openai-compatible 或 agent-sdk")
        if self.provider == "openai-compatible" and (not self.model or (not self.api_key and not self.local)):
            raise ValueError("请在本地 .env 配置 EDUCATOR_MODEL 和 EDUCATOR_API_KEY；检索可使用 --dry-run")
        parsed = urllib.parse.urlparse(self.base_url)
        if self.provider == "openai-compatible" and (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("EDUCATOR_BASE_URL 必须是无凭据和查询参数的 HTTP(S) API 地址")
        if not 0 < self.timeout <= 600:
            raise ValueError("模型超时应在 0 到 600 秒之间")

    def complete(self, system: str, payload: dict, *, max_tokens=None) -> ModelReply:
        started = time.perf_counter()
        if self.provider == "agent-sdk":
            from agent_sdk import AGENT_PROVIDER, AgentOptions, default_model, run_agent_text
            if AGENT_PROVIDER != "claude":
                raise ValueError("新增问答的 agent-sdk 后端目前仅验证了 Claude 适配；Codex 原流程仍保留")
            prompt = system + "\n\nINPUT JSON:\n" + json.dumps(payload, ensure_ascii=False)
            # The new pipeline passes evidence directly and needs no file tools.
            text = asyncio.run(asyncio.wait_for(run_agent_text(prompt, AgentOptions(
                allowed_tools=[], tools=[], model=self.model or default_model(), max_turns=2,
                cwd=str(Path(__file__).resolve().parents[1]),
            )), timeout=self.timeout))
            return ModelReply(parse_json_object(text), {}, time.perf_counter() - started, self.model or default_model())
        body = {"model": self.model, "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]}
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.thinking != "auto":
            body["thinking"] = {"type": self.thinking}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(self.base_url + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                         headers=headers, method="POST")
        # Avoid redirecting Authorization to a different endpoint.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        handlers = [NoRedirect()]
        if self.local:
            handlers.append(urllib.request.ProxyHandler({}))
        opener = urllib.request.build_opener(*handlers)
        attempts = 0
        for attempt in range(2):
            attempts += 1
            try:
                remaining = self.timeout - (time.perf_counter() - started)
                if remaining <= 0:
                    raise TimeoutError()
                with opener.open(request, timeout=remaining) as response:
                    chunks, size = [], 0
                    while True:
                        remaining = self.timeout - (time.perf_counter() - started)
                        if remaining <= 0:
                            raise TimeoutError()
                        # read() waits for EOF and heartbeat whitespace can reset
                        # its socket timeout indefinitely. read1() yields available
                        # data so the total deadline can be checked on every chunk.
                        connection = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                        if connection is not None:
                            connection.settimeout(remaining)
                        chunk = response.read1(65536)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > 8 * 1024 * 1024:
                            raise ModelAPIError("response_too_large", "模型返回内容过长，请缩小问题范围后重试。")
                        chunks.append(chunk)
                    try:
                        data = json.loads(b"".join(chunks))
                    except ValueError:
                        raise ModelOutputError("invalid_api_response", "模型接口没有返回有效的 API 响应，请检查接口地址。") from None
                break
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()
                errors = {401: ("authentication_error", "模型服务拒绝了密钥（HTTP 401），请检查本地 API key。"),
                          402: ("balance_error", "模型账户余额不足，请检查服务商账户。"),
                          429: ("rate_limit", "模型服务请求过于频繁，请稍后重试。")}
                code, message = errors.get(status, ("provider_error", f"模型 API 返回 HTTP {status}；请检查本地配置或稍后重试。"))
                raise ModelAPIError(code, message) from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, ssl.SSLCertVerificationError):
                    raise ModelAPIError("certificate_error", "模型服务证书验证失败，请检查系统时间、证书与代理设置。") from None
                if isinstance(exc.reason, TimeoutError):
                    raise ModelAPIError("timeout", "模型服务连接或响应超时，请稍后重试。") from None
                # Only retry connection setup. Once a response is received, do
                # not repeat a potentially billed generation after a read error.
                if attempt == 0:
                    time.sleep(.4)
                    continue
                code = "tls_error" if isinstance(exc.reason, ssl.SSLError) else "connection_error"
                raise ModelAPIError(code, "无法连接模型服务，短暂重试后仍未成功；请稍后重试或检查网络与代理。") from None
            except TimeoutError:
                raise ModelAPIError("timeout", "模型服务响应超时，请稍后重试。") from None
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ModelOutputError("invalid_api_response", "模型接口没有返回可用的回答，请检查接口地址或模型 ID。")
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise ModelOutputError("truncated_response", "模型回复达到输出上限，请重试。")
        message = choice.get("message")
        if finish_reason == "content_filter" or (isinstance(message, dict) and message.get("refusal")):
            raise ModelOutputError("refused_response", "模型服务拒绝了本次回复。")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ModelOutputError("empty_response", "模型服务返回了空白回复，请重试。")
        try:
            result = parse_json_object(content)
        except ValueError:
            raise ModelOutputError("invalid_model_json", "模型已回复，但回复无法解析为 JSON 对象。") from None
        return ModelReply(result, data.get("usage", {}), time.perf_counter() - started, self.model, attempts)
