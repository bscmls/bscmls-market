"""One-time check for the Listing Outcomes page: how listings leave the market (sold, expired, withdrawn,
canceled), whether the dates and price-change fields are filled in, and whether relists can be matched.
Writes outcomes_profile.json (counts and percentages only, no addresses or listing details)."""
import json, os, datetime as dt
from collections import Counter, defaultdict
import requests

BASE = "https://api.cotality.com/trestle"
COUNTIES = ["Beaverhead", "Broadwater", "Deer Lodge", "Gallatin", "Granite", "Jefferson",
            "Madison", "Meagher", "Park", "Silver Bow", "Sweet Grass"]
FIELDS = ["ListingKey", "StandardStatus", "MlsStatus", "PropertyType", "PropertySubType", "CountyOrParish",
          "OnMarketDate", "ListingContractDate", "OffMarketDate", "ExpirationDate", "WithdrawnDate",
          "CancellationDate", "CloseDate", "PurchaseContractDate", "StatusChangeTimestamp",
          "OriginalListPrice", "ListPrice", "PreviousListPrice", "PriceChangeTimestamp", "ClosePrice",
          "DaysOnMarket", "CumulativeDaysOnMarket", "ParcelNumber", "UnparsedAddress", "ModificationTimestamp"]
LAST_ERROR = []

def token():
    r = requests.post(f"{BASE}/oidc/connect/token", data={
        "client_id": os.environ["TRESTLE_CLIENT_ID"], "client_secret": os.environ["TRESTLE_CLIENT_SECRET"],
        "grant_type": "client_credentials", "scope": "api"}, timeout=60)
    r.raise_for_status(); return r.json()["access_token"]

def fetch(tok, flt, select, resource="Property"):
    url, params, rows = f"{BASE}/odata/{resource}", {"$filter": flt, "$select": select, "$top": 1000}, []
    while url:
        r = requests.get(url, params=params, headers={"Authorization": f"Bearer {tok}"}, timeout=120)
        if r.status_code != 200:
            print("ERROR", r.status_code, r.text[:600]); LAST_ERROR[:] = [r.text]
            raise requests.HTTPError(str(r.status_code))
        j = r.json(); rows += j.get("value", []); url, params = j.get("@odata.nextLink"), None
    return rows

def probe(tok, resource):
    """Does the feed offer a listing-history resource? Report status and field names only."""
    try:
        r = requests.get(f"{BASE}/odata/{resource}", params={"$top": 1},
                         headers={"Authorization": f"Bearer {tok}"}, timeout=60)
        if r.status_code != 200: return {"status": r.status_code}
        v = r.json().get("value", [])
        return {"status": 200, "fields": sorted(v[0].keys()) if v else []}
    except Exception as e:
        return {"status": "error", "detail": str(e)[:200]}

def day(s):
    try: return dt.date.fromisoformat(str(s)[:10])
    except Exception: return None

def main():
    tok = token()
    since = (dt.date.today() - dt.timedelta(days=3*365)).isoformat()
    county = "(" + " or ".join(f"CountyOrParish eq '{c}'" for c in COUNTIES) + ")"
    flt = f"StateOrProvince eq 'MT' and {county} and ListingContractDate ge {since}"
    fields, missing = list(FIELDS), []
    while True:   # drop any field this feed doesn't have, and report it
        try:
            rows = fetch(tok, flt, ",".join(fields)); break
        except requests.HTTPError:
            bad = next((f for f in fields if LAST_ERROR and f in LAST_ERROR[0]), None)
            if not bad: raise
            fields.remove(bad); missing.append(bad)

    out = {"generated": dt.date.today().isoformat(), "since": since, "rows": len(rows), "missing_fields": missing,
           "standard_status": Counter(r.get("StandardStatus") for r in rows).most_common(),
           "mls_status": Counter(f"{r.get('StandardStatus')} / {r.get('MlsStatus')}" for r in rows).most_common(60),
           "by_status": {}, "price_changes": {}, "relists": {}, "history_resources": {}}

    # Field fill rates for each way a listing can end
    for st in ("Closed", "Expired", "Withdrawn", "Canceled"):
        grp = [r for r in rows if r.get("StandardStatus") == st]
        out["by_status"][st] = {"rows": len(grp), "by_type": Counter(r.get("PropertyType") for r in grp).most_common(),
            "fill_pct": {f: round(sum(1 for r in grp if r.get(f) not in (None, "", 0)) / max(1, len(grp)) * 100, 1)
                         for f in fields}}

    # Price cuts: how often original list price differs from final list price, by outcome
    for st in ("Closed", "Expired", "Withdrawn", "Canceled"):
        grp = [r for r in rows if r.get("StandardStatus") == st and r.get("OriginalListPrice") and r.get("ListPrice")]
        cut = [r for r in grp if r["ListPrice"] < r["OriginalListPrice"]]
        raised = [r for r in grp if r["ListPrice"] > r["OriginalListPrice"]]
        out["price_changes"][st] = {"with_both_prices": len(grp), "cut_pct": round(len(cut) / max(1, len(grp)) * 100, 1),
                                    "raised_pct": round(len(raised) / max(1, len(grp)) * 100, 1)}

    # Relists: an expired/withdrawn/canceled listing whose parcel (or address) shows up again as a new listing
    for keyf in ("ParcelNumber", "UnparsedAddress"):
        if keyf not in fields: continue
        by = defaultdict(list)
        for r in rows:
            k = str(r.get(keyf) or "").strip().upper()
            if k and k not in ("0", "N/A", "NA", "NONE", "TBD", "UNKNOWN"): by[k].append(r)
        ended = relisted = sold_after = 0
        for grp in by.values():
            for r in grp:
                if r.get("StandardStatus") not in ("Expired", "Withdrawn", "Canceled"): continue
                off = day(r.get("OffMarketDate")) or day(r.get("StatusChangeTimestamp"))
                if not off: continue
                ended += 1
                nxt = [o for o in grp if o is not r and (day(o.get("OnMarketDate")) or day(o.get("ListingContractDate")))
                       and 0 <= ((day(o.get("OnMarketDate")) or day(o.get("ListingContractDate"))) - off).days <= 90]
                if nxt:
                    relisted += 1
                    if any(o.get("StandardStatus") == "Closed" for o in nxt): sold_after += 1
        out["relists"][keyf] = {"ended_unsold": ended, "relisted_within_90d": relisted,
                                "relist_pct": round(relisted / max(1, ended) * 100, 1),
                                "relisted_then_sold": sold_after}

    for res in ("PropertyHistory", "HistoryTransactional"):
        out["history_resources"][res] = probe(tok, res)

    with open("outcomes_profile.json", "w") as f:
        json.dump(out, f, indent=1)
    print("Wrote outcomes_profile.json")

if __name__ == "__main__":
    main()
