import os
import requests
import re
import json

from app.common import get_logger, ChatRequestLlama, ChatResponse
logger = get_logger()

LLAMA_TIMEOUT = 240     # seconds, when a streamed request has no timeout (chat). jobs send a longer one
LLAMA_NON_STREAM_TIMEOUT = 600  # seconds, when a non-streamed request has no timeout: a long reply (tool setup) takes minutes on a slow node
READY_TIMEOUT = 2       # seconds for llama-server's /health in ready()

class LLamaCppInterface:
    def __init__(self, host: str, port: int, api_key: str | None = None):
        self.url = f"http://{host}:{port}/v1/chat/completions"
        self.health_url = f"http://{host}:{port}/health"     # 200 once the model is loaded, 503 while it loads
        self._api_key = (api_key if api_key is not None else os.environ.get("LLAMA_API_KEY", "")).strip()
        self._cancelled = set()  # stream ids the hub cancelled, checked per streamed line

        logger.info(f"startup llama interface")
        logger.info(f"llama.cpp url: {self.url}")

    def ready(self) -> bool:
        """llama-server is up and its model loaded (Modules, the node's /capabilities)"""
        try:
            return requests.get(self.health_url, timeout=READY_TIMEOUT).status_code == 200
        except requests.exceptions.RequestException:
            return False

    def extract_think_and_response(self, content):
        match = re.search(r'<think>(.*?)</think>', content, re.DOTALL)
        think = match.group(1).strip() if match else ''
        response = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()
        return think, response

    def _split(self, content: str, reasoning: str):
        # reasoning_content (native reasoning) plus inline <think> tags as fallback
        think, resp = self.extract_think_and_response(content or "")
        think = "\n".join(x for x in ((reasoning or "").strip(), think) if x)
        return think, resp

    def _normalize_messages(self, messages: list) -> list:
        system, rest = [], []
        for m in messages:
            if m.get("role") in ("system", "developer"):
                system.append(m["content"])
            else:
                rest.append(m)
        return ([{"role": "system", "content": "\n\n".join(system)}] if system else []) + rest

    def _build_payload(self, request: ChatRequestLlama) -> dict:
        # sampling settings (top_k, top_p, min_p, repeat_penalty, ...) come from the
        # server's extra_args so they can be configured per model in registry.json
        payload = {
            "messages": self._normalize_messages(request.messages),
            "temperature": request.temperature,
            "seed": request.seed,
            "max_tokens": request.max_new_tokens,
            "stream": request.stream,
            **({"stream_options": {"include_usage": True}} if request.stream else {}),   # token counts on the last chunk
            # thinking off on every call (Qwen's template reads this, other templates ignore it)
            "chat_template_kwargs": {"enable_thinking": False}
        }
        if request.json_schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {"schema": request.json_schema}}
        return payload

    def _check_finish_reason(self, finish_reason):
        if finish_reason == "length":
            logger.warning("llama.cpp stopped because max_tokens was reached; response may be truncated")

    def cancel(self, stream_id: str):
        """the running stream stops at its next line, leaving the with block closes the http response,
        so llama-server stops generating"""
        self._cancelled.add(stream_id)

    def _request_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def chat(self, request: ChatRequestLlama, callback=None) -> ChatResponse:
        payload = self._build_payload(request)
        headers = self._request_headers()
        try:
            if request.stream:
                logger.info("using stream")
                if not callback:
                    logger.error("need callback to run as stream")
                    return ChatResponse(role="error", content="No callback")

                full_content = ""
                full_reasoning = ""
                usage = {}
                model = ""
                with requests.post(self.url, json=payload, headers=headers, stream=True, timeout=request.timeout or LLAMA_TIMEOUT) as http_response:
                    http_response.raise_for_status()
                    for line in http_response.iter_lines():
                        if request.stream_id in self._cancelled:
                            logger.info(f"stream {request.stream_id} cancelled")
                            self._cancelled.discard(request.stream_id)
                            return ChatResponse(role="assistant", content="")
                        if not line:
                            continue
                        line = line.decode('utf-8')
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        data = json.loads(data_str)
                        if isinstance(data.get("usage"), dict):
                            usage = data["usage"]
                        model = data.get("model") or model
                        choices = data.get("choices")
                        if not choices:
                            continue
                        delta = choices[0].get("delta", {})

                        reasoning = delta.get("reasoning_content")
                        if reasoning:
                            full_reasoning += reasoning

                        content = delta.get("content")
                        if content:
                            full_content += content
                            callback(json.dumps({
                                "conversation_id": request.conversation_id,
                                "stream_id": request.stream_id,
                                "delta": content
                            }))

                        finish_reason = choices[0].get("finish_reason")
                        if finish_reason:
                            self._check_finish_reason(finish_reason)
                            if usage:
                                break
                            # the usage may come in a chunk after the finish_reason: read on until [DONE]

                think, resp = self._split(full_content, full_reasoning)
                callback(json.dumps({
                    "conversation_id": request.conversation_id,
                    "stream_id": request.stream_id,
                    "response": resp,
                    "thinking": think,
                    "model": model,
                    "prompt_tokens": usage.get("prompt_tokens") or 0,           # 0 when llama-server sent no usage
                    "completion_tokens": usage.get("completion_tokens") or 0
                }))
                return ChatResponse(role="assistant", content=resp, think=think)

            else:
                http_response = requests.post(
                    self.url,
                    json=payload,
                    headers=headers,
                    timeout=request.timeout or LLAMA_NON_STREAM_TIMEOUT
                )
                http_response.raise_for_status()

                data = http_response.json()
                choice = data["choices"][0]
                self._check_finish_reason(choice.get("finish_reason"))
                message = choice["message"]
                think, resp = self._split(message.get("content"), message.get("reasoning_content"))
                usage = data.get("usage") or {}     # the hub sees a cut off reply and what the call cost
                return ChatResponse(role="assistant", content=resp, think=think, finish_reason=choice.get("finish_reason") or "",
                                    prompt_tokens=usage.get("prompt_tokens") or 0, completion_tokens=usage.get("completion_tokens") or 0,
                                    model=data.get("model") or "")

        except requests.exceptions.RequestException as e:
            return self._fail(request, callback, f"Request failed: {str(e)}")
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            return self._fail(request, callback, f"Invalid response: {str(e)}")
        except Exception as e:
            return self._fail(request, callback, f"Unexpected error: {str(e)}")

    def _fail(self, request: ChatRequestLlama, callback, error: str) -> ChatResponse:
        logger.error(error)
        if request.stream and callback:
            callback(json.dumps({
                "conversation_id": request.conversation_id,
                "stream_id": request.stream_id,
                "response": "",
                "error": error
            }))
        return ChatResponse(role="error", content=error)
