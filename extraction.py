"""
extraction.py
─────────────
Two responsibilities:

1. extract_table_rows(page)
   Read every visible row from the ACRIS results table and return a list
   of dicts.  Does NOT filter — raw data only.

2. extract_document_data(page, row)
   Open the IMG viewer for a specific Party1 row, navigate to Page 1 and
   Page 3, and return Unit Number + Number of Shares.
   Retries up to MAX_DOC_RETRIES times if Page 3 data is missing.
"""

import asyncio
import re
from dataclasses import dataclass, field
from typing import Optional

from playwright.async_api import Page, TimeoutError as PWTimeout, Locator

from config import ELEMENT_TIMEOUT, MAX_DOC_RETRIES, PAGE_LOAD_TIMEOUT


# ─────────────────────────────────────────────
# Data types
# ─────────────────────────────────────────────

@dataclass
class TableRow:
    row_index: int          # 0-based position in table
    party1_name: str
    party2_name: str
    doc_type: str
    doc_number: str
    doc_amount: Optional[float]   # None if cell was blank / unparseable
    img_locator_index: int        # which IMG link to click (same as row_index)


@dataclass
class DocumentData:
    unit_number: Optional[str]
    shares: Optional[float]
    errors: list[str] = field(default_factory=list)


# ─────────────────────────────────────────────
# Column-index discovery
# ─────────────────────────────────────────────

# ACRIS column headers we look for (case-insensitive substring match).
# Map from logical name → list of substrings to try.
HEADER_PATTERNS = {
    "party1":      ["party 1", "party1"],
    "party2":      ["party 2", "party2"],
    "doc_type":    ["document type", "doc type", "record type", "document class"],
    "doc_number":  ["document id", "doc id", "crfn", "document number"],
    "doc_amount":  ["document amt", "doc amt", "amount"],
    "img":         ["img", "view", "link"],
}


def _find_column_indices(headers: list[str]) -> dict[str, int]:
    """
    Given a list of header cell texts, return a mapping of logical name → column index.
    Raises RuntimeError if any required column cannot be found.
    """
    lower = [h.strip().lower() for h in headers]
    indices: dict[str, int] = {}

    for logical, patterns in HEADER_PATTERNS.items():
        found = None
        for i, h in enumerate(lower):
            if any(p in h for p in patterns):
                found = i
                break
        if found is None:
            if logical == "img":
                # IMG column may have no text header — assume last column
                found = len(headers) - 1
                print(f"[EXTRACT] WARNING: IMG column header not found; assuming last column (index={found})")
            else:
                raise RuntimeError(
                    f"[EXTRACT] Cannot find '{logical}' column. Headers seen: {headers}"
                )
        indices[logical] = found

    return indices


# ─────────────────────────────────────────────
# 1. Table extraction
# ─────────────────────────────────────────────

async def extract_table_rows(page: Page) -> list[TableRow]:
    """
    Extract all visible rows from the ACRIS results DataTable.
    Returns a list of TableRow objects (unfiltered).
    """
    table = await _locate_results_table(page)

    # ── Read headers ─────────────────────────────────────────
    header_cells = await table.locator("thead th, thead td").all()
    headers = [await c.inner_text() for c in header_cells]
    print(f"[EXTRACT] Table headers ({len(headers)}): {headers}")

    col = _find_column_indices(headers)
    print(f"[EXTRACT] Column map: {col}")

    # ── Read body rows ────────────────────────────────────────
    body_rows = await table.locator("tbody tr").all()
    print(f"[EXTRACT] Found {len(body_rows)} body rows.")

    results: list[TableRow] = []
    for i, row in enumerate(body_rows):
        cells = await row.locator("td").all()
        if not cells:
            continue   # spacer / empty row

        def cell_text(idx: int) -> str:
            if idx >= len(cells):
                return ""
            # run synchronously via inner_text — we'll await outside
            return ""

        texts = [await c.inner_text() for c in cells]

        def get(key: str) -> str:
            idx = col.get(key, -1)
            if idx < 0 or idx >= len(texts):
                return ""
            return texts[idx].strip()

        party1    = get("party1")
        party2    = get("party2")
        doc_type  = get("doc_type")
        doc_num   = get("doc_number")
        amount_s  = get("doc_amount")
        doc_amount = _parse_amount(amount_s)

        results.append(TableRow(
            row_index=i,
            party1_name=party1,
            party2_name=party2,
            doc_type=doc_type,
            doc_number=doc_num,
            doc_amount=doc_amount,
            img_locator_index=i,
        ))

    print(f"[EXTRACT] Parsed {len(results)} rows.")
    return results


# ─────────────────────────────────────────────
# 2. Document data extraction
# ─────────────────────────────────────────────

