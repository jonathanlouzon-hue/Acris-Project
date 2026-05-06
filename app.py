"""
ACRIS Co-op Scraper — Web Server
---------------------------------
Flask backend: receives BBL + Shares2, runs the scraper pipeline
headlessly, and serves the resulting Excel file for download.

Routes
  GET  /                    → form page
  POST /scrape              → start background job, returns {job_id}
  GET  /status/<job_id>     → {status, row_count, error}
  GET  /download/<job_id>   → Excel file download
"""

import asyncio
import io
import os
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file
from playwright.async_api import async_playwright

import navigation as nav
import extraction as ext
import filtering as fil
import excel_export as xlsx
from extraction import TableRow, DocumentData
from filtering import QualifiedPerson
from excel_export import OutputRow

app = Flask(__name__)

# ── In-memory job store ───────────────────────────────────────────────────────
# { job_id: { status, excel_bytes, row_count, error } }
# "status" is one of: "running", "done", "error"
JOBS: dict[str, dict] = {}


# ── Pipeline (headless) ───────────────────────────────────────────────────────

async def _run_pipeline(
    borough: str, block: str, lot: str, shares_2: float
) -> tuple[list[OutputRow], bytes]:
    """Run the full scraper pipeline headlessly and return (output_rows, excel_bytes)."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()

        try:
            page = await nav.navigate_to_parcel_form(page)
            await nav.submit_parcel_search(page, borough, block, lot)
            await nav.expand_to_max_rows(page)

            rows: list[TableRow] = await ext.extract_table_rows(page)
            if not rows:
                raise RuntimeError("No records found for this Borough/Block/Lot.")

            qualified: list[QualifiedPerson] = fil.apply_filter(rows)
            if not qualified:
                raise RuntimeError(
                    "No qualifying INITIAL COOP UCC1 records found. "
                    "Check that the BBL is a co-op building."
                )

            output_rows: list[OutputRow] = []
            for person in qualified:
                doc_data: DocumentData = await ext.extract_document_data(
                    page, person.party1_row
                )
                output_rows.append(OutputRow(
                    person_name=person.name,
                    unit_number=doc_data.unit_number,
                    shares_1=doc_data.shares,
                    sale_price=person.party2_row.doc_amount,
                    shares_2=shares_2,
                    errors=doc_data.errors,
                ))

            # Write Excel to a temp file, read it back as bytes
            with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
                tmp_path = Path(tf.name)
            try:
                xlsx.export_to_excel(output_rows, tmp_path)
                excel_bytes = tmp_path.read_bytes()
            finally:
                tmp_path.unlink(missing_ok=True)

            return output_rows, excel_bytes

        finally:
            await browser.close()


def _worker(job_id: str, borough: str, block: str, lot: str, shares_2: float) -> None:
    """Background thread: runs the pipeline and stores results in JOBS."""
    job = JOBS[job_id]
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            output_rows, excel_bytes = loop.run_until_complete(
                _run_pipeline(borough, block, lot, shares_2)
            )
        finally:
            loop.close()

        job["excel_bytes"] = excel_bytes
        job["row_count"]   = len(output_rows)
        job["status"]      = "done"

    except Exception as exc:
        job["status"] = "error"
        job["error"]  = str(exc)
        print(f"[JOB {job_id}] Error: {exc}")


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/scrape", methods=["POST"])
def start_scrape():
    borough  = request.form.get("borough", "").strip().upper()
    block    = request.form.get("block", "").strip()
    lot      = request.form.get("lot", "").strip()
    shares_2 = request.form.get("shares2", "").strip()

    if not all([borough, block, lot, shares_2]):
        return jsonify({"error": "All four fields are required."}), 400

    try:
        shares_2_val = float(shares_2.replace(",", ""))
    except ValueError:
        return jsonify({"error": "Shares 2 must be a number."}), 400

    if borough not in ("MANHATTAN", "BRONX", "BROOKLYN", "QUEENS", "STATEN ISLAND"):
        return jsonify({"error": f"Unknown borough: {borough}"}), 400

    job_id = str(uuid.uuid4())
    JOBS[job_id] = {
        "status":      "running",
        "excel_bytes": None,
        "row_count":   0,
        "error":       None,
    }

    thread = threading.Thread(
        target=_worker,
        args=(job_id, borough, block, lot, shares_2_val),
        daemon=True,
    )
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/status/<job_id>")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job not found."}), 404
    return jsonify({
        "status":    job["status"],
        "row_count": job.get("row_count", 0),
        "error":     job.get("error"),
    })


@app.route("/download/<job_id>")
def download(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return "Job not found", 404
    if job["status"] != "done":
        return "Not ready yet", 400
    excel_bytes = job.get("excel_bytes")
    if not excel_bytes:
        return "No data available", 500

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(
        io.BytesIO(excel_bytes),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"acris_output_{timestamp}.xlsx",
    )


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
