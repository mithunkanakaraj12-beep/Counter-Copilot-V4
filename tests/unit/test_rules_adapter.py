"""The rules adapter plus contract grounding: what is claimed, and what is refused.

The 30-message check uses the synthetic benchmark as a safety net. The adapter was
adjusted against these messages, so passing is not an accuracy or model evaluation.
"""

import json
import uuid
from collections import Counter

import pytest

from app.core.contract import CONTRACT_DIR, email_derivation, grounding
from app.extraction.base import ExtractionInput
from app.extraction.rules import RulesExtractor
from tests.support import mail

TRUTH = json.loads((CONTRACT_DIR / "benchmark" / "ground_truth.json").read_text("utf-8"))


def ground(raw: bytes):
    parsed = email_derivation.derive_email(raw)
    assert parsed.parse_status == "parsed"
    source = grounding.Source.from_parsed(uuid.UUID(int=1), parsed)
    thread = parsed.thread
    output = RulesExtractor().extract(
        ExtractionInput(
            source.subject,
            source.body_text,
            source.quoted_spans,
            bool(thread.in_reply_to or thread.references),
        )
    )
    return grounding.ground_proposal(source, output, uuid.UUID(int=2))


def read(body: str):
    return ground(mail(body))


def fields(result, name: str) -> list[tuple]:
    return [(getattr(x, name).state, getattr(x, name).value) for x in result.lines]


@pytest.mark.parametrize("case", TRUTH["cases"], ids=lambda c: f"TC-{int(c['id']):03d}")
def test_benchmark_message_gains_no_unsupported_quantity_or_unit(case):
    path = CONTRACT_DIR / "benchmark" / "cases" / f"TC-{int(case['id']):03d}" / "input.eml"
    result = ground(path.read_bytes())  # no StructuralRejection
    assert len(result.lines) == len(case["lines"])
    for name in ("quantity", "unit"):
        got = Counter(
            str(getattr(x, name).value)
            for x in result.lines
            if getattr(x, name).state == "extracted"
        )
        allowed = Counter(
            str(x[name]["value"]) for x in case["lines"] if x[name]["state"] == "extracted"
        )
        assert not got - allowed, name


@pytest.mark.parametrize(
    "body",
    [
        "Need 2x4x8 studs.",
        "Please quote OSB sheathing.",
        "Send plywood to 4410 Elm Street, call 555-014-2200.",
        "Need drywall for job #4471 on 11/30/2026.",
    ],
)
def test_an_unstated_quantity_is_never_filled_in(body):
    assert all(state != "extracted" for state, _ in fields(read(body), "quantity"))


@pytest.mark.parametrize("body", ["Need 40 2x4x8 treated.", "Send 12 OSB."])
def test_an_unstated_unit_stays_missing(body):
    assert fields(read(body), "unit") == [("missing", None)]


@pytest.mark.parametrize(
    "body",
    [
        "Need a few sheets of OSB.",
        "Need 20-30 sheets of OSB.",
        "Need 20 or 30 sheets of OSB.",
        "Need 20 sheets of OSB. Actually make the OSB 24 sheets.",
        "Need 20 sheets of OSB, maybe 24 sheets.",
        "Send 40 bags portland and 100 1/2x10 anchor bolts.",
    ],
)
def test_competing_or_vague_amounts_are_left_to_the_employee(body):
    result = read(body)
    assert result.lines
    for line in result.lines:
        quantity = line.quantity
        if quantity.state == "extracted":
            assert str(quantity.value) in ("40", "100")  # separate lines, separate amounts
        else:
            assert quantity.value is None


def test_two_amounts_on_one_message_stay_on_their_own_lines():
    result = read("Send 40 bags portland and 100 1/2x10 anchor bolts.")
    assert [str(v) for _, v in fields(result, "quantity")] == ["40", "100"]


@pytest.mark.parametrize(
    "body",
    [
        "Thanks!\n> Need 50 sheets of OSB.",
        "Thanks!\n-- \nWe sell 50 sheets of OSB.",
    ],
)
def test_quoted_text_and_signatures_add_no_lines(body):
    assert read(body).lines == []


@pytest.mark.parametrize(
    ("body", "classification"),
    [
        ("Need 5 sheets of OSB.", "material_request"),
        ("Thanks for the great service last week!", "non_request"),
        ("Any update on my order?", "follow_up"),
        ("What would 3 of those cost?", "uncertain"),
    ],
)
def test_classification(body, classification):
    assert read(body).classification == classification


@pytest.mark.parametrize(
    "text", ["Job #: BH-12", "Job # BH-12", "Job: BH-12", "PO number: BH-12"]
)
def test_job_reference_spellings(text):
    result = read(f"Need 5 sheets of OSB.\n{text}")
    assert result.job_details.job_reference.value == "BH-12"


@pytest.mark.parametrize(
    "body", ["2x6x12 SYP No. 2\n- 20 sheets 7/16 OSB", "OSB 7/16 - 30 sheets"]
)
def test_known_limitation_a_dash_after_a_number_reads_as_a_range(body):
    """Behaviour of the frozen grounding rules, pinned so that a change is noticed. It errs
    towards review: the field is ambiguous, never resolved."""
    quantity = read(body).lines[-1].quantity
    assert (quantity.state, quantity.ambiguity_reason) == ("ambiguous", "range_given")
    assert quantity.value is None


def test_known_limitation_a_reference_joined_to_its_hash_is_not_accepted():
    """Frozen grounding does not read ``BH-12`` as a whole token inside ``#BH-12``."""
    reference = read("Need 5 sheets of OSB.\nJob #BH-12").job_details.job_reference
    assert (reference.state, reference.value) == ("ambiguous", None)
    assert reference.ambiguity_reason == "unsupported_by_source"
