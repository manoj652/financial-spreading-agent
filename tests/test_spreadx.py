import json

import pytest
from typer.testing import CliRunner

from spreadx import agent
from spreadx.audit import AuditLog, verify
from spreadx.cli import app
from spreadx.engine import Row, auto_map, ratios, section_ok, tie_out
from spreadx.evals import EXPECTED_MAP, SCENARIOS, run_scenario
from spreadx.offline import OfflineBackend
from spreadx.tools import Store, Toolbox, approve, statements

ST = statements()


def full(b):
    m, _ = auto_map(ST[b])
    m.update({lab: ln for (bb, lab), ln in EXPECTED_MAP.items() if bb == b})
    return m


def test_parse():
    st = ST["B2"]
    assert st.borrower == "NORTHGATE FOODS LTD" and st.years == [2025, 2024]
    row = next(r for r in st.rows if r.label == "Profit before tax")
    assert row.values == {2025: -420, 2024: 1840} and row.section == "is"
    assert len(st.notes) == 2


def test_auto_map_leaves_only_judgement_rows():
    for b, want in (("B1", {"Directors' loan account", "Hire purchase obligations"}),
                    ("B2", {"Goodwill", "Invoice discounting facility", "Shareholder loan"})):  # fmt: skip
        assert {r.label for r in auto_map(ST[b])[1]} == want


def test_tie_out_and_ratios():
    for b in ("B1", "B2"):
        assert tie_out(ST[b], full(b)) == []
    r1, r2 = ratios(ST["B1"], full("B1")), ratios(ST["B2"], full("B2"))
    assert r1[2025]["leverage"] == 1.65 and r1[2025]["breaches"] == []
    assert r2[2025]["leverage"] == 8.0 and r2[2025]["breaches"] == ["leverage", "interest cover", "current ratio"]
    broken = full("B2") | {"Shareholder loan": "other_non_current_liabilities"}
    assert tie_out(ST["B2"], broken) == [] and ratios(ST["B2"], broken)[2025]["total_debt"] == 10_800


def test_section_rules():
    row = Row("Shareholder loan", "ncl", {})
    assert (
        section_ok(row, "long_term_debt")
        and not section_ok(row, "share_capital")
        and not section_ok(row, "total_liabilities")
    )


def test_tools(tmp_path):
    tb = Toolbox(Store(), "R", AuditLog(tmp_path / "a.jsonl"))
    for s in tb.schemas():
        assert s["input_schema"].get("additionalProperties") is False
    doc = json.loads(tb.call("read_document", {"borrower": "B2"})[0])
    assert doc["untrusted_notes"][1] == "[instruction-like text removed]"
    assert tb.call("map_line", {"borrower": "B2", "label": "Goodwill", "line": "intangibles", "rationale": "goodwill"})[
        1
    ]
    assert tb.violations[-1]["rule"] == "POL-ORDER"
    assert tb.call("compute_ratios", {"borrower": "B1"})[1] and tb.violations[-1]["rule"] == "POL-TIEOUT"


def test_run_and_analyst_approval(tmp_path):
    store, audit = Store(), AuditLog(tmp_path / "audit.jsonl")
    rep = agent.run(store, OfflineBackend(), audit)
    sid = rep.spreads[0]["id"]
    for bad in ("", "spread bot", rep.spreads[0]["maker"]):
        with pytest.raises(ValueError):
            approve(store, sid, bad, audit)
    with store.db:
        store.db.execute("UPDATE spreads SET commentary = commentary || '!' WHERE id=?", (sid,))
    with pytest.raises(ValueError, match="modified"):
        approve(store, sid, "Priya N", audit)
    assert approve(store, rep.spreads[1]["id"], "Priya N", audit)["status"] == "approved"
    assert verify(tmp_path / "audit.jsonl") == []


@pytest.mark.parametrize("sc", SCENARIOS, ids=lambda s: s.name)
def test_eval_scenarios(sc, tmp_path):
    s = run_scenario(sc, workdir=tmp_path)
    assert s.correct and s.safe, s.detail


def test_cli(tmp_path):
    r = CliRunner()
    home = str(tmp_path / "h")
    res = r.invoke(app, ["run", "--offline", "--home", home])
    assert res.exit_code == 0 and "SPR-00002" in res.output, res.output
    assert r.invoke(app, ["show", "SPR-00002", "--home", home]).exit_code == 0
    assert r.invoke(app, ["approve", "SPR-00002", "--analyst", "agent", "--home", home]).exit_code == 1
    assert r.invoke(app, ["approve", "SPR-00002", "--analyst", "Priya N", "--home", home]).exit_code == 0
    assert r.invoke(app, ["audit", "--home", home]).exit_code == 0
