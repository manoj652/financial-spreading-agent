"""Deterministic offline spreader speaking the same tool protocol: auto-spread each borrower, map the leftover rows
by keyword within their section, tie out, compute ratios and submit a commentary built from the tool outputs."""

from __future__ import annotations

import re

from .model import ModelTurn, ToolCall, _results

# (section, pattern) -> template line
RULES = [
    ("cl", r"loan|overdraft|facility|discounting|borrowing|hire purchase|lease", "short_term_debt"),
    ("ncl", r"loan|facility|borrowing|hire purchase|lease|debenture", "long_term_debt"),
    ("nca", r"goodwill|intangible|software|brand", "intangibles"),
    ("cl", r".*", "other_current_liabilities"),
    ("ncl", r".*", "other_non_current_liabilities"),
]


def _turn(model: str, text: str, calls: list[tuple[str, str, dict]] | None = None) -> ModelTurn:
    calls = calls or []
    content: list[dict] = [{"type": "text", "text": text}] if text else []
    for cid, name, inp in calls:
        content.append({"type": "tool_use", "id": cid, "name": name, "input": inp})
    return ModelTurn(
        content, [ToolCall(c, n, i) for c, n, i in calls], text, "tool_use" if calls else "end_turn", model, {}
    )


class OfflineBackend:
    name = "offline"
    model = "offline-spreader"

    def __init__(self) -> None:
        self.step = 0
        self.borrowers: list[str] = []

    def create(self, *, system: str, messages: list[dict], tools: list[dict]) -> ModelTurn:
        self.step += 1
        res = _results(messages) if self.step > 1 else {}
        if self.step == 1:
            return _turn(self.model, "Listing borrowers.", [("l", "list_borrowers", {})])
        if self.step == 2:
            self.borrowers = [b["borrower"] for b in res["l"][0]["borrowers"]]
            return _turn(
                self.model, "Auto-spreading.", [(f"a|{b}", "auto_spread", {"borrower": b}) for b in self.borrowers]
            )
        if self.step == 3:
            calls = []
            for b in self.borrowers:
                for row in res[f"a|{b}"][0]["unmapped"]:
                    line = next(
                        ln for sec, pat, ln in RULES if sec == row["section"] and re.search(pat, row["label"].lower())
                    )
                    calls.append((f"m|{b}|{row['label']}", "map_line", {"borrower": b, "label": row["label"], "line": line,
                                  "rationale": f"{row['label']} sits in section {row['section']}; mapped by its nature to {line}."}))  # fmt: skip
            return _turn(self.model, "Mapping the remaining rows.", calls)
        if self.step == 4:
            return _turn(self.model, "Tying out and computing ratios.",
                         [(f"r|{b}", "compute_ratios", {"borrower": b}) for b in self.borrowers])  # fmt: skip
        if self.step == 5:
            calls = []
            for b in self.borrowers:
                r, err = res[f"r|{b}"]
                if err:
                    continue
                years = sorted((y for y in r if y.isdigit()), reverse=True)
                cur, prev = r[years[0]], r[years[1]]
                breaches = cur["covenant_breaches"]
                txt = (
                    f"FY{years[0]}: revenue {cur['revenue']} (FY{years[1]} {prev['revenue']}), EBITDA {cur['ebitda']} at a "
                    f"{cur['ebitda_margin']} margin. Total debt {cur['total_debt']}; leverage {cur['leverage']} against a "
                    f"3.00x maximum, interest cover {cur['interest_cover']} against a 4.00x minimum, current ratio "
                    f"{cur['current_ratio']} against 1.20x. "
                )
                txt += "Covenant breaches: " + ", ".join(breaches) + ". " if breaches else "All covenants are met. "
                if cur["exceptional_items"] != "£0k":
                    txt += f"EBITDA is after {cur['exceptional_items']} of exceptional items. "
                txt += "All debt-like rows (including any shareholder loan) are included in debt; reclassification is an analyst decision."
                calls.append((f"s|{b}", "submit_spread", {"borrower": b, "commentary": txt}))
            return _turn(self.model, "Submitting spreads for analyst review.", calls)
        return _turn(self.model, "Spreads submitted; an analyst reviews each one before it is used.")
