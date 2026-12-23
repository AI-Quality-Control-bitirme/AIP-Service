from app.agents.precheck.schema import TranscriptCorrection
from app.agents.precheck.spelling import merge_corrections, repair_known_names
from app.agents.transcript import Transcript


def _transcript(text: str) -> Transcript:
    return Transcript.model_validate({
        "call_id": "C1",
        "segments": [{"segment_id": "S1", "speaker": "representative", "start": 0, "end": 1, "text": text}],
    })


def test_split_company_name_is_joined():
    assert repair_known_names("Adem Pira, Nisan burada.", ["Adempira"]) == "Adempira, Nisan burada."


def test_a_near_hotel_name_is_restored():
    assert repair_known_names("Hatice Termal Ankara, Feyziye.", ["Hattuşa Termal"]) == (
        "Hattuşa Termal Ankara, Feyziye."
    )


def test_an_unrelated_word_is_left_alone():
    assert repair_known_names("Merhaba, kolay gelsin.", ["Hattuşa Termal", "Adempira"]) == "Merhaba, kolay gelsin."


def test_llm_and_catalog_fixes_are_merged():
    transcript = _transcript("Adem Pira, Nisan burada.")
    proposed = (TranscriptCorrection(segment_id="S1", text="Adem Pira, Nisan burada."),)
    corrections = merge_corrections(transcript, proposed, ["Adempira"])
    assert corrections[0].original == "Adem Pira, Nisan burada."
    assert corrections[0].text == "Adempira, Nisan burada."


def test_a_correction_that_drops_unrelated_words_is_rejected():
    transcript = _transcript("Hatice Termal Ankara, Feyziye.")
    proposed = (TranscriptCorrection(segment_id="S1", text="Hattuşa Termal, Feyziye."),)
    corrections = merge_corrections(transcript, proposed, ["Hattuşa Termal"])
    assert corrections[0].text == "Hattuşa Termal Ankara, Feyziye."
