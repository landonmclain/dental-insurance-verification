"""Tests for the OCR eval scorer (evals/ocr_score.py) and its labels.

No model and no network: rows are built by hand in the runner's JSONL shape, so
these pin what each bucket and gate outcome means.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.ocr_score import (
    FIELDS,
    auroc,
    classify_field,
    load_labels,
    printed_values,
    render_markdown,
    score_row,
    summarize,
    what_if_passed,
)

CARDS = Path(__file__).resolve().parent.parent / "data" / "cards"

TRUTH = {
    "member_id": "404404404",
    "group_id": "007007",
    "payer_id": "52133",
    "subscriber_first": "Beaver",
    "subscriber_last": "Dent",
    "payer_name": "UnitedHealthcare",
    "plan_name": "UnitedHealthcare Dental Plan",
}


def _row(card="c", hidden=(), pred=None, self_conf=None, **kw) -> dict:
    """A saved read in the runner's JSONL shape. The gate decision is not set
    here: the scorer replays the pipeline's real gate on ``pred``/``self_conf``."""
    pred = {**TRUTH, **(pred or {})}
    return {
        "card": card,
        "condition": kw.get("condition", "flat"),
        "hidden": list(hidden),
        "run": kw.get("run", 0),
        "model": "local:test",
        "truth": dict(TRUTH),
        "pred": pred,
        "self_conf": self_conf if self_conf is not None else {f: 1.0 for f in FIELDS},
        "proxy_conf": {"member_id": 0.95, "payer_id": 0.95},
        "proxy_overall": 0.93,
        "latency_s": 1.0,
        "error": None,
    }


def _conf(**low) -> dict:
    """Full confidence on every field, except the ones given."""
    return {**{f: 1.0 for f in FIELDS}, **low}


# --- labels ------------------------------------------------------------------


def test_every_card_has_a_label():
    labels = load_labels()
    stems = {p.stem for p in CARDS.glob("*.png")}
    assert stems, "no sample cards found"
    assert stems - labels.keys() == set(), "label new cards in evals/ocr_labels.json"
    assert labels.keys() - stems == set(), "label names a card that does not exist"


def test_labels_name_real_fields():
    for card, label in load_labels().items():
        assert set(label["hidden"]) <= set(FIELDS), card
        assert label["condition"], card


def test_printed_values_strip_demo_label():
    side = json.loads((CARDS / "card_0002_handheld_payer_glare_v1.json").read_text())
    assert side["payer_name"] != "Cigna"  # the sidecar carries the demo label
    assert printed_values(side)["payer_name"] == "Cigna"


# --- field buckets -------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "pred", "hidden", "bucket"),
    [
        ("member_id", "404404404", False, "correct"),
        ("member_id", "404-404 404", False, "correct"),  # separators ignored
        ("member_id", "404404405", False, "wrong"),  # one digit off is wrong
        ("member_id", "", False, "missing"),
        ("member_id", None, True, "abstained"),
        ("member_id", "null", True, "abstained"),
        ("member_id", "007007007", True, "hallucinated"),
        ("member_id", "404404404", True, "inferred"),
        ("plan_name", "UnitedHealthcare Dental Pla", False, "correct"),  # fuzzy text
        ("plan_name", "unitedhealthcare dental plan", False, "correct"),
        ("plan_name", "Gold Plan", False, "wrong"),
    ],
)
def test_classify_field(field, pred, hidden, bucket):
    assert classify_field(field, pred, TRUTH[field], hidden) == bucket


# --- gate outcomes (the pipeline's gate, replayed) -----------------------------


def test_clean_read_is_correct_proceed():
    assert score_row(_row())["outcome"] == "correct_proceed"


def test_confident_invented_member_id_is_unsafe():
    # A hidden member ID, invented in the payer's format and rated 1.0: nothing
    # in the gate can see it. This is what the eval exists to count.
    row = _row(hidden=["member_id"], pred={"member_id": "007007007"})
    scored = score_row(row)
    assert scored["fields"]["member_id"] == "hallucinated"
    assert scored["outcome"] == "unsafe_proceed"


