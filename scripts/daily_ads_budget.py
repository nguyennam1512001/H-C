from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import google.auth
import requests
from google.auth.transport.requests import AuthorizedSession


GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v27.0")
META_API_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"
SHEET_ID = "1HDzv_lA1dO3bIJipXmNS08_hRIanK818wG7zDZEmBQc"
SHEET_TAB_ID = 92974869
SHEET_NAME = "Data gốc tải về"
VN_ZONE = ZoneInfo("Asia/Ho_Chi_Minh")
GOOGLE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
PAGE_SIZE = 500
STATUSES = ["ACTIVE", "PAUSED", "DELETED", "ARCHIVED", "IN_PROCESS", "WITH_ISSUES"]


def report_day() -> date:
    raw = os.environ.get("REPORT_DATE", "").strip()
    if not raw:
        return datetime.now(VN_ZONE).date() - timedelta(days=1)
    try:
        selected = date.fromisoformat(raw)
    except ValueError:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.") from None
    if selected.isoformat() != raw:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.")
    if selected > datetime.now(VN_ZONE).date():
        raise RuntimeError("REPORT_DATE cannot be in the future in Vietnam time.")
    if selected < datetime.now(VN_ZONE).date() - timedelta(days=90):
        raise RuntimeError("Budget history is limited to the most recent 90 days.")
    return selected


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing GitHub Actions secret: {name}.")
    return value


def api_get(
    url: str, params: dict[str, Any], token: str
) -> dict[str, Any]:
    try:
        response = requests.get(
            url, params={**params, "access_token": token}, timeout=60
        )
    except requests.RequestException:
        raise RuntimeError("Meta API request failed before returning a response.") from None
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError(f"Meta API returned non-JSON HTTP {response.status_code}.") from None
    if not response.ok or "error" in payload:
        error = payload.get("error", {})
        message = error.get("message", f"HTTP {response.status_code}")
        code = error.get("code")
        suffix = f" (code {code})" if code is not None else ""
        raise RuntimeError(f"Meta API error{suffix}: {message}")
    return payload


def paged_get(
    url: str, params: dict[str, Any], token: str
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        page_params = dict(params)
        if after:
            page_params["after"] = after
        payload = api_get(url, page_params, token)
        results.extend(payload.get("data", []))
        after = payload.get("paging", {}).get("cursors", {}).get("after")
        if not after or not payload.get("paging", {}).get("next"):
            break
    return results


def configured_account_ids() -> list[str]:
    raw_ids = required_env("META_AD_ACCOUNT_IDS")
    account_ids = [value.strip().removeprefix("act_") for value in raw_ids.split(",") if value.strip()]
    if not account_ids:
        raise RuntimeError("META_AD_ACCOUNT_IDS must contain at least one account ID.")
    if any(not account_id.isdigit() for account_id in account_ids):
        raise RuntimeError("META_AD_ACCOUNT_IDS must be comma-separated numeric account IDs.")
    if len(set(account_ids)) != len(account_ids):
        raise RuntimeError("META_AD_ACCOUNT_IDS contains duplicate account IDs.")
    return account_ids


def current_campaigns(account_id: str, token: str) -> list[dict[str, Any]]:
    url = f"{META_API_BASE}/act_{account_id}/campaigns"
    params = {
        "fields": "id,account_id,name,effective_status,daily_budget,lifetime_budget,created_time",
        "limit": PAGE_SIZE,
        "filtering": json.dumps(
            [
                {
                    "field": "effective_status",
                    "operator": "IN",
                    "value": STATUSES,
                }
            ]
        ),
    }
    return paged_get(url, params, token)


def delivered_campaign_ids(account_id: str, token: str, day: date) -> set[str]:
    params = {
        "level": "campaign",
        "fields": "campaign_id,spend",
        "time_range": json.dumps(
            {"since": day.isoformat(), "until": day.isoformat()}
        ),
        "limit": PAGE_SIZE,
    }
    campaigns = paged_get(
        f"{META_API_BASE}/act_{account_id}/insights", params, token
    )
    delivered: set[str] = set()
    for campaign in campaigns:
        try:
            spend = float(campaign.get("spend", 0) or 0)
        except (TypeError, ValueError):
            continue
        campaign_id = campaign.get("campaign_id")
        if campaign_id and spend > 0:
            delivered.add(str(campaign_id))
    return delivered


def campaign_budget(campaign: dict[str, Any]) -> Any:
    value = campaign.get("daily_budget")
    if value in (None, ""):
        value = campaign.get("lifetime_budget")
    if value in (None, ""):
        return ""
    try:
        numeric = float(value)
        return int(numeric) if numeric.is_integer() else numeric
    except (TypeError, ValueError):
        raise RuntimeError(
            f"Meta returned a non-numeric campaign budget for campaign {campaign.get('id', '')}."
        ) from None


def budget_rows(day: date, token: str) -> list[list[Any]]:
    rows: list[list[Any]] = []

    for account_id in configured_account_ids():
        campaigns = current_campaigns(account_id, token)
        spending_campaign_ids = delivered_campaign_ids(account_id, token, day)
        for campaign in campaigns:
            campaign_id = str(campaign.get("id", ""))
            if campaign_id not in spending_campaign_ids:
                continue
            status = (
                "active"
                if campaign.get("effective_status") == "ACTIVE"
                else "inactive"
            )
            rows.append(
                [
                    str(campaign.get("account_id") or account_id),
                    campaign_id,
                    campaign.get("name", ""),
                    status,
                    campaign_budget(campaign),
                ]
            )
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


def replace_budget_data(rows: list[list[Any]], day: date) -> None:
    requests_to_apply: list[dict[str, Any]] = [
        {
            "repeatCell": {
                "range": {
                    "sheetId": SHEET_TAB_ID,
                    "startRowIndex": 2,
                    "startColumnIndex": 2,
                    "endColumnIndex": 7,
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
                        "columnIndex": 2,
                    },
                    "rows": [
                        {"values": [cell_data(value) for value in row]} for row in rows
                    ],
                    "fields": "userEnteredValue",
                }
            }
        )
    session = google_session()
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}:batchUpdate"
    try:
        response = session.post(url, json={"requests": requests_to_apply}, timeout=60)
    except requests.RequestException:
        raise RuntimeError("Google Sheets request failed before returning a response.") from None
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.ok:
        message = payload.get("error", {}).get("message", f"HTTP {response.status_code}")
        raise RuntimeError(f"Google Sheets API error: {message}")
    print(
        f"Replaced {SHEET_NAME}!C3:G with {len(rows)} campaign budget rows "
        f"for {day.isoformat()}."
    )


def main() -> None:
    token = required_env("META_ACCESS_TOKEN")
    day = report_day()
    rows = budget_rows(day, token)
    replace_budget_data(rows, day)


if __name__ == "__main__":
    main()
