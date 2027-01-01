from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import quote

import google.auth
import requests
from google.auth.transport.requests import AuthorizedSession


SHEET_ID = "1HDzv_lA1dO3bIJipXmNS08_hRIanK818wG7zDZEmBQc"
SHEET_NAME = "Report ADS-Nhanh"
SOURCE_FIRST_ROW = 4
SOURCE_RANGE = f"'{SHEET_NAME}'!AB{SOURCE_FIRST_ROW}:AR"
DEST_COLUMN = "AV"
DEST_FIRST_ROW = 4
DEST_WIDTH = 17
GOOGLE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"


def google_session() -> AuthorizedSession:
    raw_credentials = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw_credentials:
        raise RuntimeError("Missing GitHub Actions secret: GOOGLE_SERVICE_ACCOUNT_JSON.")
    try:
        credentials_info = json.loads(raw_credentials)
        credentials, _ = google.auth.load_credentials_from_dict(
            credentials_info, scopes=[GOOGLE_SCOPE]
        )
    except (ValueError, TypeError, google.auth.exceptions.GoogleAuthError):
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is invalid.") from None
    return AuthorizedSession(credentials)


def request_json(
    session: AuthorizedSession, method: str, url: str, **kwargs: Any
) -> dict[str, Any]:
    try:
        response = session.request(method, url, timeout=60, **kwargs)
    except requests.RequestException:
        raise RuntimeError("Google Sheets API request failed before returning a response.") from None
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.ok:
        message = payload.get("error", {}).get("message", f"HTTP {response.status_code}")
        raise RuntimeError(f"Google Sheets API error: {message}")
    return payload


def sheet_values_url(range_name: str) -> str:
    encoded_range = quote(range_name, safe="")
    return f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}/values/{encoded_range}"


def read_values(session: AuthorizedSession, range_name: str) -> list[list[Any]]:
    payload = request_json(
        session,
        "GET",
        sheet_values_url(range_name),
        params={"valueRenderOption": "UNFORMATTED_VALUE"},
    )
    return payload.get("values", [])


def append_values(session: AuthorizedSession) -> int:
    source_rows = read_values(session, SOURCE_RANGE)
    last_source_index = -1
    for index, row in enumerate(source_rows):
        if any(value not in (None, "") for value in row):
            last_source_index = index
    if last_source_index < 0:
        print(f"No values found in {SOURCE_RANGE}; nothing to append.")
        return 0

    rows_to_append = source_rows[: last_source_index + 1]
    normalized_rows = [
        (row + [""] * DEST_WIDTH)[:DEST_WIDTH] for row in rows_to_append
    ]

    destination_values = read_values(session, f"'{SHEET_NAME}'!{DEST_COLUMN}:{DEST_COLUMN}")
    last_destination_row = 0
    for index, row in enumerate(destination_values, start=1):
        if row and row[0] not in (None, ""):
            last_destination_row = index
    start_row = max(DEST_FIRST_ROW, last_destination_row + 1)
    end_row = start_row + len(normalized_rows) - 1
    target_range = f"'{SHEET_NAME}'!{DEST_COLUMN}{start_row}:BL{end_row}"

    request_json(
        session,
        "PUT",
        sheet_values_url(target_range),
        params={"valueInputOption": "RAW"},
        json={"majorDimension": "ROWS", "values": normalized_rows},
    )
    print(
        f"Appended {len(normalized_rows)} value rows from {SHEET_NAME}!AB{SOURCE_FIRST_ROW}:AR"
        f" to {SHEET_NAME}!{DEST_COLUMN}{start_row}:BL{end_row}."
    )
    return len(normalized_rows)


def main() -> None:
    append_values(google_session())


if __name__ == "__main__":
    main()
