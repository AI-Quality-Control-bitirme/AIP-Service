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


def test_a_case_ending_is_not_treated_as_a_spelling_fix():
    transcript = _transcript("Kaz Dağları'nı mı?")
    proposed = (TranscriptCorrection(segment_id="S1", text="Kaz Dağları mı?"),)
    assert merge_corrections(transcript, proposed, ["Kaz Dağları"]) == ()


def test_an_unrelated_rewrite_is_not_kept():
    transcript = _transcript("Tatрезerv Thermal & Cafe, Fevziye.")
    proposed = (TranscriptCorrection(segment_id="S1", text="Tatrezerv Thermal & Cafe, Fevziye."),)
    assert merge_corrections(transcript, proposed, ["Kaz Dağları", "Kaz Dağları Superior Oda"]) == ()


def test_a_garbled_termal_greeting_is_restored_to_the_catalog_hotel():
    transcript = _transcript("Tatрезерв Thermal & Cafe, Fevziye.")
    corrections = merge_corrections(
        transcript,
        (),
        ["Kaz Dağları", "Hattuşa Termal", "Mock OTA"],
        hotel_names=("Kaz Dağları", "Hattuşa Termal", "Adempira İstanbul"),
    )
    assert corrections[0].original == "Tatрезерв Thermal & Cafe, Fevziye."
    assert corrections[0].text == "Hattuşa Termal, Fevziye."


def test_a_garbled_greeting_is_not_replaced_by_a_different_uploaded_hotel():
    transcript = _transcript("Tatрезерв Thermal & Cafe, Fevziye.")
    assert merge_corrections(
        transcript, (), ["Kaz Dağları"], hotel_names=("Kaz Dağları",),
    ) == ()


def test_a_customer_sentence_about_a_thermal_pool_is_left_alone():
    transcript = Transcript.model_validate({
        "call_id": "C1",
        "segments": [{"segment_id": "S1", "speaker": "customer", "start": 0, "end": 1,
                      "text": "Termal havuz var mı?"}],
    })
    assert merge_corrections(
        transcript, (), ["Hattuşa Termal"], hotel_names=("Hattuşa Termal",),
    ) == ()


def test_the_uploaded_product_name_is_restored():
    transcript = _transcript("Kaz Dağlar Superior, merhaba.")
    corrections = merge_corrections(transcript, (), ["Kaz Dağları", "Kaz Dağları Superior Oda"])
    assert corrections[0].text == "Kaz Dağları Superior, merhaba."


def test_two_termal_hotels_are_not_guessed():
    transcript = _transcript("Tatрезерв Thermal & Cafe, Fevziye.")
    assert merge_corrections(
        transcript,
        (),
        ["Hattuşa Termal", "Ankara Termal"],
        hotel_names=("Hattuşa Termal", "Ankara Termal"),
    ) == ()


def test_common_words_are_not_rewritten_as_hotel_names():
    names = ["Hattuşa Termal", "Ankara Termal Yarım Pansiyon", "Kaz Dağları"]
    assert repair_known_names("lütfen hatta kalınız.", names) == "lütfen hatta kalınız."
    assert repair_known_names("Numara yanlış mı oldu?", names) == "Numara yanlış mı oldu?"
    assert repair_known_names("Siz, eee, Ankara'yı mı aradınız?", names) == "Siz, eee, Ankara'yı mı aradınız?"


def test_ivr_segments_are_not_spelling_corrected():
    transcript = Transcript.model_validate({
        "call_id": "C1",
        "segments": [{"segment_id": "S1", "speaker": "representative", "start": 0, "end": 1,
                      "text": "lütfen hatta kalınız."}],
    })
    proposed = (TranscriptCorrection(segment_id="S1", text="lütfen Hattuşa kalınız."),)
    assert merge_corrections(transcript, proposed, ["Hattuşa Termal"], skip_ids=("S1",)) == ()


def test_a_hotel_alias_is_restored_from_the_full_catalog_name():
    from app.agents.precheck.spelling import known_names

    names = known_names("Mock OTA", [type("P", (), {"hotel_name": "Adempira İstanbul", "room_name": None})()])
    assert "Adem Pira, Nisan burada." != repair_known_names("Adem Pira, Nisan burada.", names)
    assert repair_known_names("Adem Pira, Nisan burada.", names) == "Adempira, Nisan burada."
