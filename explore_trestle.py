"""One-time check of how BSCMLS data is set up in Trestle.
Writes trestle_profile.json: county spellings, Major/Minor Area setup, property type/subtype values,
and how often key fields are filled in. No listing-level data is saved, only counts."""
import json, os, datetime as dt
from collections import Counter, defaultdict
import requests

BASE = "https://api.cotality.com/trestle"
LAST_ERROR = []
FIELDS = ["StandardStatus", "PropertyType", "PropertySubType", "StateOrProvince", "CountyOrParish",
          "MLSAreaMajor", "MLSAreaMinor", "SubdivisionName", "ClosePrice", "ListPrice", "OriginalListPrice",
          "DaysOnMarket", "CumulativeDaysOnMarket", "LivingArea", "BuildingAreaTotal", "LotSizeAcres",
          "CloseDate", "ListingContractDate"]

def token():
    r = requests.post(f"{BASE}/oidc/connect/token", data={
        "client_id": os.environ["TRESTLE_CLIENT_ID"], "client_secret": os.environ["TRESTLE_CLIENT_SECRET"],
        "grant_type": "client_credentials", "scope": "api"}, timeout=60)
    print("token status", r.status_code); r.raise_for_status()
    return r.json()["access_token"]

def fetch(tok, flt, select):
    url, params, rows = f"{BASE}/odata/Property", {"$filter": flt, "$select": select, "$top": 1000}, []
    while url:
        r = requests.get(url, params=params, headers={"Authorization": f"Bearer {tok}"}, timeout=120)
        if r.status_code != 200:
            print("ERROR", r.status_code, r.text[:800]); LAST_ERROR[:] = [r.text]
            raise requests.HTTPError(f"{r.status_code}: {r.text[:300]}")
        j = r.json(); rows += j.get("value", []); url, params = j.get("@odata.nextLink"), None
    return rows

def main():
    tok = token()
    since = (dt.date.today() - dt.timedelta(days=730)).isoformat()
    # try the full field list; if a field is not in this feed, drop it and say so
    fields, missing = list(FIELDS), []
    while True:
        try:
            closed = fetch(tok, f"StandardStatus eq 'Closed' and CloseDate ge {since}", ",".join(fields)); break
        except requests.HTTPError:
            bad = next((f for f in fields if f in LAST_ERROR[0]), None) if LAST_ERROR else None
            if not bad: raise
            fields.remove(bad); missing.append(bad)
    active = fetch(tok, "StandardStatus eq 'Active' or StandardStatus eq 'Pending' or StandardStatus eq 'ActiveUnderContract'", ",".join(fields))
    rows = closed + active
    print(f"closed rows (last 24 months): {len(closed)}, active/pending rows: {len(active)}")

    by_state = Counter(r.get("StateOrProvince") for r in rows)
    by_county = Counter((r.get("StateOrProvince"), r.get("CountyOrParish")) for r in rows)
    areas = defaultdict(Counter); minors = defaultdict(Counter)
    for r in rows:
        if r.get("StateOrProvince") != "MT": continue
        c, a = r.get("CountyOrParish"), r.get("MLSAreaMajor")
        areas[c][a or "(blank)"] += 1
        minors[f"{c} | {a}"][r.get("MLSAreaMinor") or "(blank)"] += 1
    types = Counter(f'{r.get("PropertyType")} | {r.get("PropertySubType")}' for r in rows)
    filled = {f: round(sum(1 for r in closed if r.get(f) not in (None, "", 0)) / max(1, len(closed)) * 100, 1)
              for f in fields}
    out = {
        "generated": dt.date.today().isoformat(), "missing_fields": missing,
        "row_counts": {"closed_24mo": len(closed), "active_pending": len(active)},
        "states": by_state.most_common(),
        "counties": [[s, c, n] for (s, c), n in by_county.most_common()],
        "major_areas_by_county": {c: v.most_common() for c, v in sorted(areas.items(), key=lambda x: str(x[0]))},
        "minor_areas_by_major": {k: v.most_common(60) for k, v in sorted(minors.items())},
        "minor_area_fill_pct": round(sum(1 for r in rows if r.get("MLSAreaMinor")) / max(1, len(rows)) * 100, 1),
        "property_types": types.most_common(),
        "field_fill_pct_closed": filled,
    }
    with open("trestle_profile.json", "w") as f:
        json.dump(out, f, indent=1)
    print("Wrote trestle_profile.json")


if __name__ == "__main__":
    main()
