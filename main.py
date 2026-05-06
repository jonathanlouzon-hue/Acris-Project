"""
main.py
───────
Entry point for the ACRIS data extraction system.

Usage:
    python main.py

The script prompts for:
    Borough     — e.g. MANHATTAN, BROOKLYN, QUEENS, BRONX, STATEN ISLAND
    Block       — numeric block number
    Lot         — numeric lot number
    Shares 2    — user-defined constant used in Final Price calculation

Output:
    acris_output.xlsx  (written to the current directory)
"""

import asyncio
import sys
from pathlib import Path
from datetime import datetime

from playwright.async_api import async_playwright

import navigation as nav
import extraction as ext
import filtering  as fil
import excel_export as xlsx
from extraction import TableRow, DocumentData
from filtering  import QualifiedPerson
from excel_export import OutputRow


# ─────────────────────────────────────────────
# User input
# ─────────────────────────────────────────────

def prompt_user() -> tuple[str, str, str, float]:
    print("=" * 60)
    print("  ACRIS Property Records — Data Extraction System")
    print("=" * 60)

    borough = input("\nBorough (MANHATTAN / BROOKLYN / QUEENS / BRONX / STATEN ISLAND): ").strip()
    block   = input("Block number: ").strip()
    lot     = input("Lot number: ").strip()

    while True:
        raw = input("Shares 2 (user-defined constant): ").strip()
        try:
            shares_2 = float(raw.replace(",", ""))
            break
        except ValueError:
            print("  ✗ Must be a number. Try again.")

    return borough, block, lot, shares_2


# ─────────────────────────────────────────────
# Main pipeline
# ─────────────────────────────────────────────

async def run_pipeline(borough: str, block: str, lot: str, shares_2: float) -> Path:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False, slow_mo=200)
        context = await browser.new_context()
        page    = await context.new_page()

        try:
            # ── STEP 0: navigate ──────────────────────────────
            print("\n[MAIN] ── STEP 0: Navigate to ACRIS ──")
            page = await nav.navigate_to_parcel_form(page)
            await nav.submit_parcel_search(page, borough, block, lot)
            await nav.expand_to_max_rows(page)

            # ── STEP 1: extract table ─────────────────────────
            print("\n[MAIN] ── STEP 1: Extract Table Rows ──")
            rows: list[TableRow] = await ext.extract_table_rows(page)
            if not rows:
                raise RuntimeError("[MAIN] No rows extracted from results table. Aborting.")

            _log_all_rows(rows)

            # ── STEP 2: filter ────────────────────────────────
            print("\n[MAIN] ── STEP 2: Apply Filter Rules ──")
            qualified: list[QualifiedPerson] = fil.apply_filter(rows)
            if not qualified:
                raise RuntimeError(
                    "[MAIN] No people passed the filter rules. "
                    "Check that the BBL has INITIAL COOP UCC1 records."
                )

            # ── STEP 3: extract documents ─────────────────────
            print("\n[MAIN] ── STEP 3: Extract Document Data ──")
            output_rows: list[OutputRow] = []

            for person in qualified:
                print(f"\n[MAIN] Processing: {person.name}")
                doc_data: DocumentData = await ext.extract_document_data(
                    page, person.party1_row
                )

                out = OutputRow(
                    person_name=person.name,
                    unit_number=doc_data.unit_number,
                    shares_1=doc_data.shares,
                    sale_price=person.party2_row.doc_amount,
                    shares_2=shares_2,
                    errors=doc_data.errors,
                )
                output_rows.append(out)
                _log_output_row(out)

            # ── STEP 4 & 5: calculate + export ───────────────
            print("\n[MAIN] ── STEP 4 & 5: Calculations + Excel Export ──")
            timestamp   = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = Path(f"acris_output_{timestamp}.xlsx")
            xlsx.export_to_excel(output_rows, output_path)

            return output_path

        finally:
            await browser.close()


# ─────────────────────────────────────────────
# Logging helpers
# ─────────────────────────────────────────────

def _log_all_rows(rows: list[TableRow]) -> None:
    print(f"[MAIN] Total rows extracted: {len(rows)}")
    for r in rows:
        print(
            f"  [{r.row_index:03d}] P1={r.party1_name!r:<30} "
            f"P2={r.party2_name!r:<30} "
            f"Type={r.doc_type!r:<25} "
            f"Amt={r.doc_amount}"
        )


def _log_output_row(out: OutputRow) -> None:
    if out.errors:
        for e in out.errors:
            print(f"  [ERROR] {e}")

    if out.shares_1 and out.sale_price:
        pps         = out.sale_price / out.shares_1
        final_price = out.sale_price * out.shares_2
        print(
            f"  Unit={out.unit_number}  "
            f"Shares1={out.shares_1}  "
            f"SalePrice={out.sale_price}  "
            f"PPS={pps:.4f}  "
            f"Shares2={out.shares_2}  "
            f"FinalPrice={final_price:.2f}"
        )
    else:
        print(f"  [WARN] Incomplete data for {out.person_name!r} — will show #ERROR in Excel.")


# ─────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────

def main() -> None:
    borough, block, lot, shares_2 = prompt_user()

    try:
        output_path = asyncio.run(run_pipeline(borough, block, lot, shares_2))
        print(f"\n{'='*60}")
        print(f"  Done!  Output saved to: {output_path.resolve()}")
        print(f"{'='*60}")
    except RuntimeError as exc:
        print(f"\n[MAIN] FATAL ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
