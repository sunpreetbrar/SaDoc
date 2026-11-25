"""Word-error-rate calculation for the optional STT behaviour check.

The canary never compares raw transcripts for exact equality. When a project
provides a short, non-sensitive reference transcript it gets a WER metric
instead; the transcript itself is not written to the baseline or report.
"""

from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"\w+", re.UNICODE)
ROMANIZED_HINDI_NORMALIZATION = "romanized_hindi_v1"


def normalize_words(text: str) -> list[str]:
    """Return comparable word tokens.

    Normalisation is intentionally conservative: Unicode NFKC, case folding
    and whitespace/punctuation splitting. It does not attempt language-specific
    transliteration or number expansion.
    """

    if not text:
        return []
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return _WORD.findall(normalized)


def normalize_romanized_hindi_token(token: str) -> str:
    """Apply the documented, opt-in Romanised-Hindi spelling rules.

    Repeated ``oo``/``uu`` vowels collapse to ``u`` and an optional terminal
    ``n`` after ``ai``, ``o`` or ``u`` is removed. This covers spellings such
    as ``hoon``/``hun``/``hu``, ``main``/``mai`` and ``mitron``/``mitro``.
    It does not perform synonym replacement, transliteration, or phonetic
    guessing.
    """

    normalized = token
    while "oo" in normalized or "uu" in normalized:
        normalized = normalized.replace("oo", "u").replace("uu", "u")
    if re.search(r"(?:ai|o|u)n$", normalized):
        normalized = normalized[:-1]
    return normalized


def normalize_romanized_hindi_words(text: str) -> list[str]:
    return [
        normalize_romanized_hindi_token(token)
        for token in normalize_words(text)
    ]


def _edit_distance(
    reference: list[str], hypothesis: list[str]
) -> tuple[int, int, int, int, list[dict[str, str | None]]]:
    rows = len(reference) + 1
    columns = len(hypothesis) + 1
    distance = [[0] * columns for _ in range(rows)]
    for row in range(1, rows):
        distance[row][0] = row
    for column in range(1, columns):
        distance[0][column] = column

    for row, ref_word in enumerate(reference, start=1):
        for column, hyp_word in enumerate(hypothesis, start=1):
            distance[row][column] = min(
                distance[row - 1][column] + 1,
                distance[row][column - 1] + 1,
                distance[row - 1][column - 1]
                + (0 if ref_word == hyp_word else 1),
            )

    substitutions = deletions = insertions = 0
    alignment: list[dict[str, str | None]] = []
    row = len(reference)
    column = len(hypothesis)
    while row or column:
        if (
            row
            and column
            and distance[row][column]
            == distance[row - 1][column - 1]
            + (0 if reference[row - 1] == hypothesis[column - 1] else 1)
        ):
            ref_word = reference[row - 1]
            hyp_word = hypothesis[column - 1]
            operation = "match" if ref_word == hyp_word else "substitution"
            if operation == "substitution":
                substitutions += 1
            alignment.append(
                {
                    "operation": operation,
                    "reference": ref_word,
                    "hypothesis": hyp_word,
                }
            )
            row -= 1
            column -= 1
        elif row and distance[row][column] == distance[row - 1][column] + 1:
            deletions += 1
            alignment.append(
                {
                    "operation": "deletion",
                    "reference": reference[row - 1],
                    "hypothesis": None,
                }
            )
            row -= 1
        else:
            insertions += 1
            alignment.append(
                {
                    "operation": "insertion",
                    "reference": None,
                    "hypothesis": hypothesis[column - 1],
                }
            )
            column -= 1

    alignment.reverse()
    return substitutions, deletions, insertions, distance[-1][-1], alignment


def word_error_analysis(
    reference: str,
    hypothesis: str,
    *,
    normalized: bool = False,
) -> dict[str, object]:
    """Return WER, operation counts, and a deterministic word alignment."""

    tokenizer = (
        normalize_romanized_hindi_words if normalized else normalize_words
    )
    reference_words = tokenizer(reference)
    hypothesis_words = tokenizer(hypothesis)
    substitutions, deletions, insertions, distance, alignment = _edit_distance(
        reference_words, hypothesis_words
    )
    return {
        "wer": (
            distance / len(reference_words)
            if reference_words
            else 0.0
        ),
        "substitutions": substitutions,
        "insertions": insertions,
        "deletions": deletions,
        "alignment": alignment,
    }


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Return ``(substitutions + deletions + insertions) / reference words``.

    The value can exceed ``1.0`` when the hypothesis contains many insertions;
    it is deliberately not clamped so callers can see how far off a result is.
    An empty reference has no denominator, so it returns ``0.0``.
    """

    return float(word_error_analysis(reference, hypothesis)["wer"])
