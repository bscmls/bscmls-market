"""Pulls 36 months of closed sales + new listings (Major Area only; Minor Areas stay inside the MLS) for the 11 BSCMLS service-area counties (Montana only)
from Cotality Trestle and writes rows.json (Market Summary), pulse.json (Market Pulse), features.json (Home Features)
and outcomes.json (Listing Outcomes and Pricing & Negotiation)."""
import json, os, sys, time, datetime as dt
from zoneinfo import ZoneInfo
from collections import Counter
import requests

BASE = "https://api.cotality.com/trestle"
PUBLISH_DAY = 6   # day of the month the previous month becomes the latest month on the page
COUNTIES = ["Beaverhead", "Broadwater", "Deer Lodge", "Gallatin", "Granite", "Jefferson",
            "Madison", "Meagher", "Park", "Silver Bow", "Sweet Grass"]
TYPES = ["sfh", "condo", "th", "mh", "land_struct", "vacant", "c_bldg", "c_condo", "c_land", "biz_lease", "biz_bldg"]
# (PropertyType, PropertySubType) -> our type key. Anything not listed (leases, income property, farm) is skipped.
TYPE_MAP = {
    ("Residential", "SingleFamilyResidence"): "sfh",
    ("Residential", "Condominium"): "condo",
    ("Residential", "Townhouse"): "th",
    ("Residential", "ManufacturedHome"): "mh",
    ("Land", "BuildingLand"): "land_struct",
    ("Land", "ManufacturedOnLand"): "land_struct",
    ("Land", "UnimprovedLand"): "vacant",
    ("Land", "Commercial"): "c_land",
    ("CommercialSale", "Building"): "c_bldg",
    ("CommercialSale", "Condominium"): "c_condo",
    ("CommercialSale", "Business"): "biz_lease",
    ("CommercialSale", "BuildingBusiness"): "biz_bldg",
}

def token():
    r = requests.post(f"{BASE}/oidc/connect/token", data={
        "client_id": os.environ["TRESTLE_CLIENT_ID"],
        "client_secret": os.environ["TRESTLE_CLIENT_SECRET"],
        "grant_type": "client_credentials", "scope": "api"}, timeout=60)
    r.raise_for_status()
    return r.json()["access_token"]

def fetch(tok, flt, select):
    url, params, rows = f"{BASE}/odata/Property", {"$filter": flt, "$select": select, "$top": 1000}, []
    while url:
        for attempt in range(8):      # Trestle limits how fast we can ask; wait and retry when told to slow down
            r = requests.get(url, params=params, headers={"Authorization": f"Bearer {tok}"}, timeout=120)
            if r.status_code != 429: break
            wait = r.headers.get("Retry-After")
            time.sleep(min(120, int(wait) if wait and wait.isdigit() else 15 * (attempt + 1)))
        r.raise_for_status()
        j = r.json()
        rows += j.get("value", [])
        url, params = j.get("@odata.nextLink"), None
    return rows

def bounds(y, m):
    s = dt.date(y, m, 1)
    return s, dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)

def month_list(y, m, n=36):
    """The n months ending with (y, m), oldest first."""
    out = []
    for i in range(n - 1, -1, -1):
        yy, mm = y, m - i
        while mm < 1:
            mm += 12; yy -= 1
        out.append((yy, mm))
    return out

