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


@pytest.fixture
def context():
    from datetime import date

    from app.agents.context import AgentContext
    from app.agents.precheck.backfill import CompanyData, Lookup
    from app.agents.precheck.schema import ProductMatch, Stay

    stay_args = {"product_id": "DLX-NRF", "arrival_date": "2026-11-14", "departure_date": "2026-11-16"}
    return AgentContext(
        call_type="booking",
        products=(ProductMatch(mention="iadesiz oda", product_id="DLX-NRF", evidence_segment_ids=("S2",)),),
        stay=Stay(arrival_date=date(2026, 11, 14), departure_date=date(2026, 11, 16)),
        company_data=CompanyData(
            products=(Lookup(tool="get_product", args={"product_id": "DLX-NRF"}, status="ok",
                             data={"product_id": "DLX-NRF", "room_name": "Deniz Manzaralı Deluxe",
                                   "weekend_price_per_night": 3230},
                             error=None, audit_id="audit-1"),),
            availability=(Lookup(tool="get_availability", args=stay_args, status="skipped",
                                 data=None, error=None, audit_id=None),),
            procedure=Lookup(tool="get_procedure", args={"call_type": "booking"}, status="ok",
                             data={"call_type": "booking", "steps": ["Misafir adını al"]},
                             error=None, audit_id="audit-2"),
        ),
        extra_lookups=(),
    )
