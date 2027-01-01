from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import google.auth
import requests
from google.auth.transport.requests import AuthorizedSession


GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v27.0")
META_API_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"
SHEET_ID = "1HDzv_lA1dO3bIJipXmNS08_hRIanK818wG7zDZEmBQc"
SHEET_NAME = "Data gốc tải về"
ACCOUNT_IDS = (
    "952384150924590",  # Yuni - TK 3 - Khương Duy
    "1832450927769191",  # Yuni - TK 1 - Khương Duy mess
    "1398261222150478",  # Yuni - TK 2 - Nam
    "1467042418618589",  # Yuni - TK 4 - Khương Duy
    "928651543616492",  # ZUZU BM-TK1
    "1567444718533000",  # Gubano - Test Agency KD - 12/2026
)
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


def sheet_request(
    session: AuthorizedSession, method: str, url: str, **kwargs: Any
) -> dict[str, Any]:
    response = session.request(method, url, timeout=60, **kwargs)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.ok:
        message = payload.get("error", {}).get("message", f"HTTP {response.status_code}")
        raise RuntimeError(f"Google Sheets API error: {message}")
    return payload


def replace_sheet_data(rows: list[list[Any]]) -> None:
    session = google_session()
    quoted_range = quote(f"'{SHEET_NAME}'!M3:U", safe="")
    base_url = f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}/values"
    sheet_request(
        session,
        "POST",
        f"{base_url}/{quoted_range}:clear",
        json={},
    )

    if not rows:
        print("No campaign rows returned; old values in M3:U were cleared.")
        return

    start_range = quote(f"'{SHEET_NAME}'!N3", safe="")
    sheet_request(
        session,
        "PUT",
        f"{base_url}/{start_range}",
        params={"valueInputOption": "RAW"},
        json={"majorDimension": "ROWS", "values": rows},
    )
    print(f"Wrote {len(rows)} campaign rows for {yesterday_vietnam()}.")


def main() -> None:
    token = os.environ.get("META_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("Missing GitHub Actions secret: META_ACCESS_TOKEN.")

    day = yesterday_vietnam()
    rows: list[list[Any]] = []
    for account_id in ACCOUNT_IDS:
        rows.extend(fetch_account_rows(account_id, day, token))

    replace_sheet_data(rows)


if __name__ == "__main__":
    main()
