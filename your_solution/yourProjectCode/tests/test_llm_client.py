from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field

from src.cache import ResponseCache
from src.config import AppConfig, load_config
from src.errors import (
    ERR_CIRCUIT_BREAKER_TRIPPED,
    ERR_LLM_API_TRANSIENT,
    ERR_LLM_SCHEMA_VIOLATION,
    TripQuestError,
)
from src.llm_client import LLMClient, api_schema
from src.models import ItineraryProposal, LogisticsProposal, TravelAgentNarrative


class SampleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str


class FakeAPIError(Exception):
    def __init__(self, status_code: int, message: str = "api") -> None:
        super().__init__(message)
        self.status_code = status_code


def test_structured_output_parses_valid_json() -> None:
    calls: list[dict[str, Any]] = []

    def generate(prompt: str, **kwargs: Any) -> str:
        calls.append({"prompt": prompt, **kwargs})
        return '{"answer": "ok"}'

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    result = client.generate_structured("hello", SampleOut)
    assert result.answer == "ok"
    assert client.logical_calls == 1
    assert calls[0]["temperature"] == 0.2
    assert calls[0]["timeout_sec"] == 300.0


def test_schema_repair_retries_once_then_succeeds() -> None:
    responses = iter(["not-json", '{"answer": "fixed"}'])

    def generate(prompt: str, **kwargs: Any) -> str:
        return next(responses)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    result = client.generate_structured("hello", SampleOut)
    assert result.answer == "fixed"
    assert client.logical_calls == 2


def test_schema_repair_fails_after_one_retry() -> None:
    def generate(prompt: str, **kwargs: Any) -> str:
        return '{"wrong": true}'

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert exc.value.code == ERR_LLM_SCHEMA_VIOLATION
    assert client.logical_calls == 2


def test_transient_retries_twice_with_backoff() -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    def generate(prompt: str, **kwargs: Any) -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise FakeAPIError(429)
        return '{"answer": "ok"}'

    client = LLMClient(generate_fn=generate, sleep_fn=sleeps.append)
    result = client.generate_structured("hello", SampleOut)
    assert result.answer == "ok"
    assert attempts["n"] == 3
    assert sleeps == [30.0, 60.0]


def test_transient_error_after_two_retries() -> None:
    def generate(prompt: str, **kwargs: Any) -> str:
        raise FakeAPIError(503)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert exc.value.code == ERR_LLM_API_TRANSIENT
    assert (client.logical_calls, client.http_retries) == (1, 2)


def test_circuit_breaker_trips_at_15_calls() -> None:
    def generate(prompt: str, **kwargs: Any) -> str:
        return '{"answer": "ok"}'

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    for _ in range(15):
        client.generate_structured("hello", SampleOut)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert exc.value.code == ERR_CIRCUIT_BREAKER_TRIPPED
    assert client.logical_calls == 15


@pytest.mark.parametrize("status", [500, 502, 504])
def test_server_errors_are_retried(status: int) -> None:
    responses = iter([FakeAPIError(status), '{"answer": "ok"}'])

    def generate(prompt: str, **kwargs: Any) -> str:
        item = next(responses)
        if isinstance(item, Exception):
            raise item
        return item

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    assert client.generate_structured("hello", SampleOut).answer == "ok"
    assert (client.logical_calls, client.http_retries) == (1, 1)


def test_sdk_call_applies_timeout_and_disables_hidden_retries(monkeypatch) -> None:
    from google import genai

    seen: dict[str, Any] = {}

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)
            self.models = self

        def generate_content(self, **kwargs: Any):
            return type("R", (), {"text": '{"answer": "ok"}'})()

    monkeypatch.setattr(genai, "Client", FakeClient)
    config = AppConfig(gemini_api_key="test-key", gemini_model="m", role_models={})
    LLMClient(config=config).generate_structured("hello", SampleOut)
    options = seen["http_options"]
    assert options.timeout == 300_000  # the SDK takes milliseconds
    assert options.retry_options.attempts == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404, None])
