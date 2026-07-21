"""
export.py
=========
Writes the final list of `Company` records to `companies.xlsx` and
`companies.csv` in the configured output directory.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from company import Company
from config import ScraperConfig
from logger import get_logger

logger = get_logger(__name__)

COLUMNS = [
    "Company", "Website", "City", "Industry", "Email", "All Emails Found",
    "Phone", "LinkedIn", "Careers", "Internship Probability",
    "Open Positions", "Internship Listings", "Technologies", "Notes",
    "Status", "First Seen", "Last Seen", "Date Crawled",
]


def export_to_csv(companies: List[Company], cfg: ScraperConfig) -> Path:
    path = Path(cfg.output_dir) / cfg.csv_filename
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for company in companies:
            writer.writerow(company.to_row())
    logger.info("Wrote CSV export: %s (%d rows)", path, len(companies))
    return path


def export_to_excel(companies: List[Company], cfg: ScraperConfig) -> Path:
    path = Path(cfg.output_dir) / cfg.excel_filename
    wb = Workbook()
    ws = wb.active
    ws.title = "Companies"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws.append(COLUMNS)
    for col_idx in range(1, len(COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for company in companies:
        row = company.to_row()
        ws.append([row[col] for col in COLUMNS])

    # Autofit-ish column widths.
    for col_idx, column_name in enumerate(COLUMNS, start=1):
        max_len = max(
            [len(column_name)] + [len(str(row.get(column_name, ""))) for row in (c.to_row() for c in companies)]
        )
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 2, 12), 60)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    wb.save(path)
    logger.info("Wrote Excel export: %s (%d rows)", path, len(companies))
    return path
