"""
navigation.py
─────────────
ACRIS navigation — direct BBL flow:

  Step 1  Open https://a836-acris.nyc.gov/DS/DocumentSearch/BBL
  Step 2  Verify Borough / Block / Lot form is present
  Step 3  Fill Borough, Block, Lot and submit
  Step 4  Wait for results table
  Step 5  Expand results to 99 rows
"""

import asyncio
from playwright.async_api import Page, TimeoutError as PWTimeout

from config import ACRIS_BBL_URL, BOROUGH_MAP, BOROUGH_DISPLAY, ELEMENT_TIMEOUT, PAGE_LOAD_TIMEOUT


# ─────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────

async def navigate_to_parcel_form(page: Page) -> Page:
    """
    Open the ACRIS BBL search page directly and confirm the form is ready.
    Returns the same Page object (signature kept for caller compatibility).
    """
    print(f"[NAV] Opening BBL search page: {ACRIS_BBL_URL}")
    await page.goto(ACRIS_BBL_URL, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT)

    await _verify_bbl_form(page)

    title = await page.title()
    print(f"[NAV] BBL form ready — title: {title!r}  url: {page.url}")
    return page


async def submit_parcel_search(page: Page, borough: str, block: str, lot: str) -> None:
    """
    Fill the ACRIS 'Search By Parcel Identifier' form using real user interaction.

    Form layout (confirmed from live page):
      • Select Borough/County  — native <select>, options: Manhattan/Bronx/Brooklyn/Queens/Staten Island
      • Enter Block            — plain text <input>
      • Enter Lot              — plain text <input>
      • Search                 — submit button

    Borough uses select_option() by BOTH value and label — the only reliable
    way to drive a native OS-level <select> in Playwright.
    Block and Lot use click → triple-click-to-clear → keyboard.type() with per-key delay.
    """
    # Guard: form must be visible before any interaction
    if not await _is_bbl_form_visible(page):
        raise RuntimeError(
            "[NAV] BBL form fields are not visible before data entry. "
            f"Current URL: {page.url}"
        )

    borough_key     = borough.strip().upper()
    if borough_key not in BOROUGH_MAP:
        raise ValueError(
            f"Unknown borough '{borough}'. "
            f"Valid values: {list(BOROUGH_MAP.keys())}"
        )
    borough_code    = BOROUGH_MAP[borough_key]
    borough_label   = BOROUGH_DISPLAY[borough_key]   # e.g. "Manhattan"
    block_val       = block.strip().lstrip("0") or "0"
    lot_val         = lot.strip().lstrip("0")   or "0"

    # ── Borough ───────────────────────────────────────────────
    # Native <select>: Playwright's select_option() fires all DOM events
    # (change, input) correctly. Clicking OS-level option menus does NOT work.
    # Try selecting by numeric value first; fall back to visible label text.
    print(f"[NAV] Borough — selecting '{borough_label}' (value={borough_code!r})…")
    borough_sel = await _resolve_borough_selector(page)
    await page.click(borough_sel)
    await page.wait_for_timeout(350)

    try:
        await page.select_option(borough_sel, value=borough_code)
    except Exception:
        # Value attribute may differ — try matching by visible label text
        print(f"[NAV] Borough select by value failed; trying label '{borough_label}'…")
        await page.select_option(borough_sel, label=borough_label)

    await page.wait_for_timeout(400)
    actual_borough = await page.locator(borough_sel).input_value()
    print(f"[NAV] Borough — confirmed value in field: {actual_borough!r}")
    if actual_borough != borough_code:
        print(f"[NAV] WARNING: borough mismatch — expected {borough_code!r}, got {actual_borough!r}")

    # ── Block ─────────────────────────────────────────────────
    # Triple-click selects any pre-existing content before typing.
    print(f"[NAV] Block — entering {block_val!r}…")
    block_sel = await _resolve_input_selector(page, ["block", "Block"])
    await page.click(block_sel, click_count=3)   # triple-click = select all
    await page.wait_for_timeout(300)
    await page.keyboard.type(block_val, delay=60)
    await page.wait_for_timeout(400)

    actual_block = await page.locator(block_sel).input_value()
    print(f"[NAV] Block — confirmed value in field: {actual_block!r}")
    if actual_block.strip() != block_val:
        print(f"[NAV] WARNING: block mismatch — expected {block_val!r}, got {actual_block!r}")

    # ── Lot ───────────────────────────────────────────────────
    print(f"[NAV] Lot — entering {lot_val!r}…")
    lot_sel = await _resolve_input_selector(page, ["lot", "Lot"])
    await page.click(lot_sel, click_count=3)     # triple-click = select all
    await page.wait_for_timeout(300)
    await page.keyboard.type(lot_val, delay=60)
    await page.wait_for_timeout(400)

    actual_lot = await page.locator(lot_sel).input_value()
    print(f"[NAV] Lot — confirmed value in field: {actual_lot!r}")
    if actual_lot.strip() != lot_val:
        print(f"[NAV] WARNING: lot mismatch — expected {lot_val!r}, got {actual_lot!r}")

    # ── Screenshot of completed form ──────────────────────────
    screenshot_path = "filled_bbl_form.png"
    await page.screenshot(path=screenshot_path, full_page=False)
    print(f"[NAV] Screenshot saved → {screenshot_path}")

    # ── Submit ────────────────────────────────────────────────
    print("[NAV] Clicking Search…")
    submit_sel = await _resolve_submit_selector(page)
    await page.click(submit_sel)
    await page.wait_for_load_state("domcontentloaded", timeout=PAGE_LOAD_TIMEOUT)

    await _wait_for_results_table(page)
    print("[NAV] Results table loaded.")


