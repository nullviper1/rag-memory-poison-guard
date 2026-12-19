from guard.domain import demo, result
from guard.report import findings, render


def test_findings() -> None:
    doc = findings([result("held", rules=("R1", "R2"))])
    assert [r["ruleId"] for r in doc["runs"][0]["results"]] == ["R1", "R2"]
    assert "&lt;" in render("Check", [("Result", "<")])


def test_demo() -> None:
    demo()