async def extract_document_data(page: Page, row: TableRow) -> DocumentData:
    """
    Click the IMG icon for the given Party1 row, navigate through the
    multi-page document viewer, and extract:
      • Page 1 → Unit Number
      • Page 3 → Number of Shares
    Retries up to MAX_DOC_RETRIES times if Shares is missing.
    """
    for attempt in range(1, MAX_DOC_RETRIES + 1):
        print(f"[EXTRACT] Opening document viewer for row {row.row_index} "
              f"(attempt {attempt}/{MAX_DOC_RETRIES})…")
        data = await _attempt_document_extract(page, row)
        if data.shares is not None:
            return data
        print(f"[EXTRACT] Shares missing on attempt {attempt}; will retry.")
        await asyncio.sleep(2)

    # All retries exhausted
    return DocumentData(
        unit_number=None,
        shares=None,
        errors=[f"Shares not found after {MAX_DOC_RETRIES} attempts for row {row.row_index}"]
    )


async def _attempt_document_extract(page: Page, row: TableRow) -> DocumentData:
    errors: list[str] = []

    # ── Click IMG icon, capture new page/popup ────────────────
    viewer_page = await _open_document_viewer(page, row)
    if viewer_page is None:
        return DocumentData(unit_number=None, shares=None,
                            errors=[f"[EXTRACT] Could not open viewer for row {row.row_index}"])

    try:
        # ── Navigate to Page 1 ────────────────────────────────
        await _go_to_document_page(viewer_page, page_num=1)
        unit_number = await _extract_unit_number(viewer_page)
        if unit_number is None:
            errors.append(f"[EXTRACT] Unit number not found on Page 1, row {row.row_index}")

        # ── Navigate to Page 3 ────────────────────────────────
        await _go_to_document_page(viewer_page, page_num=3)
        shares = await _extract_shares(viewer_page)
        if shares is None:
            errors.append(f"[EXTRACT] Shares not found on Page 3, row {row.row_index}")

        return DocumentData(unit_number=unit_number, shares=shares, errors=errors)

    finally:
        await viewer_page.close()


async def _open_document_viewer(page: Page, row: TableRow):
    """
    Click the IMG / view link on the target table row and return the new page.
    Returns None if the click does not produce a new page within timeout.
    """
    table = await _locate_results_table(page)
    body_rows = await table.locator("tbody tr").all()

    if row.row_index >= len(body_rows):
        print(f"[EXTRACT] ERROR: row_index {row.row_index} out of range (table has {len(body_rows)} rows).")
        return None

    target_row = body_rows[row.row_index]

    # Try multiple selector strategies for the IMG/link element
    img_candidates = [
        "a img",                  # <a><img></a>
        "a[href*='ViewImage']",
        "a[href*='img']",
        "a[href*='view']",
        "td:last-child a",
        "a",                      # fallback: any anchor in the row
    ]

    img_link: Optional[Locator] = None
    for sel in img_candidates:
        locs = await target_row.locator(sel).all()
        if locs:
            img_link = locs[0]
            break

    if img_link is None:
        print(f"[EXTRACT] ERROR: no IMG link found in row {row.row_index}.")
        return None

    # Expect a new page (popup or new tab)
    try:
        async with page.context.expect_page(timeout=PAGE_LOAD_TIMEOUT) as page_info:
            await img_link.click()
        viewer_page = await page_info.value
        await viewer_page.wait_for_load_state("domcontentloaded", timeout=PAGE_LOAD_TIMEOUT)
        return viewer_page
    except PWTimeout:
        print(f"[EXTRACT] ERROR: new page did not open for row {row.row_index}.")
        return None


async def _go_to_document_page(viewer_page: Page, page_num: int) -> None:
    """
    Navigate within the document viewer to the specified page number.
    Supports:
      • Direct page-number input field
      • Next-page button clicked repeatedly
    Always waits for content to settle before returning.
    """
    print(f"[EXTRACT] Navigating document viewer to page {page_num}…")

    # ── Strategy 1: direct page-number input ─────────────────
    page_input_candidates = [
        'input[name="pgno"]',
        'input[name="page"]',
        'input[id="pgno"]',
        'input[type="text"][name*="page"]',
        'input[name="PageNum"]',
    ]
    for sel in page_input_candidates:
        try:
            await viewer_page.wait_for_selector(sel, timeout=4_000)
            await viewer_page.fill(sel, str(page_num))
            await viewer_page.keyboard.press("Enter")
            await viewer_page.wait_for_load_state("networkidle", timeout=PAGE_LOAD_TIMEOUT)
            print(f"[EXTRACT] Navigated via direct input to page {page_num}.")
            return
        except PWTimeout:
            continue

    # ── Strategy 2: always start from page 1 then click Next ─
    # First, go to page 1
    await _click_first_page(viewer_page)
    for _ in range(page_num - 1):
        await _click_next_page(viewer_page)

    await viewer_page.wait_for_load_state("networkidle", timeout=PAGE_LOAD_TIMEOUT)
    await asyncio.sleep(1)   # extra settle time for image render
    print(f"[EXTRACT] Navigated via Next button to page {page_num}.")


async def _click_first_page(viewer_page: Page) -> None:
    candidates = [
        'a:has-text("First")',
        'a[title="First"]',
        'input[value="First"]',
        'a:has-text("|<")',
        'a:has-text("<<")',
    ]
    for sel in candidates:
        try:
            loc = viewer_page.locator(sel).first
            if await loc.is_visible():
                await loc.click()
                await viewer_page.wait_for_load_state("networkidle", timeout=PAGE_LOAD_TIMEOUT)
                return
        except Exception:
            continue
    # If no First button, assume we are already on page 1


