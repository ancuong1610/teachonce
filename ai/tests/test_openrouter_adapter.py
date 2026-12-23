import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from teachonce_ai.adapters.openrouter import OpenRouterAdapterError, OpenRouterStructuredModel


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()


def test_sends_json_object_request_to_pinned_chat_completions_model():
    requests = []

    def sender(request, *, timeout):
        requests.append((request, timeout))
        return FakeResponse({"choices": [{"message": {"content": '{"goal":"Build"}'}}]})

    model = OpenRouterStructuredModel(
        "google/gemma-4-31b-it:free", "secret-api-key", request_sender=sender
    )

    assert model.generate({"goal": "Build"}, max_output_tokens=123) == {"goal": "Build"}

    request, timeout = requests[0]
    assert request.method == "POST"
    assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert timeout == 30
    assert json.loads(request.data) == {
        "model": "google/gemma-4-31b-it:free",
        "messages": [{"role": "user", "content": '{"goal":"Build"}'}],
        "response_format": {"type": "json_object"},
        "max_tokens": 123,
        "provider": {"data_collection": "deny"},
    }
    assert request.get_header("Authorization") == "Bearer secret-api-key"


def test_sends_strict_json_schema_when_agent_supplies_output_schema():
    requests = []
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {"goal": {"type": "string"}},
    }

    def sender(request, *, timeout):
        requests.append(json.loads(request.data))
        return FakeResponse({"choices": [{"message": {"content": '{"goal":"Build"}'}}]})

    model = OpenRouterStructuredModel("model", "key", request_sender=sender)
    model.generate({"outputSchema": schema}, max_output_tokens=1)
    assert requests[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "teachonce_output", "strict": True, "schema": schema},
    }


def test_falls_back_to_json_object_when_provider_rejects_json_schema():
    requests = []

    def sender(request, *, timeout):
        requests.append(json.loads(request.data))
        if len(requests) == 1:
            raise HTTPError(request.full_url, 400, "Bad Request", {}, None)
        return FakeResponse({"choices": [{"message": {"content": '{"goal":"Build"}'}}]})

    model = OpenRouterStructuredModel("model", "key", request_sender=sender)
    assert model.generate(
        {"outputSchema": {"type": "object"}}, max_output_tokens=1
    ) == {"goal": "Build"}
    assert [request["response_format"]["type"] for request in requests] == [
        "json_schema", "json_object"
    ]


def test_rejects_malformed_json_content():
    model = OpenRouterStructuredModel(
        "google/gemma-4-31b-it:free",
        "secret-api-key",
        request_sender=lambda request, *, timeout: FakeResponse(
            {"choices": [{"message": {"content": "not json"}}]}
        ),
    )

    with pytest.raises(OpenRouterAdapterError, match="valid JSON"):
        model.generate({}, max_output_tokens=1)


def test_rejects_non_object_json_content():
    model = OpenRouterStructuredModel(
        "google/gemma-4-31b-it:free",
        "secret-api-key",
        request_sender=lambda request, *, timeout: FakeResponse(
            {"choices": [{"message": {"content": "[]"}}]}
        ),
    )

    with pytest.raises(OpenRouterAdapterError, match="JSON object"):
        model.generate({}, max_output_tokens=1)


def test_http_failure_does_not_expose_bearer_header():
    api_key = "secret-api-key"

    def sender(request, *, timeout):
        raise HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

    model = OpenRouterStructuredModel("model", api_key, request_sender=sender)

    with pytest.raises(OpenRouterAdapterError, match="HTTP 429") as error:
        model.generate({}, max_output_tokens=1)

    assert api_key not in str(error.value)
    assert "Bearer" not in str(error.value)


def test_http_failure_exposes_structured_error_message():
    def sender(request, *, timeout):
        raise HTTPError(
            request.full_url,
            400,
            "Bad Request",
            {},
            BytesIO(b'{"error":{"message":"max_tokens is too large"}}'),
        )

    model = OpenRouterStructuredModel("model", "secret-api-key", request_sender=sender)

    with pytest.raises(
        OpenRouterAdapterError,
        match=r"HTTP 400\): max_tokens is too large",
    ):
        model.generate({}, max_output_tokens=1)


def test_timeout_failure_is_safe():
    api_key = "secret-api-key"

    def sender(request, *, timeout):
        raise TimeoutError("connection to https://example.test timed out")

    model = OpenRouterStructuredModel("model", api_key, request_sender=sender)

    with pytest.raises(OpenRouterAdapterError, match="timed out") as error:
        model.generate({}, max_output_tokens=1)

    assert api_key not in str(error.value)
    assert "example.test" not in str(error.value)
