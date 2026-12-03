"""One-time check for the Home Features page: how often home-feature fields are filled in on closed
residential and land sales in the 11 counties. Writes features_profile.json (counts only, no listing details)."""
import json, os, datetime as dt
from collections import Counter
import requests

BASE = "https://api.cotality.com/trestle"
COUNTIES = ["Beaverhead", "Broadwater", "Deer Lodge", "Gallatin", "Granite", "Jefferson",
            "Madison", "Meagher", "Park", "Silver Bow", "Sweet Grass"]
FIELDS = ["PropertyType", "PropertySubType", "BedroomsTotal", "BathroomsTotalInteger", "BathroomsFull",
          "BathroomsHalf", "LivingArea", "BuildingAreaTotal", "AboveGradeFinishedArea", "LotSizeAcres",
          "LotSizeSquareFeet", "YearBuilt", "NewConstructionYN", "GarageSpaces", "GarageYN", "StoriesTotal",
          "Levels", "Basement", "Heating", "Cooling", "FireplaceYN", "View", "WaterfrontYN", "Fencing",
          "AssociationYN", "AssociationFee", "AssociationFeeFrequency", "HorseYN", "Sewer", "WaterSource",
          "Utilities", "ArchitecturalStyle", "ClosePrice"]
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
            raise requests.HTTPError(str(r.status_code))
        j = r.json(); rows += j.get("value", []); url, params = j.get("@odata.nextLink"), None
    return rows

def main():
    tok = token()
    since = (dt.date.today() - dt.timedelta(days=3*365)).isoformat()
    county = "(" + " or ".join(f"CountyOrParish eq '{c}'" for c in COUNTIES) + ")"
    flt = f"StateOrProvince eq 'MT' and {county} and StandardStatus eq 'Closed' and CloseDate ge {since}"
    fields, missing = list(FIELDS), []
    while True:   # drop any field this feed doesn't have, and report it
        try:
            rows = fetch(tok, flt, ",".join(fields)); break
        except requests.HTTPError:
            bad = next((f for f in fields if LAST_ERROR and f in LAST_ERROR[0]), None)
            if not bad: raise
            fields.remove(bad); missing.append(bad)
    out = {"generated": dt.date.today().isoformat(), "missing_fields": missing, "by_type": {}}
    for ptype in ("Residential", "Land"):
        grp = [r for r in rows if r.get("PropertyType") == ptype]
        info = {"rows": len(grp), "fill_pct": {}, "values": {}}
        for f in fields:
            vals = [r.get(f) for r in grp]
            info["fill_pct"][f] = round(sum(1 for v in vals if v not in (None, "", [], 0)) / max(1, len(grp)) * 100, 1)
            flat = []
            for v in vals:
                if isinstance(v, list): flat += [str(x) for x in v]
                elif v not in (None, ""): flat.append(str(v) if not isinstance(v, float) else str(round(v)))
            c = Counter(flat)
            if len(c) <= 40: info["values"][f] = c.most_common(40)
            else: info["values"][f] = f"{len(c)} distinct values"
        out["by_type"][ptype] = info
    with open("features_profile.json", "w") as f:
        json.dump(out, f, indent=1)
    print("Wrote features_profile.json")

if __name__ == "__main__":
    main()