async def _click_next_page(viewer_page: Page) -> None:
    candidates = [
        'a:has-text("Next")',
        'a[title="Next"]',
        'input[value="Next"]',
        'a:has-text(">|")',
        'a:has-text(">>")',
        'a:has-text(">")',
    ]
    for sel in candidates:
        try:
            loc = viewer_page.locator(sel).first
            if await loc.is_visible():
                await loc.click()
                await viewer_page.wait_for_load_state("networkidle", timeout=PAGE_LOAD_TIMEOUT)
                await asyncio.sleep(0.8)
                return
        except Exception:
            continue
    raise RuntimeError("[EXTRACT] Cannot find Next Page button in document viewer.")


# ─────────────────────────────────────────────
# Field extraction helpers
# ─────────────────────────────────────────────

async def _extract_unit_number(viewer_page: Page) -> Optional[str]:
    """
    Extract 'Unit Number' (or 'Apt', 'Unit') from Page 1 of the document viewer.
    Returns None if not found — does NOT substitute a default.
    """
    # Strategy 1: Look for a label/value pair
    label_patterns = [
        r"unit\s*(?:no|number|#)?",
        r"apt(?:\.|\s*no|ment)?",
        r"apartment",
    ]
    value = await _extract_labeled_field(viewer_page, label_patterns)
    if value:
        return value

    # Strategy 2: Regex scan on full page text
    text = await viewer_page.inner_text("body")
    for pattern in [
        r"unit\s*(?:no|number|#)?[\s:]+([A-Za-z0-9\-]+)",
        r"apt(?:\.)?[\s:]+([A-Za-z0-9\-]+)",
    ]:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()

    print("[EXTRACT] WARNING: Unit Number not found on Page 1.")
    return None


async def _extract_shares(viewer_page: Page) -> Optional[float]:
    """
    Extract 'Number of Shares' from Page 3 of the document viewer.
    Returns None if not found — does NOT guess.
    """
    label_patterns = [
        r"number\s+of\s+shares",
        r"shares\s+(?:allocated|assigned|total)?",
        r"no\.\s+of\s+shares",
    ]
    value = await _extract_labeled_field(viewer_page, label_patterns)
    if value:
        parsed = _parse_amount(value)
        if parsed is not None:
            return parsed
        print(f"[EXTRACT] WARNING: Found shares label but could not parse value '{value}'.")

    # Regex scan fallback
    text = await viewer_page.inner_text("body")
    for pattern in [
        r"number\s+of\s+shares[\s:]+([0-9,\.]+)",
        r"shares[\s:]+([0-9,\.]+)",
    ]:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            parsed = _parse_amount(m.group(1))
            if parsed is not None:
                return parsed

    print("[EXTRACT] WARNING: Shares not found on Page 3.")
    return None


async def _extract_labeled_field(
    viewer_page: Page, label_patterns: list[str]
) -> Optional[str]:
    """
    Generic helper: find a label matching one of `label_patterns` and
    return the text of the adjacent value cell/element.
    """
    # Try <td> label / value pairs
    cells = await viewer_page.locator("td, th").all()
    for i, cell in enumerate(cells):
        text = (await cell.inner_text()).strip().lower()
        for pat in label_patterns:
            if re.search(pat, text, re.IGNORECASE):
                # Value is typically in the next sibling <td>
                try:
                    row = cell.locator("xpath=..").first
                    all_tds = await row.locator("td").all()
                    for j, td in enumerate(all_tds):
                        if await td.inner_text() == await cell.inner_text():
                            if j + 1 < len(all_tds):
                                val = (await all_tds[j + 1].inner_text()).strip()
                                if val:
                                    return val
                except Exception:
                    pass

    # Try <label> + associated input
    labels = await viewer_page.locator("label").all()
    for lbl in labels:
        lbl_text = (await lbl.inner_text()).strip()
        for pat in label_patterns:
            if re.search(pat, lbl_text, re.IGNORECASE):
                for_attr = await lbl.get_attribute("for")
                if for_attr:
                    try:
                        inp = viewer_page.locator(f"#{for_attr}")
                        val = (await inp.input_value()).strip()
                        if val:
                            return val
                    except Exception:
                        pass

    return None


# ─────────────────────────────────────────────
# Shared utilities
# ─────────────────────────────────────────────

async def _locate_results_table(page: Page) -> Locator:
    candidates = [
        "#DataTables_Table_0",
        "table.dataTable",
        "table#searchResults",
        "table.display",
        "table",
    ]
    for sel in candidates:
        try:
            await page.wait_for_selector(sel, timeout=ELEMENT_TIMEOUT)
            return page.locator(sel).first
        except PWTimeout:
            continue
    raise RuntimeError("[EXTRACT] Results table not found on page.")


def _parse_amount(text: str) -> Optional[float]:
    """Parse a currency / numeric string to float. Returns None on failure."""
    if not text:
        return None
    cleaned = re.sub(r"[^0-9\.\-]", "", text.replace(",", ""))
    if not cleaned or cleaned == "-":
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None
