"""
Market Lens — CSV & Excel (.xlsx) Research Exporter
"""
import csv
import io
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

EXPORT_COLUMNS = [
    ("ebay_item_id", "eBay Item ID"),
    ("title", "Product Title"),
    ("category_name", "Category (Home & Kitchen)"),
    ("price_usd", "Current Price (USD)"),
    ("shipping_cost_usd", "Shipping (USD)"),
    ("verified_sales_30d", "Verified Sales (30d)"),
    ("sales_data_status", "Sales Data Status"),
    ("active_listings_count", "Active Listings"),
    ("competition_level", "Competition Level"),
    ("demand_level", "Demand Level"),
    ("opportunity_score", "Opportunity Score (0-100)"),
    ("estimated_monthly_revenue", "Est. Monthly Revenue (USD)"),
    ("estimated_unit_profit", "Est. Unit Profit (USD)"),
    ("seller_username", "Seller Username"),
    ("seller_feedback_percent", "Seller Feedback (%)"),
    ("total_listing_sold_qty", "Live Sold Qty (getItem)"),
    ("lifetime_revenue_usd", "Total Sales Value (USD)"),
    ("tracked_delta_qty", "Observed Snapshot Delta"),
    ("item_web_url", "eBay Product Link"),
    ("last_researched_at", "Research Timestamp (UTC)"),
]


def _format_cell(val: Any, key: str) -> Any:
    if val is None:
        return "Unavailable" if key in {"verified_sales_30d", "estimated_monthly_revenue"} else ""
    return val


def generate_csv_bytes(products: List[Dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([label for _, label in EXPORT_COLUMNS])
    for prod in products:
        writer.writerow([_format_cell(prod.get(key), key) for key, _ in EXPORT_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")


def generate_xlsx_bytes(products: List[Dict[str, Any]], sheet_title: str = "Market Lens Research") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, color="1E293B")
    link_font = Font(name="Calibri", size=10, color="2563EB", underline="single")

    ws.append([label for _, label in EXPORT_COLUMNS])
    for col_idx in range(1, len(EXPORT_COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 26

    for row_idx, prod in enumerate(products, start=2):
        for col_idx, (key, _) in enumerate(EXPORT_COLUMNS, start=1):
            val = _format_cell(prod.get(key), key)
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = body_font
            if key == "item_web_url" and isinstance(val, str) and val.startswith("http"):
                cell.hyperlink = val
                cell.font = link_font
            elif key in {"price_usd", "shipping_cost_usd", "estimated_monthly_revenue", "estimated_unit_profit"} and isinstance(val, (int, float)):
                cell.number_format = "$#,##0.00"
                cell.alignment = Alignment(horizontal="right")
            elif key in {"opportunity_score", "seller_feedback_percent"} and isinstance(val, (int, float)):
                cell.number_format = "0.0"
                cell.alignment = Alignment(horizontal="right")

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    # Auto-size columns safely
    for col_idx, (key, label) in enumerate(EXPORT_COLUMNS, start=1):
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        if key == "title":
            ws.column_dimensions[col_letter].width = 48
        elif key == "item_web_url":
            ws.column_dimensions[col_letter].width = 36
        else:
            ws.column_dimensions[col_letter].width = max(len(label) + 4, 16)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
