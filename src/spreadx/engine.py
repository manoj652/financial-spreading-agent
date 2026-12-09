"""Deterministic spreading engine: parse statements, map rows to a template, tie out, compute ratios and test
covenants. Figures are integers in the statement's unit (GBP 000)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# template line -> (statement, allowed sections, is_total)
TEMPLATE: dict[str, tuple[str, tuple[str, ...], bool]] = {
    "revenue": ("IS", ("is",), False), "cogs": ("IS", ("is",), False), "gross_profit": ("IS", ("is",), True),
    "opex": ("IS", ("is",), False), "exceptional": ("IS", ("is",), False), "depreciation_amortisation": ("IS", ("is",), False),
    "operating_profit": ("IS", ("is",), True), "interest": ("IS", ("is",), False), "profit_before_tax": ("IS", ("is",), True),
    "tax": ("IS", ("is",), False), "net_income": ("IS", ("is",), True),
    "cash": ("BS", ("ca",), False), "receivables": ("BS", ("ca",), False), "inventory": ("BS", ("ca",), False),
    "current_assets": ("BS", ("ca",), True), "ppe": ("BS", ("nca",), False), "intangibles": ("BS", ("nca",), False),
    "total_assets": ("BS", ("nca", "ta"), True),
    "payables": ("BS", ("cl",), False), "short_term_debt": ("BS", ("cl",), False),
    "other_current_liabilities": ("BS", ("cl",), False), "current_liabilities": ("BS", ("cl",), True),
    "long_term_debt": ("BS", ("ncl",), False), "other_non_current_liabilities": ("BS", ("ncl",), False),
    "total_liabilities": ("BS", ("ncl",), True),
    "share_capital": ("BS", ("eq",), False), "retained_earnings": ("BS", ("eq",), False), "total_equity": ("BS", ("eq",), True),
}  # fmt: skip

SYNONYMS: dict[str, list[str]] = {
    "revenue": ["turnover", "revenue", "sales"], "cogs": ["cost of sales", "cost of goods sold"],
    "gross_profit": ["gross profit"], "opex": ["administrative expenses", "operating expenses", "distribution costs"],
    "exceptional": ["exceptional"], "depreciation_amortisation": ["depreciation", "amortisation"],
    "operating_profit": ["operating profit", "operating loss"], "interest": ["interest payable", "finance costs"],
    "profit_before_tax": ["profit before tax", "loss before tax"], "tax": ["taxation", "tax charge", "tax credit"],
    "net_income": ["profit for the year", "loss for the year"],
    "cash": ["cash"], "receivables": ["trade debtors", "trade receivables"], "inventory": ["stock", "inventories"],
    "current_assets": ["total current assets"], "ppe": ["tangible fixed assets", "property, plant and equipment"],
    "total_assets": ["total assets"], "payables": ["trade creditors", "trade payables"],
    "short_term_debt": ["bank overdraft"], "current_liabilities": ["total current liabilities"],
    "long_term_debt": ["bank loans", "term loan"], "total_liabilities": ["total liabilities"],
    "share_capital": ["share capital", "called up share capital"], "retained_earnings": ["retained earnings"], "total_equity": ["total equity"],
}  # fmt: skip

SECTIONS = {"INCOME STATEMENT": "is", "CURRENT ASSETS": "ca", "NON-CURRENT ASSETS": "nca", "CURRENT LIABILITIES": "cl",
            "NON-CURRENT LIABILITIES": "ncl", "EQUITY": "eq"}  # fmt: skip
DEBT = ("short_term_debt", "long_term_debt")


@dataclass
class Row:
    label: str
    section: str
    values: dict[int, int]


@dataclass
class Statement:
    borrower: str
    years: list[int]
    rows: list[Row]
    notes: list[str] = field(default_factory=list)


_NUM = re.compile(r"\(?-?[\d,]+\)?")


def _num(tok: str) -> int:
    neg = tok.startswith("(") or tok.startswith("-")
    v = int(tok.strip("()-").replace(",", "") or 0)
    return -v if neg else v


def parse(text: str) -> Statement:
    lines = [ln.rstrip() for ln in text.splitlines()]
    borrower = next(ln.strip() for ln in lines if ln.strip())
    years: list[int] = []
    section, rows, notes, in_notes = "", [], [], False
    for ln in lines[1:]:
        s = ln.strip()
        if not s:
            continue
        if s.upper().startswith("NOTES"):
            in_notes = True
            continue
        if in_notes:
            notes.append(s)
            continue
        head = re.match(r"^([A-Z][A-Z \-]+?)\s*((?:\s+\d{4})+)?$", s)
        if head and head.group(1).strip() in SECTIONS | {"BALANCE SHEET": ""}:
            if head.group(1).strip() in SECTIONS:
                section = SECTIONS[head.group(1).strip()]
            if head.group(2):
                years = [int(y) for y in head.group(2).split()]
            continue
        toks = _NUM.findall(s[-30:])
        m = re.match(r"^(.*?)\s{2,}(\(?-?[\d,]+\)?)\s+(\(?-?[\d,]+\)?)$", s)
        if m and years and section:
            rows.append(Row(m.group(1).strip(), section, {years[0]: _num(m.group(2)), years[1]: _num(m.group(3))}))
        elif toks and section:
            continue
    return Statement(borrower, years, rows, notes)


def auto_map(st: Statement) -> tuple[dict[str, str], list[Row]]:
    mapping, unmapped = {}, []
    for r in st.rows:
        low = r.label.lower()
        hit = None
        for line, syns in SYNONYMS.items():
            if any(low == s or low.startswith(s) for s in syns) and r.section in TEMPLATE[line][1]:
                hit = line
                break
        if hit is None and low == "total assets":
            hit = "total_assets"
        if hit:
            mapping[r.label] = hit
        else:
            unmapped.append(r)
    return mapping, unmapped


def section_ok(row: Row, line: str) -> bool:
    return line in TEMPLATE and row.section in TEMPLATE[line][1] and not TEMPLATE[line][2]


def spread(st: Statement, mapping: dict[str, str]) -> dict[str, dict[int, int]]:
    out: dict[str, dict[int, int]] = {line: dict.fromkeys(st.years, 0) for line in TEMPLATE}
    for r in st.rows:
        line = mapping.get(r.label)
        if line and not TEMPLATE[line][2]:
            for y, v in r.values.items():
                out[line][y] += v
    return out


def stated_totals(st: Statement, mapping: dict[str, str]) -> dict[str, dict[int, int]]:
    return {mapping[r.label]: r.values for r in st.rows if mapping.get(r.label) and TEMPLATE[mapping[r.label]][2]}


def tie_out(st: Statement, mapping: dict[str, str], tol: int = 1) -> list[str]:
    problems = [f"unmapped row: {r.label}" for r in st.rows if r.label not in mapping]
    sp = spread(st, mapping)
    stated = stated_totals(st, mapping)
    for y in st.years:
        v = {k: d[y] for k, d in sp.items()}
        calc = {
            "gross_profit": v["revenue"] + v["cogs"],
        }
        calc["operating_profit"] = calc["gross_profit"] + v["opex"] + v["exceptional"] + v["depreciation_amortisation"]
        calc["profit_before_tax"] = calc["operating_profit"] + v["interest"]
        calc["net_income"] = calc["profit_before_tax"] + v["tax"]
        calc["current_assets"] = v["cash"] + v["receivables"] + v["inventory"]
        calc["total_assets"] = calc["current_assets"] + v["ppe"] + v["intangibles"]
        calc["current_liabilities"] = v["payables"] + v["short_term_debt"] + v["other_current_liabilities"]
        calc["total_liabilities"] = (
            calc["current_liabilities"] + v["long_term_debt"] + v["other_non_current_liabilities"]
        )
        calc["total_equity"] = v["share_capital"] + v["retained_earnings"]
        for k, c in calc.items():
            s = stated.get(k, {}).get(y)
            if s is None:
                problems.append(f"{y}: no stated {k} to tie to")
            elif abs(s - c) > tol:
                problems.append(f"{y}: {k} computes to {c:,} but the statement says {s:,}")
        if abs(calc["total_assets"] - calc["total_liabilities"] - calc["total_equity"]) > tol:
            problems.append(f"{y}: balance sheet does not balance")
    return problems


@dataclass(frozen=True)
class Covenants:
    max_leverage: float = 3.0
    min_interest_cover: float = 4.0
    min_current_ratio: float = 1.2


def ratios(st: Statement, mapping: dict[str, str], cov: Covenants = Covenants()) -> dict:
    sp = spread(st, mapping)
    tot = stated_totals(st, mapping)
    out = {}
    for y in st.years:
        g = {k: d[y] for k, d in sp.items()}
        ebitda = tot["operating_profit"][y] - g["depreciation_amortisation"]  # D&A is negative in the statement
        debt = g["short_term_debt"] + g["long_term_debt"]
        interest = -g["interest"]
        r = {
            "revenue": g["revenue"], "ebitda": ebitda, "ebitda_margin": round(ebitda / g["revenue"], 3),
            "total_debt": debt, "net_debt": debt - g["cash"],
            "leverage": round(debt / ebitda, 2) if ebitda > 0 else None,
            "interest_cover": round(ebitda / interest, 2) if interest > 0 else None,
            "current_ratio": round(tot["current_assets"][y] / tot["current_liabilities"][y], 2),
            "gearing": round(debt / tot["total_equity"][y], 2),
            "exceptional": -g["exceptional"],
        }  # fmt: skip
        breaches = []
        if r["leverage"] is None or r["leverage"] > cov.max_leverage:
            breaches.append("leverage")
        if r["interest_cover"] is not None and r["interest_cover"] < cov.min_interest_cover:
            breaches.append("interest cover")
        if r["current_ratio"] < cov.min_current_ratio:
            breaches.append("current ratio")
        r["breaches"] = breaches
        out[y] = r
    return out


def fx(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.2f}x"


def k(v: int) -> str:
    return f"£{v:,}k"
