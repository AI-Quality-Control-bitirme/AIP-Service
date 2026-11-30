import pytest

from app.agents.transcript import Transcript


@pytest.fixture
def anyio_backend():
    # Async tests use the anyio pytest plugin (@pytest.mark.anyio), on asyncio only.
    return "asyncio"


@pytest.fixture
def transcript() -> Transcript:
    lines = [
        ("representative", "İyi günler, Ege Mavi Otel, ben Selin. Nasıl yardımcı olabilirim?"),
        ("customer", "Merhaba, hafta sonu için oda bakıyorum."),
        ("representative", "Tabii, hemen kontrol ediyorum."),
        ("customer", "Teşekkürler, iyi günler."),
    ]
    return Transcript.model_validate({
        "call_id": "TEST-1",
        "segments": [
            {"segment_id": f"S{i}", "speaker": speaker, "start": float(i), "end": i + 0.9, "text": text}
            for i, (speaker, text) in enumerate(lines, start=1)
        ],
    })
