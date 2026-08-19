"""
Google Rank Tracker for ongraph.com
-------------------------------------
Reads keywords from keywords.txt, checks Google search results via the
Google Custom Search JSON API, finds the ranking position of TARGET_DOMAIN
(searching up to MAX_RESULTS results / MAX_PAGES pages), and writes the
results (with today's date) as a new column into a Google Sheet.

Environment variables required (set as GitHub Secrets in Actions):
    GOOGLE_API_KEY        - Google Custom Search API key
    GOOGLE_CX             - Custom Search Engine ID
    GOOGLE_SHEET_ID        - Target Google Sheet ID
    GOOGLE_SERVICE_ACCOUNT_JSON - full JSON content of the service account key

Free tier note: Google Custom Search API allows 100 queries/day free.
Each "page" of 10 results = 1 query. By default this script checks only
the top 10 results (1 query per keyword), so 72 keywords = 72 queries/day
- safely within the free cap. See MAX_PAGES below if you ever want to
check deeper (requires enabling paid quota).
"""

import os
import json
import time
import datetime
import requests
import gspread
from google.oauth2.service_account import Credentials

# ---------- Config ----------
TARGET_DOMAIN = "ongraph.com"

# IMPORTANT - Free tier quota math:
# Google Custom Search JSON API free tier = 100 queries/day TOTAL.
# Each "page" of results = 1 query. With 72 keywords, checking only the
# top 10 results (1 page / 1 query per keyword) = 72 queries/day, which
# fits comfortably. Checking deeper (e.g. top 100 = 10 pages) would need
# up to 720 queries/day in the worst case - way past the free cap - and
# would require a paid quota (~$5 per 1000 extra queries).
# Keep MAX_PAGES=1 to stay 100% free. Raise it only if you enable billing
# on the Custom Search API in Google Cloud Console.
MAX_PAGES = 1            # 1 page = top 10 results only (free-tier safe)
RESULTS_PER_PAGE = 10
KEYWORDS_FILE = "keywords.txt"
SHEET_WORKSHEET_NAME = "Rankings"
REQUEST_DELAY_SECONDS = 1  # be polite to the API

API_KEY = os.environ["GOOGLE_API_KEY"]
CX = os.environ["GOOGLE_CX"]
SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
SERVICE_ACCOUNT_JSON = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]

SEARCH_URL = "https://www.googleapis.com/customsearch/v1"


def load_keywords(path):
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def get_ranking_position(keyword):
    """
    Queries Google Custom Search for `keyword`, paging through results
    until TARGET_DOMAIN is found or MAX_PAGES is exhausted.
    Returns the position (1-based) or None if not found in top (MAX_PAGES*10).
    """
    for page in range(MAX_PAGES):
        start_index = page * RESULTS_PER_PAGE + 1
        params = {
            "key": API_KEY,
            "cx": CX,
            "q": keyword,
            "start": start_index,
            "num": RESULTS_PER_PAGE,
        }
        try:
            resp = requests.get(SEARCH_URL, params=params, timeout=15)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"  ERROR fetching '{keyword}' page {page + 1}: {e}")
            return "Error"

        data = resp.json()
        items = data.get("items", [])

        for i, item in enumerate(items):
            link = item.get("link", "")
            if TARGET_DOMAIN in link:
                return start_index + i  # absolute position

        # No more results at all -> stop early
        if "nextPage" not in data.get("queries", {}):
            break

        time.sleep(REQUEST_DELAY_SECONDS)

    return None  # not found in top MAX_PAGES*RESULTS_PER_PAGE


def get_worksheet():
    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds_dict = json.loads(SERVICE_ACCOUNT_JSON)
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    sh = client.open_by_key(SHEET_ID)

    try:
        ws = sh.worksheet(SHEET_WORKSHEET_NAME)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=SHEET_WORKSHEET_NAME, rows=200, cols=100)
        ws.update_acell("A1", "Keyword")

    return ws


def write_results(ws, keywords, results):
    today = datetime.date.today().isoformat()

    existing = ws.get_all_values()
    header = existing[0] if existing else ["Keyword"]
    existing_keywords = [row[0] for row in existing[1:]] if len(existing) > 1 else []

    # Add today's date as a new column header
    if today in header:
        col_index = header.index(today) + 1
    else:
        col_index = len(header) + 1
        ws.update_cell(1, col_index, today)

    # Ensure every keyword has a row; append new keywords at the bottom
    keyword_to_row = {kw: idx + 2 for idx, kw in enumerate(existing_keywords)}
    next_row = len(existing_keywords) + 2

    updates = []
    for kw in keywords:
        if kw not in keyword_to_row:
            ws.update_cell(next_row, 1, kw)
            keyword_to_row[kw] = next_row
            next_row += 1

        row = keyword_to_row[kw]
        value = results.get(kw)
        max_checked = MAX_PAGES * RESULTS_PER_PAGE
        display_value = value if value is not None else f"Not in top {max_checked}"
        updates.append({
            "range": gspread.utils.rowcol_to_a1(row, col_index),
            "values": [[display_value]],
        })

    if updates:
        ws.batch_update(updates)


def main():
    keywords = load_keywords(KEYWORDS_FILE)
    print(f"Loaded {len(keywords)} keywords.")

    results = {}
    for i, kw in enumerate(keywords, 1):
        print(f"[{i}/{len(keywords)}] Checking: {kw}")
        position = get_ranking_position(kw)
        results[kw] = position
        max_checked = MAX_PAGES * RESULTS_PER_PAGE
        print(f"  -> {'Position ' + str(position) if position else f'Not found in top {max_checked}'}")
        time.sleep(REQUEST_DELAY_SECONDS)

    print("Writing results to Google Sheet...")
    ws = get_worksheet()
    write_results(ws, keywords, results)
    print("Done.")


if __name__ == "__main__":
    main()
