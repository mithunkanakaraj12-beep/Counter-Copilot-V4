"""A deterministic, synthetic stand-in for a model adapter.

It is pattern matching over English text, written for synthetic fixtures. It is not a model,
its accuracy has not been measured and it must not be used on live mail. It follows the
same rules a model adapter will be held to:

* it only quotes text that is there; a quantity or unit that is not written is ``missing``;
* competing readings are ``ambiguous``; it never picks one;
* it knows nothing about any catalog.

Whatever it returns is validated and grounded by the contract's reference functions before
anything is stored on a draft.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.core.contract import lexicon, values
from app.core.contract import models as m
from app.extraction.base import ExtractionInput

MAX_LINES = m.Limits.MATERIAL_LINES

_NUM = r"(?:\d+-\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)"
_LENGTH_UNIT = r"(?:\s?(?:'|\"|′|″|”|’(?!s)|(?:ft\.?|feet|foot|inches|inch|in\.)(?![A-Za-z])))"
_SEPARATOR = r"\s?[xX×]\s?"
# A written dimension: two or more components, one component with a length unit, or a
# fraction ("7/16", "92-5/8").
DIMENSION = re.compile(
    rf"(?<![\w/.#-])(?:"
    rf"{_NUM}{_LENGTH_UNIT}?(?:{_SEPARATOR}{_NUM}{_LENGTH_UNIT}?)+"
    rf"|{_NUM}{_LENGTH_UNIT}"
    rf"|\d+-\d+/\d+|\d+/\d+(?!\s*(?:pallets?|boxes|box|bundles?|bags?|rolls?)\b)"
    rf")(?![0-9/])",
    re.IGNORECASE,
)

# Specific materials win over generic wording on the same line.
SPECIFIC_PRODUCTS = (
    "joist hangers", "joist hanger", "house wrap", "concrete mix", "drywall", "plywood",
    "OSB", "shingles", "insulation", "rebar", "screws", "nails", "studs", "stud",
    "joists", "joist", "posts", "post", "decking", "siding",
)
GENERIC_PRODUCTS = ("sheathing", "lumber", "boards", "board", "plates", "trim")


def _words(terms) -> re.Pattern:
    ordered = sorted(terms, key=len, reverse=True)
    body = "|".join(re.escape(t).replace(r"\ ", r"[ \t]+") for t in ordered)
    return re.compile(rf"(?<![\w-])(?:{body})(?![\w-])", re.IGNORECASE)


SPECIFIC = _words(SPECIFIC_PRODUCTS)
GENERIC = _words(GENERIC_PRODUCTS)
SPECIES = _words(
    (
        "southern yellow pine", "Douglas fir", "Doug fir", "hem-fir", "hem fir", "SYP",
        "SPF", "DF", "cedar", "redwood", "pine", "oak", "poplar",
    )
)
GRADE = re.compile(
    r"(?<![\w#])(?:#\s?[1-4](?![\w/])|No\.\s?[1-4](?![\w/])"
    r"|(?:standard|stud|construction|select|premium|prime)(?=[ \t]+grade\b))",
    re.IGNORECASE,
)
TREATMENT = _words(tuple(lexicon.TREATMENT_TERMS) + ("ground contact treated",))

# Contract spellings map to a unit; the rest are unit-like words that stay ambiguous.
UNKNOWN_UNITS = (
    "pcs", "pc", "ea", "each", "lf", "l.f.", "bf", "bd ft", "sf", "sq ft", "sqft",
    "squares", "bdl", "bndl", "lifts", "lift", "bunks", "bunk", "sticks", "stick",
    "packs", "pack", "cases", "case", "feet", "foot", "ft",
)
UNIT = _words(tuple(lexicon.UNIT_SPELLINGS) + UNKNOWN_UNITS)
_NEXT_UNIT = re.compile(r"[ \t]*" + UNIT.pattern, re.IGNORECASE)

_NUMBER_WORD = (
    "|".join(
        sorted(
            [*lexicon.NUMBER_UNITS, *lexicon.NUMBER_TEENS, *lexicon.NUMBER_TENS,
             *lexicon.NUMBER_SCALES],
            key=len,
            reverse=True,
        )
    )
)
_DIGITS = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
QUANTITY = re.compile(
    rf"(?P<range>(?<![\w/.#$-]){_DIGITS}\s?(?:-|–|—|\bto\b|\bor\b)\s?{_DIGITS}(?![\w/-]|\.\d))"
    rf"|(?P<fraction>(?<![\w/.#$-])(?:\d+[ -])?\d+/\d+(?![\w/-]))"
    rf"|(?P<digits>(?<![\w/.#$-]){_DIGITS}(?![/\d]|\.\d|-\w|:\d))"
    rf"|(?P<words>(?<![\w-])(?:{_NUMBER_WORD})(?:(?:[ \t-]+(?:and[ \t]+)?)(?:{_NUMBER_WORD}))*(?![\w-]))"
    rf"|(?P<vague>(?<![\w-])(?:a[ \t]+couple(?:[ \t]+of)?|a[ \t]+few|a[ \t]+dozen|couple(?:[ \t]+of)?"
    rf"|few|some|several|dozens?|doz)(?![\w-]))",
    re.IGNORECASE,
)

_WEEKDAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
DATE_TEXT = re.compile(
    rf"(?<![\w-])(?:(?:next|this)[ \t]+)?(?:{_WEEKDAY}|tomorrow)(?![\w-])", re.IGNORECASE
)
OTHER_DATE = re.compile(
    r"(?<![\w/])(?:\d{1,2}/\d{1,2}/\d{2,4}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[ \t]+\d{1,2}(?:st|nd|rd|th)?)"
    r"(?![\w/])"
    r"|(?<![\w:])\d{1,2}(?::\d{2})?[ \t]?(?:am|pm|a\.m\.|p\.m\.)(?!\w)"
    r"|(?<![\w:])\d{1,2}:\d{2}(?![\w:])",
    re.IGNORECASE,
)
PHONE = re.compile(r"(?<![\w])(?:\+?1[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[.-])?\d{3}[.-]\d{4}(?!\w)")
ADDRESS = re.compile(
    r"(?<![\w#])\d{1,6}(?:[ \t]+[A-Z][A-Za-z'.]{0,30}){1,4}?[ \t]+"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Dr|Boulevard|Blvd|Way|Court|Ct|Highway|Hwy)"
    r"(?![A-Za-z])"
)
JOB_REFERENCE = re.compile(
    r"(?<![\w])(?:job|PO|P\.O\.)[ \t]*(?:(?:number|no\.)[ \t]*)?(?:\#[ \t]*:?|:)[ \t]*"
    r"(?P<value>[A-Za-z0-9](?:[A-Za-z0-9-]{0,60}[A-Za-z0-9])?)",
    re.IGNORECASE,
)
FULFILLMENT = _words(tuple(lexicon.FULFILLMENT_PHRASES))
CORRECTION = _words(lexicon.CORRECTION_PHRASES)

REQUEST_CUE = _words(
    (
        "need", "needs", "needed", "quote", "order", "price", "pricing", "send", "bring",
        "looking for", "want", "get me", "can you get", "available", "availability", "stock",
    )
)
STATUS_CUE = re.compile(
    r"\b(?:any update|update on|status of|where (?:is|are)|did (?:you|my)|following up|"
    r"follow(?:ing)?[- ]up)\b",
    re.IGNORECASE,
)
THANKS_CUE = re.compile(r"\b(?:thank you|thanks)\b", re.IGNORECASE)
FOLLOW_UP_CUE = re.compile(
    r"\b(?:follow(?:ing)?[- ]up|any update|status of|add(?:ing)? to|change (?:my|the|our)|"
    r"(?:previous|earlier|last) order|my order|our order)\b",
    re.IGNORECASE,
)

# "2x4x8 x 50 pcs": the last number may be a count rather than a measurement.
_TRAILING_COUNT = re.compile(r"[ \t]+[xX×][ \t]+\d+$")
_BULLET = re.compile(r"[ \t]*(?:[-*•][ \t]+|\d{1,2}[.)][ \t]+)")
_SENTENCE_END = re.compile(
    r"(?<!\bNo)(?<!\bno\.)(?<!\bft)(?<!\bin)(?<!\bapprox)(?<!\bappx)(?<!\bmin)(?<!\bmax)"
    r"(?<!\bbd)(?<!\bsq)(?<!\bl\.f)(?<!\bP\.O)(?<!\bP)(?<!\ba\.m)(?<!\bp\.m)"
    r"[.!?;](?=[ \t]|$)"
)
_PIECE_BREAK = re.compile(r",(?=[ \t])|[ \t]+(?:and|plus|&)[ \t]+", re.IGNORECASE)

Span = tuple[int, int]


def _overlaps(span: Span, others: list[Span]) -> bool:
    return any(span[0] < end and start < span[1] for start, end in others)


@dataclass
class _Text:
    body: str

    def evidence(self, span: Span, role: str = "supports") -> dict:
        quote = self.body[span[0] : span[1]]
        occurrence, position = 0, self.body.find(quote)
        while 0 <= position < span[0]:
            occurrence += 1
            position = self.body.find(quote, position + 1)
        return {
            "source": "body_text",
            "quote": quote,
            "occurrence": occurrence,
            "role": role,
        }

    def find(self, pattern: re.Pattern, span: Span, avoid: list[Span] = ()) -> list[Span]:
        return [
            match.span()
            for match in pattern.finditer(self.body, *span)
            if not _overlaps(match.span(), list(avoid))
        ]


@dataclass(frozen=True)
class _Amount:
    kind: str  # digits, words, range, fraction or vague
    span: Span
    readings: tuple[str, ...]  # canonical decimals this wording states
    has_unit: bool  # a unit word follows directly


@dataclass
class _Segment:
    """One candidate material line and what was found in it."""

    span: Span
    dimensions: list[Span] = field(default_factory=list)
    products: list[Span] = field(default_factory=list)
    species: list[Span] = field(default_factory=list)
    grades: list[Span] = field(default_factory=list)
    treatments: list[Span] = field(default_factory=list)
    units: list[Span] = field(default_factory=list)
    amounts: list[_Amount] = field(default_factory=list)
    specific_product: bool = False
    unclear_dimension: bool = False

    @property
    def anchored(self) -> bool:
        return bool(self.dimensions or self.products)

    @property
    def is_line(self) -> bool:
        if any(a.has_unit for a in self.amounts) or self.dimensions or self.specific_product:
            return True
        return bool(self.products and self.amounts)


def _canonical(kind: str, text: str) -> tuple[str, ...]:
    try:
        if kind == "digits":
            return (values.canonical_decimal(values.parse_number(text)),)
        if kind == "words":
            words = [w for w in re.split(r"[ \t-]+", text.lower()) if w != "and"]
            number = values.words_to_int(words)
            return (str(number),) if number else ()
        if kind == "range":
            ends = re.findall(_DIGITS, text)
            return tuple(values.canonical_decimal(values.parse_number(e)) for e in ends)
    except (values.InexactValue, values.UnreadableValue):
        return ()
    return ()


class RulesExtractor:
    provider = "synthetic"
    model_version = "rules-1"
    prompt_version = "none"

    def extract(self, message: ExtractionInput) -> str:
        text = _Text(message.body_text)
        sentences = self._sentences(message.body_text, list(message.quoted_spans))
        reserved = {
            name: [s for sentence in sentences for s in text.find(pattern, sentence)]
            for name, pattern in (
                ("address", ADDRESS), ("date", OTHER_DATE), ("phone", PHONE),
                ("job", JOB_REFERENCE),
            )
        }
        avoid = [span for spans in reserved.values() for span in spans]
        lines: list[dict] = []
        segments: list[_Segment] = []
        for sentence in sentences:
            if len(lines) > MAX_LINES:
                break  # over the contract limit: the run is rejected, not truncated
            for segment in self._segments(text, sentence, avoid):
                if self._merge_correction(text, segment, segments, lines):
                    continue
                if not segment.is_line or self._only_mentions(text, sentence, segment):
                    continue
                segments.append(segment)
                lines.append(self._line(text, segment))
        classification = self._classify(message, text, sentences, lines)
        job, jobs_evidence = self._job_details(text, sentences)
        return json.dumps(
            {
                "schema_version": "0.1",
                "classification": classification,
                "lines": [] if classification == "non_request" else lines,
                "job_details": job,
                "multiple_jobs_evidence": jobs_evidence,
            },
            ensure_ascii=False,
        )

    # -- splitting ----------------------------------------------------------

    @staticmethod
    def _sentences(body: str, quoted: list[Span]) -> list[Span]:
        """New (unquoted) text, split into sentences. Stops at a signature delimiter."""
        found: list[Span] = []
        offset = 0
        for row in body.split("\n"):
            start, end = offset, offset + len(row)
            offset = end + 1
            if row in ("-- ", "--"):
                break
            if not row.strip() or _overlaps((start, end), quoted):
                continue
            bullet = _BULLET.match(body, start, end)
            if bullet:
                start = bullet.end()
            cuts = [match.span() for match in _SENTENCE_END.finditer(body, start, end)]
            for stop, resume in [*cuts, (end, end)]:
                left, right = start, stop
                while left < right and body[left] in " \t":
                    left += 1
                while right > left and body[right - 1] in " \t:":
                    right -= 1
                if right > left:
                    found.append((left, right))
                start = resume
        return found

    def _segments(self, text: _Text, sentence: Span, avoid: list[Span]) -> list[_Segment]:
        """Split a sentence into candidate lines at commas and 'and'.

        A new line starts only when the current one already names a material and an
        amount, and the next piece brings its own material or amount. A correction
        never starts a new line."""
        pieces: list[Span] = []
        start = sentence[0]
        for match in _PIECE_BREAK.finditer(text.body, *sentence):
            pieces.append((start, match.start()))
            start = match.end()
        pieces.append((start, sentence[1]))
        groups: list[Span] = []
        for piece in pieces:
            if not groups:
                groups.append(piece)
                continue
            current = self._read(text, groups[-1], avoid)
            following = self._read(text, piece, avoid)
            has_item = current.anchored or any(a.has_unit for a in current.amounts)
            starts_line = (
                has_item
                and (current.amounts or following.anchored and following.amounts)
                and (following.anchored or any(a.has_unit for a in following.amounts))
                and not text.find(CORRECTION, piece)
            )
            if starts_line:
                groups.append(piece)
            else:
                groups[-1] = (groups[-1][0], piece[1])
        trimmed = []
        for start, end in groups:
            while start < end and text.body[start] in " \t,":
                start += 1
            while end > start and text.body[end - 1] in " \t,":
                end -= 1
            if end > start:
                trimmed.append(self._read(text, (start, end), avoid))
        return trimmed

    @staticmethod
    def _read(text: _Text, span: Span, avoid: list[Span]) -> _Segment:
        segment = _Segment(span)
        segment.dimensions = text.find(DIMENSION, span, avoid)
        specific = text.find(SPECIFIC, span, avoid)
        # "stud grade" is a grade, "board feet" a unit.
        specific = [
            s for s in specific
            if not re.match(r"[ \t]+grade\b", text.body[s[1] : s[1] + 8], re.IGNORECASE)
        ]
        generic = [
            s for s in text.find(GENERIC, span, avoid)
            if not re.match(r"[ \t]+(?:feet|foot)\b", text.body[s[1] : s[1] + 8], re.IGNORECASE)
        ]
        segment.specific_product = bool(specific)
        segment.products = specific or generic
        segment.species = text.find(SPECIES, span, avoid)
        segment.grades = text.find(GRADE, span, avoid)
        segment.treatments = text.find(TREATMENT, span, avoid)
        taken = [*segment.dimensions, *segment.grades, *avoid]
        # "200 feet of 2x4": the length word is a unit, not part of a dimension.
        for start, end in list(segment.dimensions):
            written = text.body[start:end]
            amount = re.fullmatch(rf"({_DIGITS})\s?(?:feet|foot|ft\.?)", written, re.IGNORECASE)
            if amount and re.match(r"[ \t]+of\b", text.body[end : end + 4], re.IGNORECASE):
                segment.dimensions.remove((start, end))
                taken.remove((start, end))
        for match in QUANTITY.finditer(text.body, *span):
            if _overlaps(match.span(), taken):
                continue
            kind = match.lastgroup
            if kind == "digits" and re.match(r"[ \t]?%", text.body[match.end() :][:2]):
                continue
            after = re.compile(r"[ \t]*(?:more[ \t]+|additional[ \t]+)?").match(
                text.body, match.end()
            )
            unit = UNIT.match(text.body, after.end(), span[1])
            segment.amounts.append(
                _Amount(kind, match.span(), _canonical(kind, match.group()), bool(unit))
            )
        segment.units = text.find(UNIT, span, segment.dimensions)
        segment.unclear_dimension = any(
            _TRAILING_COUNT.search(text.body[start:end])
            and _NEXT_UNIT.match(text.body, end)
            for start, end in segment.dimensions
        )
        return segment

    @staticmethod
    def _only_mentions(text: _Text, sentence: Span, segment: _Segment) -> bool:
        """Status questions and thanks that name a material but state no amount."""
        if segment.amounts or segment.dimensions:
            return False
        written = text.body[sentence[0] : sentence[1]]
        return bool(STATUS_CUE.search(written) or THANKS_CUE.search(written))

    # -- one line -----------------------------------------------------------

    @staticmethod
    def _missing() -> dict:
        return {
            "state": "missing", "value": None, "candidates": [],
            "ambiguity_reason": None, "evidence": [],
        }

    @staticmethod
    def _extracted(value: str, evidence: list[dict]) -> dict:
        return {
            "state": "extracted", "value": value, "candidates": [],
            "ambiguity_reason": None, "evidence": evidence,
        }

    @staticmethod
    def _ambiguous(reason: str, evidence: list[dict], candidates=()) -> dict:
        distinct = list(dict.fromkeys(candidates))
        if len(distinct) > m.Limits.CANDIDATES:
            distinct = []
        return {
            "state": "ambiguous", "value": None, "candidates": distinct,
            "ambiguity_reason": reason,
            "evidence": evidence[: m.Limits.EVIDENCE_ITEMS],
        }

    def _text_field(self, text: _Text, spans: list[Span]) -> dict:
        if not spans:
            return self._missing()
        written = [text.body[s:e] for s, e in spans]
        evidence = [text.evidence(span) for span in spans]
        if len({w.casefold() for w in written}) == 1:
            return self._extracted(written[0], evidence[:1])
        return self._ambiguous("multiple_interpretations", evidence, written)

    def _quantity(self, text: _Text, segment: _Segment) -> dict:
        amounts = segment.amounts
        if segment.unclear_dimension:
            evidence = [text.evidence(s) for s in segment.dimensions]
            return self._ambiguous("multiple_interpretations", evidence)
        if not amounts:
            return self._missing()
        # Every amount on the line competes: none is dropped in favour of another.
        evidence = [text.evidence(a.span) for a in amounts]
        readings = [r for a in amounts for r in a.readings]
        complete = all(a.readings for a in amounts)
        if len(amounts) > 1:
            corrected = bool(text.find(CORRECTION, segment.span))
            if complete and not corrected and len(set(readings)) == 1:
                return self._extracted(readings[0], evidence)
            reason = "conflicting_statements" if corrected else "multiple_interpretations"
            return self._ambiguous(reason, evidence, readings if complete else ())
        amount = amounts[0]
        if amount.kind == "range":
            return self._ambiguous("range_given", evidence, amount.readings)
        if amount.kind == "vague":
            return self._ambiguous("number_word", evidence)
        if amount.kind == "fraction" or not amount.readings:
            return self._ambiguous("unreadable", evidence)
        # Hedged, relative and negated wording is downgraded by grounding.
        return self._extracted(amount.readings[0], evidence)

    def _unit(self, text: _Text, segment: _Segment) -> dict:
        if not segment.units:
            return self._missing()
        evidence, codes, unknown = [], [], False
        for start, end in segment.units:
            word = " ".join(text.body[start:end].lower().split())
            evidence.append(text.evidence((start, end)))
            if word in lexicon.UNIT_SPELLINGS:
                codes.append(lexicon.UNIT_SPELLINGS[word])
            else:
                unknown = True
        if unknown:
            reason = "conflicting_statements" if codes else "unrecognized_term"
            return self._ambiguous(reason, evidence, codes)
        if len(set(codes)) > 1:
            return self._ambiguous("conflicting_statements", evidence, codes)
        return self._extracted(codes[0], evidence[:1])

    def _dimensions(self, text: _Text, segment: _Segment) -> dict:
        spans = segment.dimensions
        if not spans:
            return self._missing()
        written = [text.body[s:e] for s, e in spans]
        evidence = [text.evidence(span) for span in spans]
        if segment.unclear_dimension:
            return self._ambiguous("multiple_interpretations", evidence)
        if len(set(written)) == 1:
            return self._extracted(written[0], evidence[:1])
        return self._ambiguous("separate_measurements", evidence)

    def _line(self, text: _Text, segment: _Segment) -> dict:
        return {
            "source_evidence": [text.evidence(segment.span)],
            "product": self._text_field(text, segment.products),
            "quantity": self._quantity(text, segment),
            "unit": self._unit(text, segment),
            "dimensions": self._dimensions(text, segment),
            "species": self._text_field(text, segment.species),
            "grade": self._text_field(text, segment.grades),
            "treatment": self._text_field(text, segment.treatments),
        }

    # -- corrections across sentences ---------------------------------------

    def _merge_correction(
        self, text: _Text, segment: _Segment, segments: list[_Segment], lines: list[dict]
    ) -> bool:
        """A later correction makes the earlier field ambiguous. It never replaces it.

        If the correction names a material that exactly one earlier line has, it is
        attached to that line. If it names none, every earlier amount it could be about
        becomes ambiguous. Otherwise it is left as its own line for grounding to flag."""
        if not lines or not segment.amounts or not text.find(CORRECTION, segment.span):
            return False

        def names(item: _Segment) -> set[str]:
            return {
                text.body[s:e].casefold() for s, e in (*item.products, *item.dimensions)
            }

        if segment.anchored:
            targets = [i for i, prior in enumerate(segments) if names(prior) & names(segment)]
            if len(targets) != 1:
                return False
        else:
            targets = list(range(len(lines)))
        newer = [a for a in segment.amounts if a.has_unit] or segment.amounts
        conflicting = [text.evidence(a.span, "conflicts") for a in newer]
        for index in targets:
            line = lines[index]
            before = line["quantity"]
            candidates: list[str] = []
            old = list(before["candidates"]) or ([before["value"]] if before["value"] else [])
            readings = [r for a in newer for r in a.readings]
            if len(targets) == 1 and old and all(a.readings for a in newer):
                candidates = [*old, *readings]
            evidence = [*before["evidence"], *conflicting]
            line["quantity"] = self._ambiguous("conflicting_statements", evidence, candidates)
            if len(targets) == 1:
                line["source_evidence"] = [
                    *line["source_evidence"], text.evidence(segment.span)
                ][: m.Limits.EVIDENCE_ITEMS]
                if segment.units:
                    self._correct_unit(text, line, segment)
        return True

    def _correct_unit(self, text: _Text, line: dict, segment: _Segment) -> None:
        later = self._unit(text, segment)
        before = line["unit"]
        if before["state"] == "extracted" and later.get("value") == before["value"]:
            return
        evidence = [*before["evidence"], *({**e, "role": "conflicts"} for e in later["evidence"])]
        if before["state"] == "missing":
            # The only unit stated is in the correction.
            line["unit"] = self._ambiguous("conflicting_statements", later["evidence"])
        else:
            line["unit"] = self._ambiguous("conflicting_statements", evidence)

    # -- whole message ------------------------------------------------------

    @staticmethod
    def _classify(message, text: _Text, sentences: list[Span], lines: list[dict]) -> str:
        written = "\n".join(text.body[s:e] for s, e in sentences)
        follow_up = bool(FOLLOW_UP_CUE.search(written))
        if lines:
            return "follow_up" if follow_up and message.is_reply else "material_request"
        if not written:
            return "uncertain"
        if follow_up or message.is_reply:
            return "follow_up"
        # Anything that might be asking for material stays visible for an employee.
        if REQUEST_CUE.search(written) or re.search(r"\d", PHONE.sub("", written)):
            return "uncertain"
        return "non_request"

    def _job_details(self, text: _Text, sentences: list[Span]) -> tuple[dict, list[dict]]:
        def spans(pattern: re.Pattern) -> list[Span]:
            return [s for sentence in sentences for s in text.find(pattern, sentence)]

        job = {name: self._missing() for name in m.JOB_FIELDS}
        found = spans(FULFILLMENT)
        if found:
            kinds = [
                lexicon.FULFILLMENT_PHRASES[" ".join(text.body[s:e].lower().split())]
                for s, e in found
            ]
            evidence = [text.evidence(span) for span in found][: m.Limits.EVIDENCE_ITEMS]
            if len(set(kinds)) == 1:
                job["fulfillment_method"] = self._extracted(kinds[0], evidence[:1])
            else:
                job["fulfillment_method"] = self._ambiguous(
                    "conflicting_statements", evidence, kinds
                )
        job["requested_date_text"] = self._text_field(text, spans(DATE_TEXT))
        job["delivery_address"] = self._text_field(text, spans(ADDRESS))
        references = [
            match.span("value")
            for sentence in sentences
            for match in JOB_REFERENCE.finditer(text.body, *sentence)
        ]
        job["job_reference"] = self._text_field(text, references)
        distinct = {text.body[s:e].casefold(): (s, e) for s, e in references}
        several = list(distinct.values()) if len(distinct) > 1 else []
        return job, [text.evidence(span) for span in several][: m.Limits.EVIDENCE_ITEMS]