def test_non_transient_errors_are_fatal_and_not_retried(status) -> None:
    error = RuntimeError("sdk") if status is None else FakeAPIError(status)
    calls: list[str] = []

    def generate(prompt: str, **kwargs: Any) -> str:
        calls.append(prompt)
        raise error

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)

    assert exc.value.code == "ERR_LLM_API_FATAL"
    assert len(calls) == 1


def test_unconfigured_client_is_fatal() -> None:
    with pytest.raises(TripQuestError) as exc:
        LLMClient().generate_structured("hello", SampleOut)

    assert exc.value.code == "ERR_LLM_API_FATAL"


@pytest.mark.parametrize("wording", ["limit per day", "DAILY limit", "quota_exceeded"])
def test_daily_quota_wordings_are_not_retried(wording: str) -> None:
    def generate(prompt: str, **kwargs: Any) -> str:
        raise FakeAPIError(429, wording)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)

    assert (exc.value.code, client.http_attempts) == ("ERR_DAILY_QUOTA", 1)


def test_repair_prompt_carries_the_validation_error() -> None:
    prompts: list[str] = []
    responses = iter(['{"wrong": 1}', '{"answer": "ok"}'])

    def generate(prompt: str, **kwargs: Any) -> str:
        prompts.append(prompt)
        return next(responses)

    LLMClient(generate_fn=generate).generate_structured("hello", SampleOut)

    assert "Field required" in prompts[1]


def test_thinking_level_is_sent_and_is_part_of_the_cache_key(tmp_path, monkeypatch) -> None:
    from google import genai

    sent: list[str] = []

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            self.models = self

        def generate_content(self, **kwargs: Any):
            sent.append(kwargs["config"].thinking_config.thinking_level.value)
            return type("R", (), {"text": '{"answer": "ok"}'})()

    monkeypatch.setattr(genai, "Client", FakeClient)
    for level in ("low", "low", "high"):
        config = AppConfig(
            gemini_api_key="k", gemini_model="m", role_models={}, thinking_level=level
        )
        LLMClient(config=config, cache=ResponseCache(tmp_path)).generate_structured("p", SampleOut)

    assert sent == ["LOW", "HIGH"]


def test_std_51_thinking_level_per_role_and_env_override(monkeypatch) -> None:
    roles = ("itinerary", "budget", "travel_agent")
    monkeypatch.delenv("LLM_THINKING_LEVEL", raising=False)
    assert [load_config(env_file=None).thinking_for(r) for r in roles] == ["medium", "low", "low"]
    monkeypatch.setenv("LLM_THINKING_LEVEL", "high")
    assert [load_config(env_file=None).thinking_for(r) for r in roles] == ["high"] * 3


def _fake_sdk(monkeypatch, finish_reason=None) -> list[dict[str, Any]]:
    from google import genai
    from google.genai import types

    sent: list[dict[str, Any]] = []

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            self.models = self

        def generate_content(self, **kwargs: Any):
            sent.append(kwargs)
            reason = finish_reason and types.FinishReason[finish_reason]
            candidate = types.Candidate(
                content=types.Content(parts=[types.Part(text='{"answer": "ok"}')]),
                finish_reason=reason,
            )
            usage = types.GenerateContentResponseUsageMetadata(
                prompt_token_count=11, thoughts_token_count=7, candidates_token_count=5
            )
            return types.GenerateContentResponse(candidates=[candidate], usage_metadata=usage)

    monkeypatch.setattr(genai, "Client", FakeClient)
    return sent


