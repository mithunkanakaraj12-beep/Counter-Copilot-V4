"""The bounded parser process and the catalog retrieval rule."""

import sys

import pytest

from app.core.contract import models as m
from app.db.database import Database
from app.services import catalog, matching, parsing
from tests.support import FIXTURES, YARD_A, Api, fixture, lines_of, mail


@pytest.mark.parametrize("name", sorted(p.name for p in FIXTURES.glob("*.eml")))
def test_isolated_and_inline_parsing_agree(name):
    raw = fixture(name)
    assert parsing.parse_isolated(raw) == parsing.parse_inline(raw)


def test_the_isolated_parser_reports_a_limit():
    with pytest.raises(parsing.LimitExceeded) as found:
        parsing.parse_isolated(mail("x\n" * (m.Limits.EMAIL_BODY_LINES + 1)))
    assert found.value.limit == "body_lines"


def test_a_parser_over_time_is_stopped():
    sleeper = (sys.executable, "-c", "import time; time.sleep(30)")
    with pytest.raises(parsing.LimitExceeded) as found:
        parsing.parse_isolated(b"", timeout=0.5, command=sleeper)
    assert found.value.limit == "parse_seconds"


def test_a_dead_parser_is_never_a_result():
    with pytest.raises(parsing.ParserCrashed):
        parsing.parse_isolated(b"", command=(sys.executable, "-c", "raise SystemExit(3)"))


def test_the_default_server_path_uses_the_isolated_parser(tmp_path):
    api = Api(tmp_path, isolate_parser=True)
    assert api.app.state.intake.parser is parsing.parse_isolated
    api.deliver("normal.eml")
    assert api.count("requests") == 1


def test_candidates_are_ranked_without_gaps_and_never_selected(api, tmp_path):
    cid = api.deliver(mail("Need 4 pieces 2x6x12 SYP #2."))["communication_id"]
    (stored,) = lines_of(api.draft(cid))
    line = m.MaterialLine.model_validate(stored, strict=False)
    with api.database.read() as db:
        version, skus = catalog.load(db, YARD_A)
    twin = skus[0]
    for sku in skus:
        if sku.code == "SYP-2X6-12-N2":
            twin = sku
    other = twin.model_copy(update={"code": "A-OTHER-GRADE", "grade": "#3"})
    result = matching.match_result(line, version, [other, twin])
    assert result.status == "multiple_candidates" and result.selection is None
    assert [(c.rank, c.sku.code) for c in result.candidates] == [
        (1, "SYP-2X6-12-N2"),
        (2, "A-OTHER-GRADE"),
    ]
    inactive = twin.model_copy(update={"active": False})
    assert matching.match_result(line, version, [inactive]).status == "no_candidate"
    many = [twin.model_copy(update={"code": f"C-{i:02d}"}) for i in range(15)]
    assert len(matching.candidates(line, many)) == m.Limits.CANDIDATES


def test_seeding_twice_overwrites_nothing(tmp_path):
    database = Database(tmp_path / "seed.sqlite3")
    database.initialize()
    database.seed_synthetic_catalog()
    with database.write() as db:
        db.execute("UPDATE yards SET name = 'Renamed (Synthetic)'")
    database.initialize()
    database.seed_synthetic_catalog()
    with database.read() as db:
        names = [r["name"] for r in db.execute("SELECT name FROM yards")]
    assert set(names) == {"Renamed (Synthetic)"}
