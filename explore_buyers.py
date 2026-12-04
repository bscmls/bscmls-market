"""One-time check for the Buyer Migration page: finds the field(s) in the Trestle feed that hold the buyer's
home state, and reports how often they're filled in on closed residential sales in the 11 counties.
Writes buyers_profile.json (field names, fill rates and state counts only, no buyer names or listing details)."""
import json, os, re, datetime as dt
from collections import Counter
import requests

BASE = "https://api.cotality.com/trestle"
COUNTIES = ["Beaverhead", "Broadwater", "Deer Lodge", "Gallatin", "Granite", "Jefferson",
            "Madison", "Meagher", "Park", "Silver Bow", "Sweet Grass"]
SKIP = re.compile(r"(Agent|Office|Member|Key|Name|Phone|Email|MlsId|Fax|URL|Url|Timestamp)", re.I)

def token():
    r = requests.post(f"{BASE}/oidc/connect/token", data={
        "client_id": os.environ["TRESTLE_CLIENT_ID"], "client_secret": os.environ["TRESTLE_CLIENT_SECRET"],
        "grant_type": "client_credentials", "scope": "api"}, timeout=60)
    r.raise_for_status(); return r.json()["access_token"]

def main():
    tok = token(); H = {"Authorization": f"Bearer {tok}"}
    meta = requests.get(f"{BASE}/odata/$metadata", headers=H, timeout=180).text
    # every Property field whose name mentions the buyer, or a state/location that isn't the property's own
    names = sorted(set(re.findall(r'<Property Name="([^"]+)"', meta)))
    cand = [n for n in names if re.search(r"buyer|purchaser|origin|relocat", n, re.I) and not SKIP.search(n)]
    cand += [n for n in names if re.search(r"state", n, re.I) and n not in cand and n not in ("StateOrProvince",) and not SKIP.search(n)]
    out = {"generated": dt.date.today().isoformat(), "all_buyer_fields": [n for n in names if re.search(r"buyer", n, re.I)],
           "candidates": cand, "profile": {}, "errors": {}}
    since = dt.date(dt.date.today().year - 3, 1, 1).isoformat()
    county = "(" + " or ".join(f"CountyOrParish eq '{c}'" for c in COUNTIES) + ")"
    flt = f"StateOrProvince eq 'MT' and {county} and StandardStatus eq 'Closed' and PropertyType eq 'Residential' and CloseDate ge {since}"
    for f in cand:
        rows, url, params = [], f"{BASE}/odata/Property", {"$filter": flt, "$select": f"CloseDate,{f}", "$top": 1000}
        try:
            while url:
                r = requests.get(url, params=params, headers=H, timeout=120)
                if r.status_code != 200: raise RuntimeError(f"{r.status_code} {r.text[:200]}")
                j = r.json(); rows += j.get("value", []); url, params = j.get("@odata.nextLink"), None
        except Exception as e:
            out["errors"][f] = str(e)[:300]; continue
        vals = [r.get(f) for r in rows]
        filled = [v for v in vals if v not in (None, "", [], 0)]
        flat = []
        for v in filled: flat += [str(x) for x in v] if isinstance(v, list) else [str(v)]
        by_year = Counter(str(r.get("CloseDate"))[:4] for r in rows if r.get(f) not in (None, "", [], 0))
        out["profile"][f] = {"rows": len(rows), "fill_pct": round(len(filled) / max(1, len(rows)) * 100, 1),
                             "filled_by_close_year": dict(sorted(by_year.items())),
                             "values": Counter(flat).most_common(80)}
    with open("buyers_profile.json", "w") as fh:
        json.dump(out, fh, indent=1)
    print("Wrote buyers_profile.json:", len(cand), "candidate fields")

if __name__ == "__main__":
    main()
