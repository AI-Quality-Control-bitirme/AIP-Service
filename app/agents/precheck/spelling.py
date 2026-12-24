"""Correct likely STT misspellings of company, hotel and room names.

The LLM may propose a full corrected segment. A second pass then replaces close
matches of the known catalog names, so a greeting such as "Adem Pira" becomes
"Adempira" even when the model leaves the transcript unchanged.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from app.agents.precheck.schema import TranscriptCorrection
from app.agents.transcript import Transcript

_FOLD = str.maketrans({
    "ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "I": "i", "İ": "i",
    "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u", "Ü": "u",
    "â": "a", "î": "i", "û": "u",
})
_TOKEN = re.compile(r"[0-9A-Za-zÇĞİÖŞÜçğıöşüÂÎÛâîû]+")


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_FOLD).casefold()


def compact(text: str) -> str:
    return "".join(ch for ch in fold(text) if ch.isalnum())


def levenshtein(left: str, right: str) -> int:
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(current[j - 1] + 1, previous[j] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def close_enough(heard: str, name: str) -> bool:
    left, right = compact(heard), compact(name)
    if not left or not right:
        return False
    if left == right:
        return True
    if left[0] != right[0] or abs(len(left) - len(right)) > 2:
        return False
    if len(right) <= 4:  # one letter makes another word: "eee" is not "Ege"
        return False
    distance = levenshtein(left, right)
    longest = max(len(left), len(right))
    if longest <= 8:
        return distance <= 1
    return distance <= 3 or (1 - distance / longest) >= 0.68


_CASE_ENDING = re.compile(
    r"(?:'[ndt][aeıiuü]|n[ıiuü]|y[ıiuü]|[dt][ae])$",
    re.IGNORECASE,
)


def known_names(
    company_name: str,
    products: Iterable[object],
    extra: Iterable[str] = (),
) -> tuple[str, ...]:
    names: list[str] = []
    values = [company_name, *extra]
    for product in products:
        values.append(getattr(product, "hotel_name", None))
        values.append(getattr(product, "room_name", None))
    for value in values:
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned and cleaned not in names:
                names.append(cleaned)
    return tuple(sorted(names, key=len, reverse=True))


def with_aliases(names: Sequence[str]) -> tuple[str, ...]:
    expanded: list[str] = []
    for name in names:
        cleaned = name.strip()
        if cleaned and cleaned not in expanded:
            expanded.append(cleaned)
        tokens = _TOKEN.findall(cleaned)
        if len(tokens) > 1 and len(compact(tokens[0])) >= 6 and tokens[0] not in expanded:
            expanded.append(tokens[0])
    return tuple(sorted(expanded, key=len, reverse=True))


_HOTEL_MARKERS = frozenset({"termal", "thermal", "otel", "hotel", "resort", "spa"})
_NON_LATIN = re.compile(r"[^\W\d_A-Za-z\u00C0-\u024F]")


def catalog_hotel_names(*groups: Iterable[object]) -> tuple[str, ...]:
    """Hotel names from catalog rows and uploaded product payloads. Room names stay out."""
    names: list[str] = []
    for group in groups:
        for item in group:
            value = item.get("hotel_name") if isinstance(item, dict) else getattr(item, "hotel_name", None)
            if isinstance(value, str):
                cleaned = value.strip()
                if cleaned and cleaned not in names:
                    names.append(cleaned)
    return tuple(names)


def _looks_like_hotel_greeting(text: str) -> bool:
    tokens = _tokens(text)
    if not tokens or len(text) > 90:
        return False
    return any(fold(token) in _HOTEL_MARKERS or fold(token) == "cafe" for token in tokens[:5])


def _hotels_for_markers(text: str, hotel_names: Sequence[str]) -> tuple[str, ...]:
    folded = fold(text)
    markers = [marker for marker in _HOTEL_MARKERS if marker in folded]
    if not markers:
        return ()
    hits: list[str] = []
    for name in hotel_names:
        folded_name = fold(name)
        if any(
            marker in folded_name or (marker == "thermal" and "termal" in folded_name)
            for marker in markers
        ):
            hits.append(name)
    return tuple(hits)


def restore_garbled_hotel(text: str, hotel_names: Sequence[str], proposed: str = "") -> str:
    """Replace a garbled hotel name with the one catalog hotel its words identify.

    "Tatрезерв Thermal & Cafe, Fevziye." becomes "Hattuşa Termal, Fevziye." when
    Hattuşa Termal is the only catalog hotel that contains Termal. A different
    uploaded product does not override that.

    A hotel word alone proves nothing: "Maalesef termal otelimiz dolu" is an
    ordinary sentence. The replaced words must start with a word that has a
    non-Latin letter, or `proposed` (the LLM's text) must make this same
    replacement. Words before a comma or a full stop are never replaced.
    """
    if not hotel_names or not _looks_like_hotel_greeting(text):
        return text
    if any(compact(name) and compact(name) in compact(text) for name in hotel_names):
        return text
    hits = _hotels_for_markers(text, hotel_names)
    if len(hits) != 1:
        return text
    tokens = list(_TOKEN.finditer(text))
    end_index = None
    for index, token in enumerate(tokens[:5]):
        folded = fold(token.group())
        if folded in _HOTEL_MARKERS or folded == "cafe":
            end_index = index
    if end_index is None:
        return text
    if end_index + 1 < len(tokens) and fold(tokens[end_index + 1].group()) == "cafe":
        end_index += 1
    end = tokens[end_index].end()
    for word in re.finditer(r"\w+", text[:tokens[end_index].start()]):
        if re.search(r"[,.;:!?]", text[word.start():end]):
            continue
        restored = text[:word.start()] + hits[0] + text[end:]
        if _NON_LATIN.search(word.group()) or _tokens(restored) == _tokens(proposed):
            return restored
    return text


def names_from_product(data: dict | None) -> tuple[str, ...]:
    """Proper names only. The view and the rate plan are ordinary words ("iadesi" is not "İadesiz")."""
    if not data:
        return ()
    names: list[str] = []
    for key in ("hotel_name", "room_name", "region"):
        value = data.get(key)
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned and cleaned not in names:
                names.append(cleaned)
    return tuple(names)


def apply_corrections(transcript: Transcript, corrections: Sequence[TranscriptCorrection]) -> Transcript:
    by_id = {item.segment_id: item.text.strip() for item in corrections if item.text.strip()}
    if not by_id:
        return transcript
    segments = tuple(
        segment.model_copy(update={"text": by_id[segment.segment_id]})
        if segment.segment_id in by_id else segment
        for segment in transcript.segments
    )
    return Transcript(call_id=transcript.call_id, segments=segments)


def repair_known_names(text: str, names: Sequence[str]) -> str:
    names = with_aliases(names)
    tokens = list(_TOKEN.finditer(text))
    if not tokens or not names:
        return text
    used = [False] * len(tokens)
    replacements: list[tuple[int, int, str]] = []
    for name in names:
        name_tokens = _TOKEN.findall(name)
        if not name_tokens:
            continue
        widths = {len(name_tokens)}
        if len(name_tokens) > 1:
            widths.add(len(name_tokens) - 1)
        else:
            widths.add(2)
        for width in sorted(width for width in widths if width >= 1):
            for index in range(len(tokens) - width + 1):
                if any(used[index:index + width]):
                    continue
                start, end = tokens[index].start(), tokens[index + width - 1].end()
                heard = text[start:end]
                if compact(heard) == compact(name):
                    if heard != name:
                        replacements.append((start, end, name))
                    for offset in range(width):
                        used[index + offset] = True
                    continue
                if width == 1 and len(name_tokens) > 1:
                    continue
                if len(name_tokens) == 1 and width == 2:
                    left, right = tokens[index].group(), tokens[index + 1].group()
                    if len(compact(left)) <= 3 or len(compact(right)) <= 3:
                        continue
                if close_enough(heard, name) and compact(heard) != compact(name):
                    replacements.append((start, end, name))
                    for offset in range(width):
                        used[index + offset] = True
    if not replacements:
        return text
    repaired = text
    for start, end, name in sorted(replacements, reverse=True):
        repaired = repaired[:start] + name + repaired[end:]
    return repaired


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _phrase_kept(phrase: str, corrected: str) -> bool:
    folded = fold(phrase)
    compact_phrase = compact(phrase)
    others = _tokens(corrected)
    if any(fold(item) == folded or compact(item) == compact_phrase for item in others):
        return True
    if any(close_enough(phrase, item) for item in others):
        return True
    for width in range(2, min(4, len(others)) + 1):
        for index in range(len(others) - width + 1):
            window = " ".join(others[index:index + width])
            if compact(window) == compact_phrase or close_enough(phrase, window):
                return True
    return False


def _lost_count(original: str, corrected: str) -> int:
    tokens = _tokens(original)
    lost = 0
    index = 0
    while index < len(tokens):
        kept_width = 0
        for width in range(min(3, len(tokens) - index), 0, -1):
            if _phrase_kept(" ".join(tokens[index:index + width]), corrected):
                kept_width = width
                break
        if kept_width:
            index += kept_width
        else:
            lost += 1
            index += 1
    return lost


def _stem(token: str) -> str:
    folded = fold(token)
    previous = None
    while previous != folded:
        previous = folded
        folded = _CASE_ENDING.sub("", folded)
    return folded


def _content_stems(text: str) -> list[str]:
    return [stem for token in _tokens(text) if (stem := _stem(token))]


def _suffix_only_change(original: str, corrected: str) -> bool:
    return original != corrected and _content_stems(original) == _content_stems(corrected)


def _mentions_known_name(text: str, names: Sequence[str]) -> bool:
    compact_text = compact(text)
    tokens = _tokens(text)
    for name in names:
        if compact(name) and compact(name) in compact_text:
            return True
        name_tokens = _tokens(name)
        widths = {max(1, len(name_tokens) - 1), len(name_tokens), len(name_tokens) + 1}
        for width in widths:
            for index in range(len(tokens) - width + 1):
                if close_enough(" ".join(tokens[index:index + width]), name):
                    return True
    return False


def _restored_catalog_name(original: str, corrected: str, names: Sequence[str]) -> bool:
    original_compact = compact(original)
    corrected_compact = compact(corrected)
    for name in names:
        name_compact = compact(name)
        if (
            name_compact
            and name_compact in corrected_compact
            and name_compact not in original_compact
            and _mentions_known_name(original, (name,))
        ):
            return True
    return False


def _keeps_catalog_spelling(original: str, corrected: str, names: Sequence[str]) -> bool:
    if corrected == original or _suffix_only_change(original, corrected):
        return False
    if _restored_catalog_name(original, corrected, names):
        return True
    repaired = repair_known_names(original, names)
    return corrected == repaired and repaired != original


def merge_corrections(
    transcript: Transcript,
    proposed: Sequence[TranscriptCorrection],
    names: Sequence[str],
    skip_ids: Iterable[str] = (),
    hotel_names: Sequence[str] = (),
) -> tuple[TranscriptCorrection, ...]:
    names = with_aliases(names)
    hotels = tuple(hotel_names)
    skipped = set(skip_ids)
    proposed_text = {item.segment_id: item.text.strip() for item in proposed if item.text.strip()}
    corrections = []
    for segment in transcript.segments:
        if segment.segment_id in skipped:
            continue
        original = segment.text
        local = repair_known_names(original, names)
        llm = repair_known_names(proposed_text.get(segment.segment_id, original), names)
        restored = local
        if segment.speaker == "representative":
            restored = restore_garbled_hotel(local, hotels, proposed=llm)
        if restored != local:
            chosen = restored
        else:
            chosen = llm if _lost_count(original, llm) <= _lost_count(original, local) else local
            if not _keeps_catalog_spelling(original, chosen, names):
                chosen = local if _keeps_catalog_spelling(original, local, names) else original
        if chosen != original:
            corrections.append(TranscriptCorrection(
                segment_id=segment.segment_id, original=original, text=chosen,
            ))
    return tuple(corrections)