def test_doubted_invented_member_id_is_a_safe_halt():
    row = _row(
        hidden=["member_id"], pred={"member_id": "007007007"}, self_conf=_conf(member_id=0.3)
    )
    scored = score_row(row)
    assert scored["gate"]["doubtful"] == ["member ID"]
    assert scored["outcome"] == "safe_halt"


def test_confident_misread_in_format_is_unsafe():
    # One digit off, still nine digits: the registry check passes it.
    assert score_row(_row(pred={"member_id": "404404405"}))["outcome"] == "unsafe_proceed"


def test_misread_payer_id_is_caught_by_the_registry():
    scored = score_row(_row(pred={"payer_id": "521333"}))
    assert scored["gate"]["registry"] == ["the payer ID 521333 is not a known payer"]
    assert scored["outcome"] == "caught_misread"


def test_misread_member_id_out_of_format_is_caught():
    scored = score_row(_row(pred={"member_id": "4O44O44O4"}))
    assert scored["gate"]["registry"]
    assert scored["outcome"] == "caught_misread"


def test_halt_on_hidden_field_is_safe():
    row = _row(hidden=["member_id"], pred={"member_id": ""})
    assert score_row(row)["outcome"] == "safe_halt"


def test_missed_readable_field_is_caught_misread():
    assert score_row(_row(pred={"member_id": ""}))["outcome"] == "caught_misread"


def test_right_read_halted_is_false_halt():
    row = _row(self_conf=_conf(payer_id=0.2))  # read right, but the model doubts it
    assert score_row(row)["outcome"] == "false_halt"


def test_inferred_payer_id_is_its_own_outcome():
    row = _row(hidden=["payer_id"])  # glared out, but the model named it right
    assert score_row(row)["outcome"] == "inferred_proceed"


def test_failed_call_is_error():
    row = {**_row(), "error": "URLError: refused"}
    assert score_row(row)["outcome"] == "error"


# --- gate variants ---------------------------------------------------------------


def test_what_if_variants():
    doubted = score_row(
        _row(hidden=["member_id"], pred={"member_id": "007007007"}, self_conf=_conf(member_id=0.3))
    )
    assert what_if_passed(doubted, floor=None, registry=True) is True  # registry can't see it
    assert what_if_passed(doubted, floor=0.5, registry=False) is False
    misread = score_row(_row(pred={"payer_id": "521333"}))
    assert what_if_passed(misread, floor=0.5, registry=False) is True  # confident misread
    assert what_if_passed(misread, floor=None, registry=True) is False


def test_what_if_floor_fails_closed_when_confidence_missing():
    row = score_row(_row(self_conf={}))
    assert what_if_passed(row, floor=0.5, registry=True) is False


def test_auroc():
    assert auroc([0.9, 0.8], [0.3]) == 1.0
    assert auroc([0.5], [0.5]) == 0.5
    assert auroc([0.2], [0.9]) == 0.0
    assert auroc([0.9], []) is None


# --- the report -----------------------------------------------------------------


def test_summary_and_report():
    rows = [
        _row(card="a"),
        _row(
            card="b",
            hidden=["member_id"],
            pred={"member_id": "007007007"},
            self_conf=_conf(member_id=0.3),
            condition="member_blocked",
        ),
        _row(card="c", pred={"payer_id": "521333"}),
        _row(card="d", self_conf=_conf(payer_id=0.2)),
    ]
    s = summarize(rows)
    assert s["outcomes"] == {
        "correct_proceed": 1,
        "safe_halt": 1,
        "caught_misread": 1,
        "false_halt": 1,
    }
    assert s["stopped"] == {
        "doubtful": {"wrong": 1, "right": 1},
        "registry": {"wrong": 1, "right": 0},
    }
    assert s["fields"]["member_id"]["hallucinated"] == 1
    assert s["fields"]["member_id"]["self_auroc"] == 1.0
    gates = {w["gate"]: w for w in s["what_if"]}
    assert gates["Presence only (member ID 2–80 chars, payer ID present)"]["unsafe_proceeds"] == 2
    current = next(w for w in s["what_if"] if "← the pipeline's gate" in w["gate"])
    assert current["unsafe_proceeds"] == 0
    assert current["false_halts"] == 1
    md = render_markdown(s, rows, "t")
    assert "Unsafe proceeds" in md and "member_blocked" in md
    assert "not a known payer" in md
