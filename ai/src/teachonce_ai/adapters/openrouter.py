import json
from collections.abc import Callable, Mapping
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..contracts.common import reject_secret_payload

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 30


class OpenRouterAdapterError(RuntimeError):
    pass


class OpenRouterMalformedOutput(OpenRouterAdapterError):
    """The model answered, but not with a JSON object. Worth one more try."""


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
        schema = request.get("outputSchema")
        response_format = (
            {
                "type": "json_schema",
                "json_schema": {"name": "teachonce_output", "strict": True, "schema": schema},
            }
            if isinstance(schema, dict)
            else {"type": "json_object"}
        )
        try:
            return self._generate(request, response_format, max_output_tokens)
        except HTTPError as error:
            if response_format["type"] == "json_schema" and error.code in {400, 404, 422}:
                try:
                    return self._generate(request, {"type": "json_object"}, max_output_tokens)
                except HTTPError as fallback_error:
                    error = fallback_error
            detail = _error_detail(error)
            raise OpenRouterAdapterError(
                f"OpenRouter request failed (HTTP {error.code}){detail}"
            ) from error

    def _generate(
        self,
        request: Mapping[str, Any],
        response_format: dict[str, Any],
        max_output_tokens: int,
    ) -> Mapping[str, Any]:
        message = json.dumps(request, separators=(",", ":"), ensure_ascii=False)
        payload = json.dumps({
            "model": self.model_id,
            "messages": [{"role": "user", "content": message}],
            "response_format": response_format,
            "max_tokens": max_output_tokens,
            # Recordings can hold real text: skip providers that keep or train on prompts.
            "provider": {"data_collection": "deny"},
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
        except HTTPError:
            raise
        except TimeoutError as error:
            raise OpenRouterAdapterError("OpenRouter request timed out") from error
        except (URLError, OSError) as error:
            raise OpenRouterAdapterError("OpenRouter request failed") from error
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise OpenRouterAdapterError("OpenRouter response is not valid JSON") from error

        try:
            content = response_payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise OpenRouterMalformedOutput("OpenRouter response format is invalid") from error
        if not isinstance(content, str):
            raise OpenRouterMalformedOutput("OpenRouter response format is invalid")
        try:
            output = json.loads(content)
        except json.JSONDecodeError as error:
            raise OpenRouterMalformedOutput("OpenRouter response is not valid JSON") from error
        if not isinstance(output, dict):
            raise OpenRouterMalformedOutput("OpenRouter response must be a JSON object")
        return output


def _error_detail(error: HTTPError) -> str:
    try:
        message = json.loads(error.read())["error"]["message"]
        reject_secret_payload(message)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return ""
    return f": {message[:200]}" if isinstance(message, str) else ""
