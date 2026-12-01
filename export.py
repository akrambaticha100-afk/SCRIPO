"""
export.py
=========
Writes the final list of `Company` records to `companies.xlsx` and
`companies.csv` in the configured output directory.

The workbook has three sheets:
- Leads     : one row per company, as a filterable Excel table with
              clickable links and a data bar on Lead Score.
- Openings  : one row per job/internship posting found.
- Summary   : headline counts plus a breakdown by city and industry.
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import List

from openpyxl import Workbook
from openpyxl.formatting.rule import DataBarRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from company import Company
from config import ScraperConfig
from logger import get_logger

logger = get_logger(__name__)

COLUMNS = [
    "Lead Score", "Company", "Website", "City", "Industry", "Email", "All Emails Found",
    "Phone", "Address", "Google Rating", "LinkedIn", "Careers", "Internship Probability",
    "Open Positions", "Internship Listings", "Technologies", "Notes",
    "Status", "First Seen", "Last Seen", "Date Crawled",
]

LINK_COLUMNS = {"Website", "Careers", "LinkedIn", "Email"}
WRAP_COLUMNS = {"Notes", "Internship Listings", "All Emails Found", "Technologies", "Address"}
HEADER_FILL = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True)
LINK_FONT = Font(color="1D4ED8", underline="single")
STAR_FONT = Font(color="B45309", size=12)


def export_to_csv(companies: List[Company], cfg: ScraperConfig) -> Path:
    path = Path(cfg.output_dir) / cfg.csv_filename
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for company in companies:
            writer.writerow(company.to_row())
    logger.info("Wrote CSV export: %s (%d rows)", path, len(companies))
    return path


def _style_header(ws, n_cols: int) -> None:
    for col_idx in range(1, n_cols + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "B2" if n_cols > 2 else "A2"


def _autofit(ws, rows: List[list], headers: List[str], cap: int = 50) -> None:
    for col_idx, header in enumerate(headers, start=1):
        longest = max([len(header)] + [len(str(r[col_idx - 1] or "")) for r in rows])
        width = min(max(longest + 2, 10), cap)
        if header in WRAP_COLUMNS:
            width = min(width, 45)
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _add_table(ws, name: str, n_rows: int, n_cols: int) -> None:
    if n_rows == 0:
        return  # Excel tables need at least one data row
    ref = f"A1:{get_column_letter(n_cols)}{n_rows + 1}"
    table = Table(displayName=name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(table)


def _write_leads(ws, companies: List[Company]) -> None:
    ws.title = "Leads"
    ws.append(COLUMNS)
    rows = []
    for company in companies:
        row = company.to_row()
        values = [row[col] for col in COLUMNS]
        rows.append(values)
        ws.append(values)
        r = ws.max_row
        for col in LINK_COLUMNS:
            value = row[col]
            if not value:
                continue
            cell = ws.cell(row=r, column=COLUMNS.index(col) + 1)
            cell.hyperlink = f"mailto:{value}" if col == "Email" else value
            cell.font = LINK_FONT
        ws.cell(row=r, column=COLUMNS.index("Internship Probability") + 1).font = STAR_FONT
        for col in WRAP_COLUMNS:
            ws.cell(row=r, column=COLUMNS.index(col) + 1).alignment = Alignment(wrap_text=True, vertical="top")

    _style_header(ws, len(COLUMNS))
    _autofit(ws, rows, COLUMNS)
    _add_table(ws, "Leads", len(rows), len(COLUMNS))
    if rows:
        score_col = get_column_letter(COLUMNS.index("Lead Score") + 1)
        ws.conditional_formatting.add(
            f"{score_col}2:{score_col}{len(rows) + 1}",
            DataBarRule(start_type="num", start_value=0, end_type="num", end_value=100, color="2563EB"),
        )


def _write_openings(ws, companies: List[Company]) -> None:
    headers = ["Company", "Position", "Internship?", "Careers Page", "Email", "Lead Score"]
    ws.append(headers)
    rows = []
    for c in companies:
        interns = {t.lower() for t in c.internship_listings}
        for title in c.job_listings:
            values = [c.name, title, "Yes" if title.lower() in interns else "",
                      c.careers_url or c.recruitment_url or c.website, c.best_email(), c.lead_score]
            rows.append(values)
            ws.append(values)
            link = ws.cell(row=ws.max_row, column=4)
            link.hyperlink = values[3]
            link.font = LINK_FONT
    _style_header(ws, len(headers))
    _autofit(ws, rows, headers, cap=70)
    _add_table(ws, "Openings", len(rows), len(headers))


def _write_summary(ws, companies: List[Company]) -> None:
    ws["A1"] = "SCRIPO - internship lead summary"
    ws["A1"].font = Font(size=16, bold=True, color="1E3A8A")
    stats = [
        ("Companies", len(companies)),
        ("With a direct email", sum(1 for c in companies if c.emails)),
        ("With a phone number", sum(1 for c in companies if c.phones)),
        ("With a careers page", sum(1 for c in companies if c.careers_url or c.recruitment_url)),
        ("With open positions", sum(1 for c in companies if c.job_listings)),
        ("With internship postings", sum(1 for c in companies if c.internship_listings)),
        ("Lead score 50+", sum(1 for c in companies if c.lead_score >= 50)),
    ]
    for i, (label, value) in enumerate(stats, start=3):
        ws.cell(row=i, column=1, value=label)
        ws.cell(row=i, column=2, value=value).font = Font(bold=True)

    def breakdown(start_col: int, title: str, counter: Counter) -> None:
        ws.cell(row=2, column=start_col, value=title).font = Font(bold=True, color="1E3A8A")
        for i, (key, count) in enumerate(counter.most_common(), start=3):
            ws.cell(row=i, column=start_col, value=key or "(unknown)")
            ws.cell(row=i, column=start_col + 1, value=count)

    breakdown(4, "By city", Counter(c.city for c in companies))
    breakdown(7, "By industry", Counter(c.industry for c in companies))
    for col, width in zip("ABCDEFGH", (28, 10, 3, 18, 8, 3, 26, 8)):
        ws.column_dimensions[col].width = width


def export_to_excel(companies: List[Company], cfg: ScraperConfig) -> Path:
    path = Path(cfg.output_dir) / cfg.excel_filename
    wb = Workbook()
    _write_leads(wb.active, companies)
    _write_openings(wb.create_sheet("Openings"), companies)
    _write_summary(wb.create_sheet("Summary"), companies)
    wb.save(path)
    logger.info("Wrote Excel export: %s (%d rows)", path, len(companies))
    return path
