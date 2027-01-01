from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import google.auth
import requests
from google.auth.transport.requests import AuthorizedSession


VN_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
SHEET_ID = "1HDzv_lA1dO3bIJipXmNS08_hRIanK818wG7zDZEmBQc"
SHEET_TAB_ID = 92974869
SHEET_NAME = "Data gốc tải về"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
NHANH_API_URL = "https://pos.open.nhanh.vn/v3.0/order/list"
PAGE_SIZE = 100
EXCLUDED_SOURCES = {"Đơn tách", "Đơn đổi"}


def report_day() -> date:
    raw = os.environ.get("REPORT_DATE", "").strip()
    if not raw:
        return datetime.now(VN_ZONE).date() - timedelta(days=1)
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.") from None
    if day.isoformat() != raw:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.")
    if day > datetime.now(VN_ZONE).date():
        raise RuntimeError("REPORT_DATE cannot be in the future in Vietnam time.")
    if day < datetime.now(VN_ZONE).date() - timedelta(days=30):
        raise RuntimeError("Nhanh API only supports order date filters within 31 days.")
    return day


def timestamp_bounds(day: date) -> tuple[int, int]:
    start = datetime.combine(day, time.min, VN_ZONE)
    end = start + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp()) - 1


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing GitHub Actions secret: {name}.")
    return value


def fetch_orders(day: date) -> list[dict[str, Any]]:
    app_id = required_env("NHANH_APP_ID")
    access_token = required_env("NHANH_ACCESS_TOKEN")
    business_id = "230846"
    start_ts, end_ts = timestamp_bounds(day)
    orders: list[dict[str, Any]] = []
    next_page: Any = None

    while True:
        body: dict[str, Any] = {
            "filters": {"createdAtFrom": start_ts, "createdAtTo": end_ts},
            "paginator": {"size": PAGE_SIZE},
        }
        if next_page:
            body["paginator"]["next"] = next_page

        try:
            response = requests.post(
                NHANH_API_URL,
                params={"appId": app_id, "businessId": business_id},
                headers={
                    "Authorization": access_token,
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=60,
            )
        except requests.RequestException:
            raise RuntimeError("Nhanh API request failed before returning a response.") from None

        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError(f"Nhanh API returned non-JSON HTTP {response.status_code}.") from None

        if not response.ok or payload.get("code") != 1:
            code = payload.get("errorCode", response.status_code)
            message = payload.get("messages") or payload.get("message") or "Unknown API error"
            if isinstance(message, (dict, list)):
                message = json.dumps(message, ensure_ascii=False)
            raise RuntimeError(f"Nhanh API error ({code}): {message}")

        orders.extend(payload.get("data") or [])
        next_page = (payload.get("paginator") or {}).get("next")
        if not next_page:
            break

    return orders


def order_rows(orders: list[dict[str, Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for order in orders:
        channel = order.get("channel") or {}
        source = str(channel.get("trafficSource") or "").strip()
        if source in EXCLUDED_SOURCES:
            continue

        for product in order.get("products") or []:
            name = product.get("name") or ""
            price = product.get("price") or 0
            quantity = product.get("quantity") or 0
            discount = product.get("discount") or 0
            try:
                amount = float(price) * float(quantity) - float(discount)
            except (TypeError, ValueError):
                raise RuntimeError(
                    f"Nhanh returned invalid price, quantity, or discount for product {name!r}."
                ) from None
            rows.append([name, price, quantity, discount, amount, source])
    return rows


def google_session() -> AuthorizedSession:
    raw_credentials = required_env("GOOGLE_SERVICE_ACCOUNT_JSON")
    try:
        credentials_info = json.loads(raw_credentials)
        credentials, _ = google.auth.load_credentials_from_dict(
            credentials_info, scopes=[GOOGLE_SCOPE]
        )
    except (ValueError, TypeError, google.auth.exceptions.GoogleAuthError):
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is invalid.") from None
    return AuthorizedSession(credentials)


def cell_data(value: Any) -> dict[str, Any]:
    if value == "":
        return {}
    if isinstance(value, bool):
        return {"userEnteredValue": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def replace_sheet_data(rows: list[list[Any]], day: date) -> None:
    session = google_session()
    requests_to_apply: list[dict[str, Any]] = [
        {
            "repeatCell": {
                "range": {
                    "sheetId": SHEET_TAB_ID,
                    "startRowIndex": 2,
                    "startColumnIndex": 29,
                    "endColumnIndex": 35,
                },
                "cell": {},
                "fields": "userEnteredValue",
            }
        }
    ]
    if rows:
        requests_to_apply.append(
            {
                "updateCells": {
                    "start": {
                        "sheetId": SHEET_TAB_ID,
                        "rowIndex": 2,
                        "columnIndex": 29,
                    },
                    "rows": [
                        {"values": [cell_data(value) for value in row]} for row in rows
                    ],
                    "fields": "userEnteredValue",
                }
            }
        )

    url = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}:batchUpdate"
    response = session.post(url, json={"requests": requests_to_apply}, timeout=60)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.ok:
        message = payload.get("error", {}).get("message", f"HTTP {response.status_code}")
        raise RuntimeError(f"Google Sheets API error: {message}")

    print(f"Replaced {SHEET_NAME}!AD3:AI with {len(rows)} product rows for {day.isoformat()}.")


def main() -> None:
    day = report_day()
    orders = fetch_orders(day)
    rows = order_rows(orders)
    replace_sheet_data(rows, day)


if __name__ == "__main__":
    main()