async def expand_to_max_rows(page: Page) -> None:
    """
    Set the DataTables 'show N entries' control to 99 (or the highest
    available option ≤ 99) and wait for the table to re-render.
    """
    print("[NAV] Expanding results to max rows…")
    length_sel = await _resolve_length_select(page)

    options = await page.eval_on_selector_all(
        f"{length_sel} option",
        "els => els.map(e => e.value)"
    )
    print(f"[NAV] Available row-count options: {options}")

    target = _pick_best_option(options, desired=99)
    print(f"[NAV] Selecting row count: {target}")
    await page.select_option(length_sel, value=str(target))

    await page.wait_for_timeout(1500)
    await _wait_for_results_table(page)
    print(f"[NAV] Table now showing up to {target} rows.")


# ─────────────────────────────────────────────
# Form verification
# ─────────────────────────────────────────────

async def _verify_bbl_form(page: Page) -> None:
    """
    Wait until all three BBL fields are visible.
    Raises RuntimeError if the form does not appear within ELEMENT_TIMEOUT.
    """
    print("[NAV] Waiting for BBL form fields…")
    field_groups = [
        ("Borough dropdown", [
            'select[name="borough"]',
            'select[name="Borough"]',
            'select[id="borough"]',
            'select[id="Borough"]',
        ]),
        ("Block input", [
            'input[name="block"]',
            'input[name="Block"]',
            'input[id="block"]',
            'input[id="Block"]',
        ]),
        ("Lot input", [
            'input[name="lot"]',
            'input[name="Lot"]',
            'input[id="lot"]',
            'input[id="Lot"]',
        ]),
    ]
    for label, candidates in field_groups:
        found = False
        for sel in candidates:
            try:
                await page.wait_for_selector(sel, timeout=ELEMENT_TIMEOUT)
                print(f"[NAV]   {label} found: {sel!r}")
                found = True
                break
            except PWTimeout:
                continue
        if not found:
            raise RuntimeError(
                f"[NAV] '{label}' not found on BBL page after {ELEMENT_TIMEOUT}ms. "
                f"Current URL: {page.url} — selectors tried: {candidates}"
            )
    print("[NAV] All BBL form fields confirmed.")


async def _is_bbl_form_visible(page: Page) -> bool:
    """
    Non-raising snapshot: True only when all three fields are visible right now.
    """
    groups = [
        ['select[name="borough"]', 'select[name="Borough"]',
         'select[id="borough"]',  'select[id="Borough"]'],
        ['input[name="block"]', 'input[name="Block"]',
         'input[id="block"]',  'input[id="Block"]'],
        ['input[name="lot"]',  'input[name="Lot"]',
         'input[id="lot"]',   'input[id="Lot"]'],
    ]
    for group in groups:
        group_visible = False
        for sel in group:
            try:
                if await page.locator(sel).first.is_visible():
                    group_visible = True
                    break
            except Exception:
                continue
        if not group_visible:
            return False
    return True


# ─────────────────────────────────────────────
# Field-selector helpers
# ─────────────────────────────────────────────

async def _resolve_borough_selector(page: Page) -> str:
    # ACRIS BBL page uses lowercase name/id attributes
    return await _first_present(page, [
        'select[name="borough"]',
        'select[id="borough"]',
        'select[name="Borough"]',
        'select[id="Borough"]',
    ], "borough <select>")


async def _resolve_input_selector(page: Page, name_variants: list[str]) -> str:
    # Build list: name= variants first, then id= variants
    candidates = (
        [f'input[name="{n}"]' for n in name_variants] +
        [f'input[id="{n}"]'   for n in name_variants]
    )
    return await _first_present(page, candidates, f"input[{name_variants[0]}]")


async def _resolve_submit_selector(page: Page) -> str:
    # ACRIS BBL form has <input type="submit" value="Search">
    return await _first_present(page, [
        'input[value="Search"]',
        'input[type="submit"]',
        'button:has-text("Search")',
        'button[type="submit"]',
    ], "Search submit button")


# ─────────────────────────────────────────────
# Results-table helpers
# ─────────────────────────────────────────────

async def _wait_for_results_table(page: Page) -> None:
    candidates = [
        "#DataTables_Table_0",
        "table.dataTable",
        "table#searchResults",
        "table.display",
    ]
    for sel in candidates:
        try:
            await page.wait_for_selector(sel, timeout=ELEMENT_TIMEOUT)
            return
        except PWTimeout:
            continue
    raise RuntimeError(
        "[NAV] Results table never appeared after submitting the BBL search. "
        "Possible causes: no records for this BBL, ACRIS timeout, or layout change. "
        "Selectors tried: " + str(candidates)
    )


async def _resolve_length_select(page: Page) -> str:
    return await _first_present(page, [
        'select[name="DataTables_Table_0_length"]',
        'select[name="DataTables_Table_1_length"]',
        ".dataTables_length select",
        "#DataTables_Table_0_length select",
    ], "DataTables length <select>")


# ─────────────────────────────────────────────
# Generic utilities
# ─────────────────────────────────────────────

async def _first_present(page: Page, candidates: list[str], label: str) -> str:
    """Return the first selector that appears on the page. Raises RuntimeError if none do."""
    for sel in candidates:
        try:
            await page.wait_for_selector(sel, timeout=3_000)
            return sel
        except PWTimeout:
            continue
    raise RuntimeError(
        f"[NAV] Cannot find '{label}' on current page. "
        "Selectors tried: " + str(candidates)
    )


def _pick_best_option(options: list[str], desired: int) -> int:
    numeric = [int(o) for o in options if o.isdigit()]
    if not numeric:
        raise RuntimeError(f"[NAV] No numeric options in length <select>: {options}")
    valid = [v for v in numeric if v <= desired]
    return max(valid) if valid else min(numeric)
