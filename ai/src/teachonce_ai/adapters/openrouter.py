import json
from collections.abc import Callable, Mapping
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 30


class OpenRouterAdapterError(RuntimeError):
    pass


class OpenRouterStructuredModel:
    def __init__(
        self,
        model_id: str,
        api_key: str,
        request_sender: Callable[..., Any] = urlopen,
    ):
        self.model_id = model_id
        self._api_key = api_key
        self._request_sender = request_sender

    def generate(
        self, request: Mapping[str, Any], *, max_output_tokens: int
    ) -> Mapping[str, Any]:
        message = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
        payload = json.dumps({
            "model": self.model_id,
            "messages": [{"role": "user", "content": message}],
            "response_format": {"type": "json_object"},
            "max_tokens": max_output_tokens,
        }).encode()
        http_request = Request(
            OPENROUTER_CHAT_COMPLETIONS_URL,
            data=payload,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            response = self._request_sender(http_request, timeout=REQUEST_TIMEOUT_SECONDS)
            response_payload = json.loads(response.read())
        except HTTPError as error:
            raise OpenRouterAdapterError(
                f"OpenRouter request failed (HTTP {error.code})"
            ) from error
        except TimeoutError as error:
            raise OpenRouterAdapterError("OpenRouter request timed out") from error
        except (URLError, OSError) as error:
            raise OpenRouterAdapterError("OpenRouter request failed") from error
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise OpenRouterAdapterError("OpenRouter response is not valid JSON") from error

        try:
            content = response_payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise OpenRouterAdapterError("OpenRouter response format is invalid") from error
        if not isinstance(content, str):
            raise OpenRouterAdapterError("OpenRouter response format is invalid")
        try:
            output = json.loads(content)
        except json.JSONDecodeError as error:
            raise OpenRouterAdapterError("OpenRouter response is not valid JSON") from error
        if not isinstance(output, dict):
            raise OpenRouterAdapterError("OpenRouter response must be a JSON object")
        return output