def main():
    # Runs daily so late-reported sales are picked up. A finished month becomes the "latest month"
    # on PUBLISH_DAY (the page says stats are posted on or before the 7th); before that day the
    # month before it stays on top, while every earlier month keeps refreshing.
    today = dt.datetime.now(ZoneInfo("America/Denver")).date()
    back = 1 if today.day >= PUBLISH_DAY else 2
    y, m = today.year, today.month - back
    while m < 1:
        m += 12; y -= 1
    if len(sys.argv) == 3:
        y, m = int(sys.argv[1]), int(sys.argv[2])
    periods = month_list(y, m)
    county_flt = "(" + " or ".join(f"CountyOrParish eq '{c}'" for c in COUNTIES) + ")"
    base = f"StateOrProvince eq 'MT' and {county_flt}"
    tok = token()
    areas, closed, listed = [], [], Counter()
    def area_idx(a):
        a = a or "Unassigned"
        if a not in areas: areas.append(a)
        return areas.index(a)
    for p, (yy, mm) in enumerate(periods):
        s, e = bounds(yy, mm)
        for r in fetch(tok, f"{base} and StandardStatus eq 'Closed' and CloseDate ge {s} and CloseDate le {e}",
                       "PropertyType,PropertySubType,CountyOrParish,MLSAreaMajor,ClosePrice,ListPrice,DaysOnMarket,LivingArea,BuildingAreaTotal,LotSizeAcres"):
            t = TYPE_MAP.get((r.get("PropertyType"), r.get("PropertySubType")))
            if not t or r.get("CountyOrParish") not in COUNTIES: continue
            closed.append([p, COUNTIES.index(r["CountyOrParish"]), area_idx(r.get("MLSAreaMajor")), TYPES.index(t),
                           r.get("ClosePrice"), r.get("ListPrice"), r.get("DaysOnMarket"),
                           r.get("LivingArea") or r.get("BuildingAreaTotal"), r.get("LotSizeAcres")])
        for r in fetch(tok, f"{base} and ListingContractDate ge {s} and ListingContractDate le {e}",
                       "PropertyType,PropertySubType,CountyOrParish,MLSAreaMajor"):
            t = TYPE_MAP.get((r.get("PropertyType"), r.get("PropertySubType")))
            if not t or r.get("CountyOrParish") not in COUNTIES: continue
            listed[(p, COUNTIES.index(r["CountyOrParish"]), area_idx(r.get("MLSAreaMajor")), TYPES.index(t))] += 1
    # Market Pulse: every listing that was on the market at any point in the window, with the day it
    # went on and came off, so the page can count active inventory at any month-end.
    first, last = dt.date(*periods[0], 1), bounds(*periods[-1])[1]
    day = lambda d: (dt.date.fromisoformat(str(d)[:10]) - first).days
    inv = []
    ol = fetch(tok, f"{base} and (OffMarketDate ge {first} or OffMarketDate eq null)",
               "ListingKey,PropertyType,PropertySubType,CountyOrParish,MLSAreaMajor,ListPrice,ListingContractDate,OffMarketDate,"
               "PurchaseContractDate,CloseDate,StandardStatus,MlsStatus,StatusChangeTimestamp,DaysOnMarket,ParcelNumber,"
               "OriginalListPrice,ClosePrice")
    for r in ol:
        if not r.get("ListingContractDate") or str(r["ListingContractDate"])[:10] > last.isoformat(): continue
        t = TYPE_MAP.get((r.get("PropertyType"), r.get("PropertySubType")))
        if not t or r.get("CountyOrParish") not in COUNTIES or not r.get("ListingContractDate"): continue
        off = r.get("OffMarketDate")
        if not off and r.get("StandardStatus") not in ("Active",):      # e.g. Hold with no off-market date
            off = r.get("StatusChangeTimestamp")
        start, end = day(r["ListingContractDate"]), (day(off) if off else -1)
        if end != -1 and end < 0: continue                              # came off before the window
        pc, cl = r.get("PurchaseContractDate"), r.get("CloseDate")
        inv.append([start, end, COUNTIES.index(r["CountyOrParish"]), area_idx(r.get("MLSAreaMajor")),
                    TYPES.index(t), r.get("ListPrice"), day(pc) if pc else -1, day(cl) if cl else -1,
                    1 if r.get("StandardStatus") == "Pending" else 0])
    data = {"updated": today.isoformat(),
            "periods": [f"{a}-{b:02d}" for a, b in periods],
            "counties": COUNTIES, "areas": areas, "types": TYPES, "closed": closed,
            "listed": [list(k) + [n] for k, n in sorted(listed.items())]}
    # Home Features: what each closed home had (residential types only)
    lv = {"One": 1, "Two": 2}
    def water(v):
        v = v or ""; return 1 if v.startswith("Public") else 2 if v.startswith("Well") else 3 if v.startswith("CommunityCoop") else 4 if v else 0
    def sewer(v):
        v = v or ""; return 1 if v == "PublicSewer" else 2 if v == "SepticTank" else 0
    yn = lambda v: 1 if v is True else 0 if v is False else -1
    feats = []
    for r in fetch(tok, f"{base} and StandardStatus eq 'Closed' and PropertyType eq 'Residential' and CloseDate ge {first} and CloseDate le {last}",
                   "PropertyType,PropertySubType,CountyOrParish,MLSAreaMajor,CloseDate,ClosePrice,BedroomsTotal,BathroomsTotalInteger,"
                   "LivingArea,LotSizeAcres,YearBuilt,GarageSpaces,Levels,NewConstructionYN,AssociationYN,Cooling,WaterSource,Sewer"):
        t = TYPE_MAP.get((r.get("PropertyType"), r.get("PropertySubType")))
        if not t or r.get("CountyOrParish") not in COUNTIES or not r.get("ClosePrice") or not r.get("CloseDate"): continue
        cd = dt.date.fromisoformat(str(r["CloseDate"])[:10]); p = (cd.year - periods[0][0]) * 12 + cd.month - periods[0][1]
        if not 0 <= p < len(periods): continue
        cool = r.get("Cooling") or ""; cool = ",".join(cool) if isinstance(cool, list) else str(cool)
        lvl = r.get("Levels"); lvl = lvl[0] if isinstance(lvl, list) and lvl else lvl
        feats.append([p, COUNTIES.index(r["CountyOrParish"]), area_idx(r.get("MLSAreaMajor")), TYPES.index(t), r["ClosePrice"],
                      r.get("BedroomsTotal"), r.get("BathroomsTotalInteger"), r.get("LivingArea"), r.get("LotSizeAcres"),
                      r.get("YearBuilt"), r.get("GarageSpaces"), lv.get(lvl, 3 if lvl else 0), yn(r.get("NewConstructionYN")),
                      yn(r.get("AssociationYN")), 1 if "CentralAir" in cool else 0,
                      water(",".join(r["WaterSource"]) if isinstance(r.get("WaterSource"), list) else r.get("WaterSource")),
                      sewer(",".join(r["Sewer"]) if isinstance(r.get("Sewer"), list) else r.get("Sewer"))])
    # homes: [period, county, majorArea, type, price, beds, baths, sqft, lotAcres, yearBuilt, garageSpaces,
    #         levels (1 one, 2 two, 3 multi/other, 0 unknown), newConstruction (1/0/-1), hoa (1/0/-1),
    #         centralAir (1/0), water (1 public, 2 well, 3 community, 4 other, 0 unknown), sewer (1 public, 2 septic, 0 unknown)]
    with open("features.json", "w") as f:
        json.dump({"updated": today.isoformat(), "periods": [f"{a}-{b:02d}" for a, b in periods], "counties": COUNTIES,
                   "areas": areas, "types": TYPES, "homes": feats}, f, separators=(",", ":"))
    print(f"Wrote features.json: {len(feats)} homes")
    # listings: [onMarketDay, offMarketDay (-1 = still active), county, majorArea, type, listPrice,
    #            contractDay (-1 = none), closeDay (-1 = none), pendingNow (1/0)]; day 0 = first day of periods[0]
    with open("pulse.json", "w") as f:
        json.dump({"updated": today.isoformat(), "start": first.isoformat(), "periods": data["periods"],
                   "counties": COUNTIES, "areas": areas, "types": TYPES, "listings": inv}, f, separators=(",", ":"))
    print(f"Wrote pulse.json: {len(inv)} listings")
    # Listing Outcomes: every listing that ended (sold, expired or canceled) during the window, and whether
    # an unsold one came back on the market. Relists are matched inside this script by parcel number and
    # property type; parcel numbers and addresses are never written to the public file.
    # (uses the same listing pull as Market Pulse above)
    d10 = lambda v: dt.date.fromisoformat(str(v)[:10]) if v else None
    by_parcel = {}
    for r in ol:
        k = str(r.get("ParcelNumber") or "").strip().upper()
        if len(k) >= 5 and k not in ("N/A", "NONE", "TBD", "UNKNOWN"):
            by_parcel.setdefault((k, r.get("PropertyType")), []).append(r)
    busy = {k for k, v in by_parcel.items() if len(v) > 4}       # shared parent parcels (subdivisions), skip
    outc, ENDED = [], {"Closed": 1, "Expired": 2, "Canceled": 3}
    for r in ol:
        st = r.get("StandardStatus"); t = TYPE_MAP.get((r.get("PropertyType"), r.get("PropertySubType")))
        if st not in ENDED or r.get("MlsStatus") == "Leased" or not t or r.get("CountyOrParish") not in COUNTIES: continue
        end = d10(r.get("CloseDate")) if st == "Closed" else d10(r.get("OffMarketDate"))
        if not end: continue
        p = (end.year - periods[0][0]) * 12 + end.month - periods[0][1]
        if not 0 <= p < len(periods): continue
        on = d10(r.get("ListingContractDate"))
        dom = r.get("DaysOnMarket")
        if dom is None and on: dom = max(0, ((d10(r.get("OffMarketDate")) or end) - on).days)
        relist, after = -1, -1
        if st != "Closed":
            k = (str(r.get("ParcelNumber") or "").strip().upper(), r.get("PropertyType"))
            nxt = [o for o in by_parcel.get(k, []) if k not in busy and o is not r and d10(o.get("ListingContractDate"))
                   and 0 <= (d10(o.get("ListingContractDate")) - end).days <= 90]
            if nxt:
                o = min(nxt, key=lambda o: o["ListingContractDate"]); relist = 1
                after = 1 if o.get("StandardStatus") == "Closed" else 0 if o.get("StandardStatus") in ("Expired", "Canceled") else 2
            elif (today - end).days > 90:
                relist = 0                                           # otherwise too soon to tell (-1)
        outc.append([p, COUNTIES.index(r["CountyOrParish"]), area_idx(r.get("MLSAreaMajor")), TYPES.index(t),
                     ENDED[st], r.get("ListPrice"), dom, relist, after, r.get("OriginalListPrice"),
                     r.get("ClosePrice") if st == "Closed" else None])
    # listings: [period ended (close month if sold, off-market month otherwise), county, majorArea, type,
    #            outcome (1 sold, 2 expired, 3 canceled), final list price, days on market,
    #            relisted within 90 days (1 yes, 0 no, -1 sold or too soon to tell),
    #            what happened to the relist (1 sold, 2 still on the market, 0 ended unsold again, -1 n/a),
    #            original list price, close price (sold only)]   (also read by the Pricing & Negotiation page)
    with open("outcomes.json", "w") as f:
        json.dump({"updated": today.isoformat(), "periods": data["periods"], "counties": COUNTIES, "areas": areas,
                   "types": TYPES, "listings": outc}, f, separators=(",", ":"))
    print(f"Wrote outcomes.json: {len(outc)} ended listings")
    # written last so its area list includes every area used by pulse.json, features.json and outcomes.json
    with open("rows.json", "w") as f:
        json.dump(data, f, separators=(",", ":"))
    print(f"Wrote rows.json: {len(closed)} closed rows, {sum(listed.values())} new listings, latest month {periods[-1]}")

if __name__ == "__main__":
    main()
