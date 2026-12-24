import pytest

from app.llm import (
    LLMClient,
    LLMPermanentError,
    LLMRateLimitError,
    LLMRetriesExhaustedError,
    LLMTimeoutError,
    LLMTransientError,
    ProviderOutput,
)
from app.llm.providers.fake import FakeProvider

pytestmark = pytest.mark.anyio


class SleepRecorder:
    """Stands in for asyncio.sleep so backoff is checked without waiting."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_client(fake: FakeProvider, sleep: SleepRecorder, **kwargs) -> LLMClient:
    kwargs.setdefault("timeout_s", 5)
    return LLMClient(fake, sleep=sleep, **kwargs)


async def test_returns_text_and_usage():
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
    output = ProviderOutput(text='{"ok": true}', model="fake-model-001", input_tokens=12, output_tokens=5)
    fake = FakeProvider([output])
    client = make_client(fake, SleepRecorder(), clock=iter([10.0, 10.25]).__next__)

    response = await client.generate(system="sys", prompt="prompt", json_schema=schema)

    assert response.text == '{"ok": true}'
    assert response.provider == "fake"
    assert response.model == "fake-model-001"
    assert (response.input_tokens, response.output_tokens) == (12, 5)
    assert response.latency_s == pytest.approx(0.25)
    assert response.retries == 0
    assert fake.requests[0].json_schema == schema


async def test_temporary_error_is_retried_then_succeeds():
    sleep = SleepRecorder()
    client = make_client(FakeProvider([LLMTransientError("503 UNAVAILABLE"), "ok"]), sleep)

    response = await client.generate(system="sys", prompt="prompt")

    assert response.text == "ok"
    assert response.retries == 1
    assert sleep.calls == [1]


async def test_retries_stop_after_max_and_name_last_cause():
    sleep = SleepRecorder()
    fake = FakeProvider([LLMTransientError("429 RESOURCE_EXHAUSTED") for _ in range(4)] + ["never reached"])
    client = make_client(fake, sleep)

    with pytest.raises(LLMRetriesExhaustedError) as caught:
        await client.generate(system="sys", prompt="prompt")

    assert caught.value.attempts == 4
    assert "429" in str(caught.value)
    assert isinstance(caught.value.last_error, LLMTransientError)
    assert len(fake.requests) == 4
    assert sleep.calls == [1, 2, 4]


async def test_permanent_error_is_not_retried():
    sleep = SleepRecorder()
    fake = FakeProvider([LLMPermanentError("400 INVALID_ARGUMENT"), "never reached"])
    client = make_client(fake, sleep)

    with pytest.raises(LLMPermanentError, match="400"):
        await client.generate(system="sys", prompt="prompt")

    assert sleep.calls == []
    assert len(fake.requests) == 1


async def test_max_retries_zero_makes_one_attempt():
    sleep = SleepRecorder()
    fake = FakeProvider([LLMTransientError("503"), "never reached"])
    client = make_client(fake, sleep, max_retries=0)

    with pytest.raises(LLMRetriesExhaustedError) as caught:
        await client.generate(system="sys", prompt="prompt")

    assert caught.value.attempts == 1
    assert sleep.calls == []
    assert len(fake.requests) == 1


async def test_timeout_counts_as_temporary():
    client = make_client(FakeProvider(["late"], delay_s=1), SleepRecorder(), timeout_s=0.01, max_retries=0)

    with pytest.raises(LLMRetriesExhaustedError) as caught:
        await client.generate(system="sys", prompt="prompt")

    assert isinstance(caught.value.last_error, LLMTimeoutError)


@pytest.mark.parametrize(("max_retries", "timeout_s"), [(4, 5), (-1, 5), (3, 0)])
def test_invalid_settings_rejected(max_retries, timeout_s):
    with pytest.raises(ValueError):
        LLMClient(FakeProvider(), timeout_s=timeout_s, max_retries=max_retries)


async def test_logs_carry_usage_but_no_prompt_text(caplog):
    caplog.set_level("DEBUG")
    client = make_client(FakeProvider([LLMTransientError("503"), "ok"]), SleepRecorder())

    await client.generate(system="SYSTEM-MARKER", prompt="TRANSCRIPT-MARKER")

    assert "provider=fake" in caplog.text
    assert "retries=1" in caplog.text
    assert "SYSTEM-MARKER" not in caplog.text
    assert "TRANSCRIPT-MARKER" not in caplog.text


async def test_rate_limit_waits_as_long_as_the_provider_asks_without_using_a_retry():
    sleep = SleepRecorder()
    limited = [LLMRateLimitError("429", retry_after_s=20.5), LLMRateLimitError("429", retry_after_s=30)]
    client = make_client(FakeProvider([*limited, "ok"]), sleep, max_retries=0, rate_limit_wait_s=100)

    response = await client.generate(system="sys", prompt="prompt")

    assert response.text == "ok"
    assert sleep.calls == [21.5, 31]


async def test_rate_limit_waits_share_one_budget_for_the_whole_evaluation():
    sleep = SleepRecorder()
    limited = LLMRateLimitError("429", retry_after_s=59)
    client = make_client(FakeProvider([limited, "first", limited, limited, limited, limited]), sleep, rate_limit_wait_s=100)

    assert (await client.generate(system="sys", prompt="one")).text == "first"
    with pytest.raises(LLMRetriesExhaustedError):
        await client.generate(system="sys", prompt="two")

    # A second minute does not fit in the budget, so the usual short retries are all that is left.
    assert sleep.calls == [60, 1, 2, 4]


async def test_a_rate_limit_without_a_delay_uses_the_usual_retries():
    sleep = SleepRecorder()
    client = make_client(FakeProvider([LLMRateLimitError("429"), "ok"]), sleep, rate_limit_wait_s=100)

    assert (await client.generate(system="sys", prompt="prompt")).retries == 1
    assert sleep.calls == [1]


async def test_reports_when_it_waits_for_the_rate_limit():
    seen = []

    async def sleep(seconds):
        seen.append(f"sleep {seconds:g}")

    client = LLMClient(
        FakeProvider([LLMRateLimitError("429", retry_after_s=9), LLMTransientError("503"), "ok"]),
        timeout_s=5, sleep=sleep, rate_limit_wait_s=100,
    )
    client.on_rate_limit_wait = seen.append

    await client.generate(system="sys", prompt="prompt")

    assert seen == [10, "sleep 10", None, "sleep 1"]
