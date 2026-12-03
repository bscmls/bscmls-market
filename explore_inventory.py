"""One-time check for Market Pulse: are the listing date fields needed to rebuild month-end
active inventory filled in? Writes inventory_profile.json (counts only, no listing details)."""
import json, os, datetime as dt
from collections import Counter, defaultdict
import requests

BASE = "https://api.cotality.com/trestle"
COUNTIES = ["Beaverhead", "Broadwater", "Deer Lodge", "Gallatin", "Granite", "Jefferson",
            "Madison", "Meagher", "Park", "Silver Bow", "Sweet Grass"]
DATES = ["ListingContractDate", "OnMarketDate", "OffMarketDate", "PurchaseContractDate", "CloseDate",
         "ExpirationDate", "WithdrawnDate", "CancellationDate", "StatusChangeTimestamp",
         "OriginalEntryTimestamp", "ModificationTimestamp"]
OTHER = ["StandardStatus", "MlsStatus", "PropertyType", "PropertySubType", "CountyOrParish",
         "ListPrice", "OriginalListPrice", "DaysOnMarket", "CumulativeDaysOnMarket"]
LAST_ERROR = []

def token():
    r = requests.post(f"{BASE}/oidc/connect/token", data={
        "client_id": os.environ["TRESTLE_CLIENT_ID"], "client_secret": os.environ["TRESTLE_CLIENT_SECRET"],
        "grant_type": "client_credentials", "scope": "api"}, timeout=60)
    r.raise_for_status(); return r.json()["access_token"]

def fetch(tok, flt, select):
    url, params, rows = f"{BASE}/odata/Property", {"$filter": flt, "$select": select, "$top": 1000}, []
    while url:
        r = requests.get(url, params=params, headers={"Authorization": f"Bearer {tok}"}, timeout=120)
        if r.status_code != 200:
            print("ERROR", r.status_code, r.text[:600]); LAST_ERROR[:] = [r.text]
            raise requests.HTTPError(f"{r.status_code}")
        j = r.json(); rows += j.get("value", []); url, params = j.get("@odata.nextLink"), None
    return rows

def main():
    tok = token()
    since = (dt.date.today() - dt.timedelta(days=3*365 + 60)).isoformat()
    county = "(" + " or ".join(f"CountyOrParish eq '{c}'" for c in COUNTIES) + ")"
    flt = f"StateOrProvince eq 'MT' and {county} and ListingContractDate ge {since}"
    fields, missing = DATES + OTHER, []
    while True:   # drop any field this feed doesn't have, and report it
        try:
            rows = fetch(tok, flt, ",".join(fields)); break
        except requests.HTTPError:
            bad = next((f for f in fields if LAST_ERROR and f in LAST_ERROR[0]), None)
            if not bad: raise
            fields.remove(bad); missing.append(bad)
    # listings still active today that started before the window (needed for early month-end counts)
    older = fetch(tok, f"StateOrProvince eq 'MT' and {county} and ListingContractDate lt {since} and "
                       f"(StandardStatus eq 'Active' or StandardStatus eq 'ActiveUnderContract' or StandardStatus eq 'Pending')",
                  "StandardStatus")
    by_status = Counter(r.get("StandardStatus") for r in rows)
    fill = defaultdict(dict)
    for st in by_status:
        grp = [r for r in rows if r.get("StandardStatus") == st]
        for f in fields:
            fill[st][f] = round(sum(1 for r in grp if r.get(f) not in (None, "")) / len(grp) * 100, 1)
    mls_status = Counter(f'{r.get("StandardStatus")} | {r.get("MlsStatus")}' for r in rows)
    out = {"generated": dt.date.today().isoformat(), "window_start": since, "missing_fields": missing,
           "rows": len(rows), "older_still_open": len(older), "by_status": by_status.most_common(),
           "standard_vs_mls_status": mls_status.most_common(), "fill_pct_by_status": fill}
    with open("inventory_profile.json", "w") as f:
        json.dump(out, f, indent=1)
    print("Wrote inventory_profile.json:", len(rows), "listings")

if __name__ == "__main__":
    main()
