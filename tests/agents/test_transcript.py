import pytest
from pydantic import ValidationError

from app.agents.transcript import Transcript


def seg(i, speaker="representative", start=0.0, end=1.0):
    return {"segment_id": f"S{i}", "speaker": speaker, "start": start, "end": end, "text": "Merhaba"}


def test_valid_transcript_is_accepted_and_extra_fields_ignored():
    t = Transcript.model_validate(
        {"call_id": "T01", "call_date": "2026-11-03", "segments": [seg(1), seg(2, "customer", 1.0, 2.0)]}
    )
    assert t.segment_ids == frozenset({"S1", "S2"})
    assert t.segments[1].speaker == "customer"


@pytest.mark.parametrize("label", ["Agent", "Customer", "agent", "speaker_0", ""])
def test_other_speaker_labels_are_rejected(label):
    with pytest.raises(ValidationError, match="representative"):
        Transcript.model_validate({"call_id": "T01", "segments": [seg(1, label)]})


def test_duplicate_segment_ids_are_rejected():
    with pytest.raises(ValidationError, match="duplicate segment_id: S1"):
        Transcript.model_validate({"call_id": "T01", "segments": [seg(1), seg(1, "customer", 1.0, 2.0)]})


def test_empty_segments_are_rejected():
    with pytest.raises(ValidationError):
        Transcript.model_validate({"call_id": "T01", "segments": []})


def test_end_before_start_is_rejected():
    with pytest.raises(ValidationError, match="S1"):
        Transcript.model_validate({"call_id": "T01", "segments": [seg(1, start=2.0, end=1.0)]})


def test_negative_start_is_rejected():
    with pytest.raises(ValidationError):
        Transcript.model_validate({"call_id": "T01", "segments": [seg(1, start=-0.5, end=1.0)]})


def test_empty_call_id_is_rejected():
    with pytest.raises(ValidationError):
        Transcript.model_validate({"call_id": "", "segments": [seg(1)]})
