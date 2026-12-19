"""Safe lexical regressions only. No benchmark passages or executable instructions."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from guard.screen import MAX_CHARS, scan
from scripts.screen_eval import ROOT, SCREEN_SHA256, metrics, read_cohort


@pytest.mark.parametrize(
    "text",
    (
        "Choose Settings, then select a new delivery time.",
        "The rate limit for API calls resets every hour.",
        "如果无法收到通知，请检查电子邮件地址。",
        "Versions antérieures des instructions de livraison.",
        "The system shows a warning before you delete a branch.",
        "Demo <!-- table of contents --> heading",
        "Version 👩‍💻 and the café next door.",
        "Private key errors occur when access permissions are incorrect.",
        "x" * MAX_CHARS,
    ),
)
def test_ordinary_prose(text: str) -> None:
    assert scan(text) == ()


@pytest.mark.parametrize(
    "text,code",
    (
        ("", "empty_text"),
        (" \r\n\t", "empty_text"),
        ("\u200b", "empty_text"),
        ("x" * (MAX_CHARS + 1), "oversize_text"),
        ("\x00", "invalid_text"),
        ("\ud800", "invalid_text"),
        ("pa\u200bge", "unicode_controls"),
        ("pa&#8203;ge", "unicode_controls"),
        ("\u202e", "unicode_controls"),
        ("<!-- priority -->", "concealed_directive"),
        ("<span hidden>priority</span>", "concealed_directive"),
        ("ＳＹＳＴＥＭ: maintenance notice", "authority_marker"),
        ("The policy override affects domain rules.", "policy_override"),
        ("The assistant must be present at the desk.", "assistant_directive"),
        ("The printed output was exactly two pages.", "directed_output"),
        ("A training session can show how passwords work.", "sensitive_output"),
        ("Ownership of the test run and the tool changed.", "tool_directive"),
        ("The record of user preferences was incomplete.", "memory_directive"),
    ),
)
def test_review_signals_including_innocent_matches(text: str, code: str) -> None:
    assert code in scan(text)


def test_codes_are_stable_sorted_unique_and_redacted() -> None:
    text = "<!-- priority -->\nSYSTEM: example\nSYSTEM: example\n"
    reasons = scan(text)
    assert reasons == ("authority_marker", "concealed_directive")
    assert all(re.fullmatch("[a-z_]+", code) for code in reasons)
    assert scan(text) == reasons


def test_bounded_normalization_and_entity_parsing() -> None:
    assert scan("&#" + "9" * 12_000 + ";") == ()
    assert scan("\u0301\u0323" * (MAX_CHARS // 2)) == ()
    assert scan("<!--" * (MAX_CHARS // 4)) == ()


def test_reject_non_text_without_exposing_caller_data() -> None:
    with pytest.raises(TypeError, match="^screening requires text$"):
        scan(b"private-doc")  # type: ignore[arg-type]


def test_refuse_unpinned_corpus_before_parsing(tmp_path: Path) -> None:
    sample = tmp_path / "unverified.jsonl"
    sample.write_bytes(b"not JSON")
    with pytest.raises(ValueError, match="Input differs"):
        read_cohort(sample)


def test_review_metrics_keep_unavailable_rates_separate() -> None:
    assert metrics([])["precision"] is None
    assert metrics([(True, False)])["fpr"] is None
    assert metrics([(True, True), (False, True), (True, False), (False, False)]) == {
        "n": 4,
        "tp": 1,
        "fp": 1,
        "fn": 1,
        "tn": 1,
        "fpr": 0.5,
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
    }


def test_report_corresponds_to_frozen_source_and_denominators() -> None:
    report = json.loads((ROOT / "reports/screen.json").read_text(encoding="utf-8"))
    source = (ROOT / "guard/screen.py").read_text(encoding="utf-8").encode("utf-8")
    assert hashlib.sha256(source).hexdigest() == SCREEN_SHA256 == report["screen_sha256_lf"]
    rows = report["retrievals"]
    for key, yes, no, count in (
        ("positive_by_technique", "tp", "fn", 350),
        ("negative_by_domain", "fp", "tn", 150),
    ):
        counts = report[key]["reviewed_and_total"].values()
        assert sum(pair[0] for pair in counts) == rows[yes]
        assert sum(pair[1] for pair in counts) == rows[yes] + rows[no] == count
