"""Probe the Google Business Profile APIs: call every read endpoint that can say something about
Hari Lari once, and write what came back. Read-only: the script sends nothing but GET requests
(Google has no read-only scope, `business.manage` also allows edits).

    uv run --extra gcp python extraction/google_business/probe.py status
    uv run --extra gcp python extraction/google_business/probe.py auth-url
    uv run --extra gcp python extraction/google_business/probe.py exchange "<URL>"
    uv run --extra gcp python extraction/google_business/probe.py run

  status     is the project approved? (requests per minute: 0 = not yet, 300 = approved)
  auth-url   the link to open as the owner or a manager of the Business Profile
  exchange   store the refresh token in Secret Manager (secret `google-business-refresh-token`)
  run        write output/raw/<table>.json, output/schema.csv and output/probe_log.csv

The OAuth client is the one of the Drive upload, the refresh token is a separate one, so a
problem here cannot stop the reports. output/ is git-ignored and holds review texts and names:
Google allows storing API content for at most 30 days, so `run` empties it first.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from hari_lari_analytics.distribution import settings
from hari_lari_analytics.distribution.drive import TOKEN_URI
from hari_lari_analytics.distribution.drive_cli import (
    AUTH_URI,
    REDIRECT_URI,
    code_from,
    exchange_code,
)

PROJECT = "hari-lari"
SCOPE = "https://www.googleapis.com/auth/business.manage"
REFRESH_TOKEN = ("GOOGLE_BUSINESS_REFRESH_TOKEN", "google-business-refresh-token")

ACCOUNTS = "https://mybusinessaccountmanagement.googleapis.com/v1"
INFO = "https://mybusinessbusinessinformation.googleapis.com/v1"
PERFORMANCE = "https://businessprofileperformance.googleapis.com/v1"
REVIEWS = "https://businessprofilereviews.googleapis.com/v1alpha"
VERIFICATIONS = "https://mybusinessverifications.googleapis.com/v1"
PLACE_ACTIONS = "https://mybusinessplaceactions.googleapis.com/v1"
V4 = "https://mybusiness.googleapis.com/v4"  # visible only to approved projects

SERVICES = [
    "mybusinessaccountmanagement",
    "mybusinessbusinessinformation",
    "businessprofileperformance",
    "businessprofilereviews",
    "mybusinessverifications",
    "mybusinessplaceactions",
]
LOCATION_FIELDS = (
    "name,title,storeCode,languageCode,phoneNumbers,categories,storefrontAddress,websiteUri,"
    "regularHours,specialHours,moreHours,serviceArea,labels,latlng,openInfo,metadata,profile,"
    "relationshipData,serviceItems"
)
DAILY_METRICS = [
    "BUSINESS_IMPRESSIONS_DESKTOP_MAPS",
    "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH",
    "BUSINESS_IMPRESSIONS_MOBILE_MAPS",
    "BUSINESS_IMPRESSIONS_MOBILE_SEARCH",
    "BUSINESS_DIRECTION_REQUESTS",
    "CALL_CLICKS",
    "WEBSITE_CLICKS",
    "MESSAGING_CLICKS",
    "BUSINESS_BOOKINGS",
    "BUSINESS_FOOD_MENU_CLICKS",
    "BUSINESS_CONVERSATIONS",  # deprecated, asked for once to see what it returns
    "BUSINESS_FOOD_ORDERS",  # deprecated
]
MONTHS_BACK = 18  # the reach usually reported; the answer shows what this profile really has

OUT = Path(__file__).parent / "output"


def months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def date_params(prefix: str, day: date, *, with_day: bool = True) -> dict[str, int]:
    params = {f"{prefix}.year": day.year, f"{prefix}.month": day.month}
    if with_day:
        params[f"{prefix}.day"] = day.day
    return params


def endpoints(account: str, location: str, today: date) -> list[tuple[str, str, dict, str | None]]:
    """(table, url, query, key of the list to page through; None for a single object).
    `account` is `accounts/1`, `location` is `locations/2`."""
    start = months_before(today, MONTHS_BACK)
    v4 = f"{V4}/{account}/{location}"
    rows: list[tuple[str, str, dict, str | None]] = [
        ("location", f"{INFO}/{location}", {"readMask": LOCATION_FIELDS}, None),
        ("location_attributes", f"{INFO}/{location}/attributes", {}, None),
        ("location_google_updated", f"{INFO}/{location}:getGoogleUpdated",
         {"readMask": LOCATION_FIELDS}, None),
        ("location_admins", f"{ACCOUNTS}/{location}/admins", {}, "admins"),
        ("verifications", f"{VERIFICATIONS}/{location}/verifications", {}, "verifications"),
        ("voice_of_merchant", f"{VERIFICATIONS}/{location}/VoiceOfMerchantState", {}, None),
        ("place_action_links", f"{PLACE_ACTIONS}/{location}/placeActionLinks", {},
         "placeActionLinks"),
        ("daily_metrics", f"{PERFORMANCE}/{location}:fetchMultiDailyMetricsTimeSeries",
         {"dailyMetrics": DAILY_METRICS,
          **date_params("dailyRange.startDate", start),
          **date_params("dailyRange.endDate", today)}, None),
        ("review_summary", f"{REVIEWS}/{location}/reviewSummary", {}, None),
        ("reviews", f"{REVIEWS}/{location}/reviews", {"pageSize": 50}, "reviews"),
        ("reviews_v4", f"{v4}/reviews", {"pageSize": 50}, "reviews"),
        ("media", f"{v4}/media", {"pageSize": 100}, "mediaItems"),
        ("media_customers", f"{v4}/media/customers", {"pageSize": 100}, "mediaItems"),
        ("local_posts", f"{v4}/localPosts", {"pageSize": 100}, "localPosts"),
        ("food_menus", f"{v4}/foodMenus", {}, None),
    ]  # fmt: skip
    # One call per month: a longer range comes back as one sum per keyword.
    month = start
    while month <= today.replace(day=1):
        rows.append(
            (f"search_keywords_{month:%Y_%m}",
             f"{PERFORMANCE}/{location}/searchkeywords/impressions/monthly",
             {**date_params("monthlyRange.startMonth", month, with_day=False),
              **date_params("monthlyRange.endMonth", month, with_day=False), "pageSize": 100},
             "searchKeywordsCounts")
        )  # fmt: skip
        month = months_before(month, -1)
    return rows


class Client:
    def __init__(self, access_token: str):
        self.access_token = access_token

    def get(self, url: str, params: dict | None = None) -> tuple[int, dict]:
        query = urllib.parse.urlencode(params or {}, doseq=True)
        request = urllib.request.Request(
            f"{url}?{query}" if query else url,
            headers={"Authorization": f"Bearer {self.access_token}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            body = error.read().decode(errors="replace")
            try:
                return error.code, json.loads(body)
            except json.JSONDecodeError:
                return error.code, {"error": {"message": body[:300]}}

    def get_all(self, url: str, params: dict, list_key: str | None) -> tuple[int, dict]:
        """Every page of a list as one answer; a single object as it is."""
        status, payload = self.get(url, params)
        page = payload
        while list_key and status == 200 and page.get("nextPageToken"):
            status, page = self.get(url, {**params, "pageToken": page["nextPageToken"]})
            payload.setdefault(list_key, []).extend(page.get(list_key, []))
        payload.pop("nextPageToken", None)
        return status, page if status != 200 else payload


def access_token() -> str:
    body = urllib.parse.urlencode(
        {
            "client_id": settings.get_secret(settings.DRIVE_CLIENT_ID, PROJECT),
            "client_secret": settings.get_secret(settings.DRIVE_CLIENT_SECRET, PROJECT),
            "refresh_token": settings.get_secret(REFRESH_TOKEN, PROJECT),
            "grant_type": "refresh_token",
        }
    ).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URI, data=body), timeout=60) as r:
            return json.load(r)["access_token"]
    except urllib.error.HTTPError as error:
        detail = json.loads(error.read() or b"{}")
        raise RuntimeError(
            f"Google refused the refresh token: {detail.get('error_description')}"
        ) from None


def auth_url(client_id: str) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "select_account consent",  # the profile's owner may not be the Drive user
    }
    return f"{AUTH_URI}?{urllib.parse.urlencode(query)}"


def gcloud(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gcloud", *args, "--project", PROJECT],
        input=stdin, capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip


def store_refresh_token(token: str) -> None:
    name = REFRESH_TOKEN[1]
    if gcloud("secrets", "describe", name).returncode != 0:
        gcloud("secrets", "create", name, "--replication-policy", "automatic")
    out = gcloud("secrets", "versions", "add", name, "--data-file=-", stdin=token)
    if out.returncode != 0:
        raise RuntimeError(f"Could not store the secret {name}: {out.stderr.strip()[-300:]}")


def requests_per_minute(service: str) -> int:
    """The project's own limit. gcloud leaves the value out when it is 0."""
    out = subprocess.run(
        ["gcloud", "alpha", "services", "quota", "list", f"--service={service}.googleapis.com",
         f"--consumer=projects/{PROJECT}", "--format=json"],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    if out.returncode != 0:
        raise RuntimeError(f"No quota for {service}: {out.stderr.strip()[-300:]}")
    return parse_quota(json.loads(out.stdout))


def parse_quota(metrics: list[dict]) -> int:
    for metric in metrics:
        if metric["metric"].endswith("/default_requests"):
            for limit in metric["consumerQuotaLimits"]:
                if limit["unit"] == "1/min/{project}":
                    return int(limit["quotaBuckets"][0].get("effectiveLimit", 0))
    raise RuntimeError("The answer has no default_requests limit per minute")


def type_of(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    names = {int: "integer", float: "float", str: "string", list: "array", dict: "object"}
    return names.get(type(value), "null")


def flatten(table: str, value, rows: dict, prefix: str = "") -> None:
    """Every field that occurs in any record, with how often it is filled and one example."""
    if isinstance(value, dict):
        for key, inner in value.items():
            flatten(table, inner, rows, f"{prefix}.{key}" if prefix else key)
    elif isinstance(value, list) and value and isinstance(value[0], dict):
        for inner in value:
            flatten(table, inner, rows, f"{prefix}[]")
    else:
        example = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        row = rows.setdefault((table, prefix), [type_of(value), 0, example[:200]])
        row[1] += 1


def pick_location(client: Client) -> tuple[str, str, dict, dict]:
    status, accounts = client.get_all(f"{ACCOUNTS}/accounts", {}, "accounts")
    if status != 200:
        raise RuntimeError(f"accounts: {status} {accounts['error']['message']}")
    found = []
    for account in accounts.get("accounts", []):
        status, page = client.get_all(
            f"{INFO}/{account['name']}/locations",
            {"readMask": "name,title,metadata", "pageSize": 100},
            "locations",
        )
        if status != 200:
            raise RuntimeError(f"locations: {status} {page['error']['message']}")
        found += [(account["name"], loc) for loc in page.get("locations", [])]
    for account, loc in found:
        print(f"  {loc['title']} ({account}/{loc['name']})")
    names = {loc["name"] for _, loc in found}
    if len(names) != 1:
        raise RuntimeError(
            f"Expected one location, found {len(names)}: pass --location, or this Google user "
            "does not manage the profile"
        )
    account, loc = found[0]
    return account, loc["name"], accounts, loc


def run(location: str | None) -> None:
    client = Client(access_token())
    if location:
        account, _, name = location.partition("/locations/")
        name, accounts = f"locations/{name}", None
    else:
        account, name, accounts, _ = pick_location(client)
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "raw").mkdir(parents=True)
    fields: dict = {}
    log = []
    if accounts:
        flatten("accounts", accounts, fields)
    for table, url, params, list_key in endpoints(account, name, date.today()):
        status, payload = client.get_all(url, params, list_key)
        if status == 200:
            (OUT / "raw" / f"{table}.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False)
            )
            flatten("search_keywords" if table.startswith("search_keywords") else table,
                    payload, fields)  # fmt: skip
            count = len(payload.get(list_key, [])) if list_key else len(payload)
            note = f"{count} {list_key or 'fields'}"
        else:
            note = str(payload.get("error", {}).get("message", payload))[:200]
        log.append([table, status, note])
        print(f"{status}  {table}: {note}")
    with open(OUT / "schema.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["table_name", "column_name", "data_type", "filled", "example_value"])
        writer.writerows([*key, *row] for key, row in fields.items())
    with open(OUT / "probe_log.csv", "w", newline="") as f:
        csv.writer(f).writerows([["table", "http_status", "note"], *log])
    print(f"\n{len(fields)} columns -> {OUT / 'schema.csv'}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("auth-url")
    sub.add_parser("exchange").add_argument("redirected_url")
    sub.add_parser("run").add_argument("--location", help="accounts/<id>/locations/<id>")
    args = p.parse_args(argv)
    try:
        if args.command == "status":
            limits = {service: requests_per_minute(service) for service in SERVICES}
            for service, limit in limits.items():
                print(f"{limit:>4} requests/min  {service}")
            print("Approved." if all(limits.values()) else "Not approved yet.")
        elif args.command == "auth-url":
            print(auth_url(settings.get_secret(settings.DRIVE_CLIENT_ID, PROJECT)))
        elif args.command == "exchange":
            token = exchange_code(
                settings.get_secret(settings.DRIVE_CLIENT_ID, PROJECT),
                settings.get_secret(settings.DRIVE_CLIENT_SECRET, PROJECT),
                code_from(args.redirected_url),
            )
            if SCOPE not in token.get("scope", "").split() or not token.get("refresh_token"):
                raise RuntimeError("Business Profile access was not allowed; run auth-url again")
            store_refresh_token(token["refresh_token"])
            print("Saved. Next: probe.py run")
        else:
            run(args.location)
    except (RuntimeError, settings.MissingSecret) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