def test_std_51_each_role_sends_its_model_level_and_schema(monkeypatch) -> None:
    sent = _fake_sdk(monkeypatch, "STOP")
    config = AppConfig(gemini_api_key="k", gemini_model="m", role_models={"budget": "b"})
    client = LLMClient(config=config)
    for role in ("budget", "itinerary"):
        client.generate_structured("p", SampleOut, role=role)

    assert [s["model"] for s in sent] == ["b", "m"]
    configs = [s["config"] for s in sent]
    assert [c.thinking_config.thinking_level.value for c in configs] == ["LOW", "MEDIUM"]
    assert all(c.response_json_schema == api_schema(SampleOut) for c in configs)
    assert all(c.response_schema is None for c in configs)  # the API allows only one of them
    assert all(c.max_output_tokens is None for c in configs)


# Documented by google-genai 1.73.1 for GenerateContentConfig.response_json_schema.
SUPPORTED = set(
    "$id $defs $ref $anchor type format title description enum items prefixItems minItems maxItems "
    "minimum maximum anyOf oneOf properties additionalProperties required propertyOrdering".split()
)


def _schema_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every sub-schema; the keys of `properties` and `$defs` are names, not keywords."""
    children = [*node.get("properties", {}).values(), *node.get("$defs", {}).values()]
    children += node.get("anyOf", [])
    children += [node["items"]] if "items" in node else []
    return [node, *(found for child in children for found in _schema_nodes(child))]


@pytest.mark.parametrize("schema", [LogisticsProposal, ItineraryProposal, TravelAgentNarrative])
def test_std_51_only_supported_keywords_are_sent(schema) -> None:
    sent, full = _schema_nodes(api_schema(schema)), _schema_nodes(schema.model_json_schema())

    assert len(sent) == len(full)
    for ours, original in zip(sent, full, strict=True):
        assert set(ours) <= SUPPORTED
        assert set(original) - set(ours) <= {"default"}  # nothing else is lost
        assert "$ref" not in ours or all(key.startswith("$") for key in ours)


def test_api_schema_keeps_names_and_cleans_beside_a_reference() -> None:
    class Inner(BaseModel):
        x: int

    class Odd(BaseModel):
        default: str = "a"  # a field named like a keyword
        inner: Inner = Field(default=Inner(x=1), description="d")

    sent = api_schema(Odd)
    assert sent["properties"]["default"] == {"title": "Default", "type": "string"}
    assert sent["properties"]["inner"] == {"$ref": "#/$defs/Inner"}


def test_fields_removed_from_the_sent_schema_are_still_validated_locally() -> None:
    answers = iter(['{"question_for_human": "?", "extra": 1}', '{"question_for_human": "?"}'])
    client = LLMClient(generate_fn=lambda prompt, **_: next(answers))
    assert client.generate_structured("p", TravelAgentNarrative).violated_constraints == []
    assert client.logical_calls == 2


def test_std_51_truncated_answer_stops_without_repair_or_retry(monkeypatch, tmp_path) -> None:
    sent = _fake_sdk(monkeypatch, "MAX_TOKENS")
    config = AppConfig(gemini_api_key="k", gemini_model="m", role_models={})
    client = LLMClient(config=config, cache=ResponseCache(tmp_path))
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("p", SampleOut, role="itinerary")

    assert exc.value.code == "ERR_LLM_OUTPUT_TRUNCATED"
    assert (len(sent), client.logical_calls, client.http_retries) == (1, 1, 0)
    assert list(tmp_path.iterdir()) == []


def test_schema_retries_zero_fails_at_once_and_carries_the_raw_answer() -> None:
    calls: list[str] = []

    def generate(prompt: str, **_: Any) -> str:
        calls.append(prompt)
        return f'{{"wrong": {len(calls)}}}'

    for retries, last in ((0, 1), (1, 2)):
        calls.clear()
        client = LLMClient(generate_fn=generate, schema_retries=retries)
        with pytest.raises(TripQuestError) as exc:
            client.generate_structured("hello", SampleOut)
        assert exc.value.code == ERR_LLM_SCHEMA_VIOLATION
        assert exc.value.raw == f'{{"wrong": {last}}}'
        assert len(calls) == client.logical_calls == last


def test_truncated_answer_carries_its_raw_text(monkeypatch) -> None:
    _fake_sdk(monkeypatch, "MAX_TOKENS")
    config = AppConfig(gemini_api_key="k", gemini_model="m", role_models={})
    with pytest.raises(TripQuestError) as exc:
        LLMClient(config=config).generate_structured("p", SampleOut)
    assert exc.value.raw == '{"answer": "ok"}'


def test_every_http_error_is_named() -> None:
    replies = iter([FakeAPIError(503), FakeAPIError(429), TimeoutError("slow")])

    def generate(prompt: str, **_: Any) -> str:
        raise next(replies)

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert client.http_errors == ["503", "429", "TimeoutError"]
    assert exc.value.raw is None
    client.new_scenario()
    assert client.http_errors == []


def test_std_51_every_answer_leaves_a_call_record(monkeypatch, tmp_path) -> None:
    config = AppConfig(gemini_api_key="k", gemini_model="m", role_models={"budget": "b"})
    client = LLMClient(config=config, cache=ResponseCache(tmp_path))
    _fake_sdk(monkeypatch, "STOP")
    for _ in range(2):  # the second one is a cache hit
        client.generate_structured("p", SampleOut, role="budget")
    _fake_sdk(monkeypatch, "MAX_TOKENS")
    with pytest.raises(TripQuestError):
        client.generate_structured("p", SampleOut, role="itinerary")

    first, truncated = client.call_records
    assert (first.model, first.thinking_level, first.finish_reason) == ("b", "low", "STOP")
    assert (first.input_tokens, first.thinking_tokens, first.output_tokens) == (11, 7, 5)
    assert (truncated.model, truncated.thinking_level) == ("m", "medium")
    assert (truncated.finish_reason, truncated.output_tokens) == ("MAX_TOKENS", 5)

    client.new_scenario()
    assert client.call_records == []


def test_network_error_of_the_installed_sdk_is_transient(monkeypatch) -> None:
    """The real SDK against a closed local port. Newer major versions raise other classes."""
    from google import genai
    from google.genai.client import Client

    def local(**kwargs: Any) -> Client:
        kwargs["http_options"].base_url = "http://127.0.0.1:9"
        return Client(**kwargs)

    monkeypatch.setattr(genai, "Client", local)
    config = AppConfig(gemini_api_key="test-key", gemini_model="m", role_models={})
    client = LLMClient(config=config, max_http_retries=0)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)

    assert exc.value.code == "ERR_RETRY_LIMIT"  # not ERR_LLM_API_FATAL
    assert client.http_errors == ["ConnectError"]


@pytest.mark.parametrize("error", [httpx.ConnectError("down"), ConnectionResetError("reset")])
def test_network_drops_are_retried(error: Exception) -> None:
    responses = iter([error, '{"answer": "ok"}'])

    def generate(prompt: str, **kwargs: Any) -> str:
        item = next(responses)
        if isinstance(item, Exception):
            raise item
        return item

    client = LLMClient(generate_fn=generate, sleep_fn=lambda _: None)

    assert client.generate_structured("hello", SampleOut).answer == "ok"
    assert (client.logical_calls, client.http_retries) == (1, 1)


class Clock:
    """Fake time: a request and the wait before a retry both move it."""

    def __init__(self) -> None:
        self.now = 100.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _timed_client(replies: list[Any], **kwargs: Any) -> LLMClient:
    """Each reply is (seconds the request took, an answer or the error it raises)."""
    clock, queue = Clock(), iter(replies)

    def generate(prompt: str, **_: Any) -> str:
        seconds, reply = next(queue)
        clock.advance(seconds)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return LLMClient(
        generate_fn=generate, sleep_fn=clock.advance, clock_fn=lambda: clock.now, **kwargs
    )


def _requests(client: LLMClient) -> list[tuple[float, str]]:
    return [(record.seconds, record.outcome) for record in client.request_records]


def test_std_51_request_record_excludes_the_wait_before_a_retry() -> None:
    client = _timed_client([(5.0, FakeAPIError(503)), (7.0, '{"answer": "ok"}')])
    client.generate_structured("hello", SampleOut)
    assert _requests(client) == [(5.0, "503"), (7.0, "answered")]

    client.new_scenario()
    assert client.request_records == []


@pytest.mark.parametrize(
    ("replies", "code", "outcomes"),
    [
        ([FakeAPIError(503)] * 3, "ERR_LLM_API_TRANSIENT", ["503"] * 3),
        ([FakeAPIError(429, "limit per day")], "ERR_DAILY_QUOTA", ["429"]),
        ([FakeAPIError(400)], "ERR_LLM_API_FATAL", ["400"]),
        ([RuntimeError("sdk")], "ERR_LLM_API_FATAL", ["RuntimeError"]),
    ],
)
def test_std_51_a_final_failure_leaves_all_its_requests(replies, code, outcomes) -> None:
    client = _timed_client([(2.0, reply) for reply in replies])
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert exc.value.code == code
    assert _requests(client) == [(2.0, outcome) for outcome in outcomes]


def test_std_51_the_request_that_hits_the_retry_limit_is_recorded() -> None:
    client = _timed_client([(2.0, FakeAPIError(503))], max_http_retries=0)
    with pytest.raises(TripQuestError) as exc:
        client.generate_structured("hello", SampleOut)
    assert exc.value.code == "ERR_RETRY_LIMIT"
    assert _requests(client) == [(2.0, "503")]


def test_std_51_an_error_without_a_status_is_recorded_by_its_class_name() -> None:
    errors = [httpx.RemoteProtocolError("closed"), httpx.ReadTimeout("slow")]
    client = _timed_client([(300.0, errors[0]), (301.0, errors[1]), (9.0, '{"answer": "ok"}')])
    client.generate_structured("hello", SampleOut)
    assert _requests(client) == [
        (300.0, "RemoteProtocolError"), (301.0, "ReadTimeout"), (9.0, "answered"),
    ]


def test_std_51_the_request_record_never_holds_the_key() -> None:
    config = AppConfig(gemini_api_key="secret-key", gemini_model="m", role_models={})
    client = _timed_client([(1.0, RuntimeError("bad key secret-key"))], config=config)
    with pytest.raises(TripQuestError):
        client.generate_structured("hello", SampleOut)
    assert _requests(client) == [(1.0, "RuntimeError")]
    assert "secret-key" not in repr(client.request_records)


def test_std_51_a_rejected_or_truncated_answer_is_recorded_as_answered(monkeypatch) -> None:
    client = _timed_client([(3.0, "not json"), (4.0, '{"wrong": 1}')])
    with pytest.raises(TripQuestError):
        client.generate_structured("hello", SampleOut)
    assert _requests(client) == [(3.0, "answered"), (4.0, "answered")]

    _fake_sdk(monkeypatch, "MAX_TOKENS")
    config = AppConfig(gemini_api_key="k", gemini_model="m", role_models={})
    client = LLMClient(config=config)
    with pytest.raises(TripQuestError):
        client.generate_structured("p", SampleOut)
    assert [record.outcome for record in client.request_records] == ["answered"]


def test_std_51_no_request_no_record(tmp_path) -> None:
    client = _timed_client([(1.0, '{"answer": "ok"}')], cache=ResponseCache(tmp_path))
    for _ in range(2):  # the second one is a cache hit
        client.generate_structured("hello", SampleOut)
    assert (len(client.request_records), client.cache_hits) == (1, 1)

    without_key = LLMClient()
    with pytest.raises(TripQuestError):
        without_key.generate_structured("hello", SampleOut)
    assert without_key.request_records == []
