from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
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
GOOGLE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
ACTION_COMMENT = "comment"
ACTION_MESSAGE = "onsite_conversion.messaging_conversation_started_7d"
ACTION_PURCHASE = "omni_purchase"


def api_get(url: str, params: dict[str, Any], token: str) -> dict[str, Any]:
    query = {**params, "access_token": token}
    try:
        response = requests.get(url, params=query, timeout=60)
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


def paged_get(url: str, params: dict[str, Any], token: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page_params = dict(params)
        if cursor:
            page_params["after"] = cursor
        payload = api_get(url, page_params, token)
        results.extend(payload.get("data", []))
        cursor = payload.get("paging", {}).get("cursors", {}).get("after")
        if not cursor or not payload.get("paging", {}).get("next"):
            break
    return results


def action_count(actions: list[dict[str, Any]], action_type: str) -> int | float | str:
    for action in actions:
        if action.get("action_type") == action_type:
            try:
                value = float(action.get("value", 0))
            except (TypeError, ValueError):
                return ""
            return int(value) if value.is_integer() else value
    return ""


def yesterday_vietnam() -> str:
    now = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
    return (now.date() - timedelta(days=1)).isoformat()


def selected_report_day_vietnam() -> str:
    raw_day = os.environ.get("REPORT_DATE", "").strip()
    if not raw_day:
        return yesterday_vietnam()

    try:
        selected = datetime.strptime(raw_day, "%Y-%m-%d").date()
    except ValueError:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.") from None
    if selected.isoformat() != raw_day:
        raise RuntimeError("REPORT_DATE must use YYYY-MM-DD format.")

    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    if selected > today:
        raise RuntimeError("REPORT_DATE cannot be in the future in Vietnam time.")
    return selected.isoformat()


def ensure_vietnam_timezone(account_id: str, day: str, token: str) -> None:
    payload = api_get(
        f"{META_API_BASE}/act_{account_id}",
        {"fields": "timezone_name"},
        token,
    )
    account_timezone = payload.get("timezone_name")
    if not account_timezone:
        raise RuntimeError(f"Meta did not return a timezone for ad account {account_id}.")

    try:
        account_zone = ZoneInfo(account_timezone)
    except Exception:
        raise RuntimeError(
            f"Meta returned unknown timezone {account_timezone!r} for ad account {account_id}."
        ) from None

    report_date = datetime.strptime(day, "%Y-%m-%d").date()
    vietnam_zone = ZoneInfo("Asia/Ho_Chi_Minh")
    for boundary_date in (report_date, report_date + timedelta(days=1)):
        account_offset = datetime.combine(
            boundary_date, datetime.min.time(), account_zone
        ).utcoffset()
        vietnam_offset = datetime.combine(
            boundary_date, datetime.min.time(), vietnam_zone
        ).utcoffset()
        if account_offset != vietnam_offset:
            raise RuntimeError(
                f"Ad account {account_id} uses timezone {account_timezone!r}, whose "
                f"UTC offset differs from Vietnam at the boundary of {day}."
            )


def fetch_campaign_statuses(account_id: str, token: str) -> dict[str, str]:
    url = f"{META_API_BASE}/act_{account_id}/campaigns"
    params = {
        "fields": "id,effective_status",
        "limit": 500,
        "filtering": json.dumps(
            [
                {
                    "field": "effective_status",
                    "operator": "IN",
                    "value": [
                        "ACTIVE",
                        "PAUSED",
                        "DELETED",
                        "ARCHIVED",
                        "IN_PROCESS",
                        "WITH_ISSUES",
                    ],
                }
            ]
        ),
    }
    campaigns = paged_get(url, params, token)
    return {
        campaign["id"]: (
            "active" if campaign.get("effective_status") == "ACTIVE" else "inactive"
        )
        for campaign in campaigns
        if campaign.get("id")
    }


def fetch_account_rows(account_id: str, day: str, token: str) -> list[list[Any]]:
    ensure_vietnam_timezone(account_id, day, token)
    statuses = fetch_campaign_statuses(account_id, token)
    url = f"{META_API_BASE}/act_{account_id}/insights"
    params = {
        "level": "campaign",
        "fields": "account_id,campaign_id,campaign_name,spend,actions",
        "time_range": json.dumps({"since": day, "until": day}),
        "limit": 500,
    }
    insights = paged_get(url, params, token)

    rows: list[list[Any]] = []
    for item in insights:
        campaign_id = str(item.get("campaign_id", ""))
        if not campaign_id:
            continue
        try:
            spend = float(item.get("spend", 0))
        except (TypeError, ValueError):
            spend = 0.0
        actions = item.get("actions") or []
        rows.append(
            [
                str(item.get("account_id", account_id)),
                campaign_id,
                item.get("campaign_name", ""),
                statuses.get(campaign_id, "inactive"),
                spend,
                action_count(actions, ACTION_COMMENT),
                action_count(actions, ACTION_MESSAGE),
                action_count(actions, ACTION_PURCHASE),
            ]
        )

    return sorted(rows, key=lambda row: (-float(row[4]), str(row[1])))


def google_session() -> AuthorizedSession:
    raw_credentials = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not raw_credentials:
        raise RuntimeError("Missing GitHub Actions secret: GOOGLE_SERVICE_ACCOUNT_JSON.")
    try:
        credentials_info = json.loads(raw_credentials)
        credentials, _ = google.auth.load_credentials_from_dict(
            credentials_info, scopes=[GOOGLE_SCOPE]
        )
    except (ValueError, TypeError, google.auth.exceptions.GoogleAuthError) as exc:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is invalid.") from exc
    return AuthorizedSession(credentials)


def cell_data(value: Any) -> dict[str, Any]:
    if value == "":
        return {}
    if isinstance(value, bool):
        return {"userEnteredValue": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def replace_sheet_data(rows: list[list[Any]], day: str) -> None:
    session = google_session()
    requests_to_apply: list[dict[str, Any]] = [
        {
            "repeatCell": {
                "range": {
                    "sheetId": SHEET_TAB_ID,
                    "startRowIndex": 2,
                    "startColumnIndex": 12,
                    "endColumnIndex": 21,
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
                        "columnIndex": 13,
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

    if rows:
        print(f"Wrote {len(rows)} campaign rows for {day}.")
    else:
        print(f"No campaign rows returned for {day}; old values in M3:U were cleared.")


def configured_account_ids() -> list[str]:
    raw_ids = os.environ.get("META_AD_ACCOUNT_IDS", "")
    account_ids = [value.strip() for value in raw_ids.split(",") if value.strip()]
    if not account_ids:
        raise RuntimeError("Missing GitHub Actions secret: META_AD_ACCOUNT_IDS.")
    if any(not account_id.isdigit() for account_id in account_ids):
        raise RuntimeError("META_AD_ACCOUNT_IDS must be comma-separated numeric account IDs.")
    if len(set(account_ids)) != len(account_ids):
        raise RuntimeError("META_AD_ACCOUNT_IDS contains duplicate account IDs.")
    return account_ids


def main() -> None:
    token = os.environ.get("META_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("Missing GitHub Actions secret: META_ACCESS_TOKEN.")

    account_ids = configured_account_ids()
    day = selected_report_day_vietnam()
    rows: list[list[Any]] = []
    for account_id in account_ids:
        rows.extend(fetch_account_rows(account_id, day, token))

    replace_sheet_data(rows, day)


if __name__ == "__main__":
    main()
