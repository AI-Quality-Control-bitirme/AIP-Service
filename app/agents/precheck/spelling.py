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
    distance = levenshtein(left, right)
    longest = max(len(left), len(right))
    if longest <= 4:
        return distance <= 1
    return distance <= 3 or (1 - distance / longest) >= 0.68


def known_names(company_name: str, products: Iterable[object]) -> tuple[str, ...]:
    names: list[str] = []
    values = [company_name]
    for product in products:
        values.append(getattr(product, "hotel_name", None))
        values.append(getattr(product, "room_name", None))
    for value in values:
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned and cleaned not in names:
                names.append(cleaned)
    return tuple(sorted(names, key=len, reverse=True))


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
        widths.add(len(name_tokens) + 1)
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


def merge_corrections(
    transcript: Transcript,
    proposed: Sequence[TranscriptCorrection],
    names: Sequence[str],
) -> tuple[TranscriptCorrection, ...]:
    proposed_text = {item.segment_id: item.text.strip() for item in proposed if item.text.strip()}
    corrections = []
    for segment in transcript.segments:
        original = segment.text
        local = repair_known_names(original, names)
        llm = repair_known_names(proposed_text.get(segment.segment_id, original), names)
        chosen = llm if _lost_count(original, llm) <= _lost_count(original, local) else local
        if chosen != original:
            corrections.append(TranscriptCorrection(
                segment_id=segment.segment_id, original=original, text=chosen,
            ))
    return tuple(corrections)
