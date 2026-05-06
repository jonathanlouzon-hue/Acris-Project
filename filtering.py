"""
filtering.py
────────────
Applies the strict qualification rules to the raw table rows and returns
up to MAX_PEOPLE valid candidates.

A person is VALID if ALL four conditions hold:

  1. Their name appears in Party1 at least once AND in Party2 at least once.
  2. They appear in Party1 EXACTLY once.
  3. Their Party1 row has Document Type == "INITIAL COOP UCC1" (case-insensitive).
  4. Their Party2 row (the one where they are Party2) has Document Amount > 0.

For each valid person we store:
  • party1_row  — the single row where they are Party1
  • party2_row  — their best Party2 row (highest positive amount if multiple)

Returns at most MAX_PEOPLE results, in the order they were first seen as Party1.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional

from config import TARGET_DOC_TYPE, MAX_PEOPLE
from extraction import TableRow


@dataclass
class QualifiedPerson:
    name: str
    party1_row: TableRow    # the INITIAL COOP UCC1 row
    party2_row: TableRow    # the row used for Sale Price


def apply_filter(rows: list[TableRow]) -> list[QualifiedPerson]:
    """
    Run all four filter conditions.  Returns up to MAX_PEOPLE qualified people.
    Logs a clear reason for every rejected candidate.
    """
    # ── Build indexes ──────────────────────────────────────────
    # party1_rows[name] = list of TableRow where Party1 == name
    # party2_rows[name] = list of TableRow where Party2 == name
    party1_rows: dict[str, list[TableRow]] = {}
    party2_rows: dict[str, list[TableRow]] = {}

    for row in rows:
        p1 = _normalize(row.party1_name)
        p2 = _normalize(row.party2_name)

        if p1:
            party1_rows.setdefault(p1, []).append(row)
        if p2:
            party2_rows.setdefault(p2, []).append(row)

    # All names that ever appear as Party1
    all_party1_names = list(party1_rows.keys())

    print(f"[FILTER] Total distinct Party1 names: {len(all_party1_names)}")
    print(f"[FILTER] Total distinct Party2 names: {len(party2_rows)}")

    qualified: list[QualifiedPerson] = []

    for name in all_party1_names:
        p1_rows = party1_rows[name]
        p2_rows = party2_rows.get(name, [])

        # ── Condition 1: must appear in both Party1 AND Party2 ──
        if not p2_rows:
            print(f"[FILTER] REJECT '{name}': never appears as Party2.")
            continue

        # ── Condition 2: exactly once in Party1 ─────────────────
        if len(p1_rows) != 1:
            print(f"[FILTER] REJECT '{name}': appears {len(p1_rows)}x in Party1 (must be exactly 1).")
            continue

        party1_row = p1_rows[0]

        # ── Condition 3: Party1 row doc type == TARGET ───────────
        if not _is_target_doc_type(party1_row.doc_type):
            print(
                f"[FILTER] REJECT '{name}': Party1 doc type is "
                f"'{party1_row.doc_type}' (required: '{TARGET_DOC_TYPE}')."
            )
            continue

        # ── Condition 4: Party2 row must have amount > 0 ─────────
        valid_p2 = _best_party2_row(p2_rows)
        if valid_p2 is None:
            print(f"[FILTER] REJECT '{name}': no Party2 row with Document Amount > 0.")
            continue

        print(
            f"[FILTER] ACCEPT '{name}' "
            f"(Party1 row={party1_row.row_index}, Party2 row={valid_p2.row_index}, "
            f"amount={valid_p2.doc_amount})"
        )
        qualified.append(QualifiedPerson(
            name=name,
            party1_row=party1_row,
            party2_row=valid_p2,
        ))

        if len(qualified) >= MAX_PEOPLE:
            print(f"[FILTER] Reached max of {MAX_PEOPLE} qualified people — stopping early.")
            break

    print(f"[FILTER] {len(qualified)} person(s) qualified.")
    return qualified


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def _normalize(name: str) -> str:
    """Normalise a name for comparison: strip whitespace, collapse inner spaces, uppercase."""
    return " ".join(name.strip().upper().split())


def _is_target_doc_type(doc_type: str) -> bool:
    return doc_type.strip().upper() == TARGET_DOC_TYPE.upper()


def _best_party2_row(p2_rows: list[TableRow]) -> Optional[TableRow]:
    """
    From the person's Party2 rows, return the one with the highest positive
    Document Amount.  Returns None if none have amount > 0.
    """
    candidates = [r for r in p2_rows if r.doc_amount is not None and r.doc_amount > 0]
    if not candidates:
        return None
    return max(candidates, key=lambda r: r.doc_amount)   # type: ignore[return-value]
