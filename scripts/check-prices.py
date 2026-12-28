#!/usr/bin/env python3
# check-prices.py - reads the cloud prices again from the official sources and compares
# them with the saved price lists in docs/pricing/*.csv.
#
# Where it runs: on the laptop (WSL), from the repo root. It needs only Python 3 and internet
# access. It is read only: no account, no login, no API key, nothing is written.
#
# How to run:
#   python3 scripts/check-prices.py            # all three CSV files
#   python3 scripts/check-prices.py docs/pricing/azure-prices.csv
#
# Sources it reads:
#   - Azure Retail Prices API (prices.azure.com), one query per meter ID
#   - AWS Price List bulk files (pricing.us-east-1.amazonaws.com); the EC2 file for
#     eu-north-1 is about 185 MB, so it is streamed line by line and never saved
#   - the AWS spot price data file that the official spot pricing page uses
#   - official pricing pages, for prices that have no machine-readable source: the script
#     only checks that the expected text (column "match") is still on the page
#
# Result per row: OK, CHANGED (with the new price) or NOT FOUND. Exit code 1 if any row is
# not OK. Spot prices change often, so a CHANGED spot row is expected after some days.

import csv
import html
import io
import json
import re
import sys
import urllib.request

UA = {"User-Agent": "price-check-script (read only)"}
DEFAULT = ["docs/pricing/aws-prices.csv", "docs/pricing/azure-prices.csv", "docs/pricing/gitlab-prices.csv"]


def get(url):
    # One HTTP GET with a timeout; returns the response object.
    print(f"reading {url}", file=sys.stderr)
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=120)


def same(a, b):
    # Prices are compared as numbers, so "0.10" and "0.1" are equal.
    return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))


def aws_term(term_type, attrs):
    # Builds the same term text as the CSV: "OnDemand" or "1yr No Upfront standard".
    if term_type == "OnDemand":
        return "OnDemand", "-"
    return "Reserved", f'{attrs.get("LeaseContractLength", "")} {attrs.get("PurchaseOption", "")} {attrs.get("OfferingClass", "")}'


def load_aws_json(url, wanted):
    # Returns {(sku, price_type, term, begin_range): price} for the SKUs in "wanted".
    data = json.load(get(url))
    out = {}
    for term_type, terms in data["terms"].items():
        for sku in wanted:
            for t in terms.get(sku, {}).values():
                ptype, term = aws_term(term_type, t.get("termAttributes", {}))
                for dim in t["priceDimensions"].values():
                    out[(sku, ptype, term, str(dim.get("beginRange", "0")))] = dim["pricePerUnit"].get("USD")
    return out


def load_aws_csv(url, wanted):
    # Streams the EC2 CSV (5 header lines, then a table) and keeps only the wanted SKUs.
    resp = get(url)
    text = io.TextIOWrapper(resp, encoding="utf-8")
    for _ in range(5):
        next(text)
    out = {}
    for x in csv.DictReader(text):
        if x["SKU"] not in wanted:
            continue
        if x["TermType"] == "OnDemand":
            ptype, term = "OnDemand", "-"
        else:
            ptype, term = "Reserved", f'{x["LeaseContractLength"]} {x["PurchaseOption"]} {x["OfferingClass"]}'
        out[(x["SKU"], ptype, term, x["StartingRange"] or "0")] = x["PricePerUnit"]
    return out


def load_spot(url, region):
    # The spot file is JSONP: callback({...}); prices are per instance size and OS.
    raw = get(url).read().decode("utf-8")
    data = json.loads(raw[raw.index("(") + 1: raw.rindex(")")])
    out = {}
    for r in data["config"]["regions"]:
        if r["region"] != region:
            continue
        for group in r["instanceTypes"]:
            for size in group["sizes"]:
                for col in size["valueColumns"]:
                    if col["name"] == "linux":
                        out[size["size"]] = col["prices"]["USD"]
    return out


def page_text(url):
    # Official page as plain text, for the "match" check.
    t = get(url).read().decode("utf-8", errors="replace")
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def azure_price(row, cache):
    # Queries the Retail Prices API for one meter ID and picks the matching item.
    url = row["source_url"]
    if url not in cache:
        items, nxt = [], url
        while nxt:
            d = json.load(get(nxt))
            items += d["Items"]
            nxt = d.get("NextPageLink")
        cache[url] = items
    for it in cache[url]:
        if (it["type"] == row["price_type"] and it["armRegionName"] == row["region"]
                and (it.get("reservationTerm") or "-") == row["term"]
                and same(it["tierMinimumUnits"], row["tier_min"])):
            return it["retailPrice"]
    return None


def main(files):
    rows = []
    for f in files:
        with open(f, newline="") as fh:
            rows += [dict(r, file=f) for r in csv.DictReader(fh)]
    bad = 0
    aws_cache, az_cache, pages = {}, {}, {}
    for url in sorted({r["source_url"] for r in rows if r["provider"] == "AWS" and r["price_type"] not in ("page", "Spot")}):
        wanted = {r["id"] for r in rows if r["source_url"] == url}
        aws_cache[url] = load_aws_csv(url, wanted) if url.endswith(".csv") else load_aws_json(url, wanted)
    spot = {}
    for r in rows:
        new = None
        if r["price_type"] == "page":
            if r["source_url"] not in pages:
                pages[r["source_url"]] = page_text(r["source_url"])
            found = r["match"] in pages[r["source_url"]]
            status = "OK" if found else "NOT FOUND"
            new = r["price"] if found else None
        elif r["provider"] == "AWS" and r["price_type"] == "Spot":
            if not spot:
                spot = load_spot(r["source_url"], r["region"])
            new = spot.get(r["id"])
        elif r["provider"] == "AWS":
            new = aws_cache[r["source_url"]].get((r["id"], r["price_type"], r["term"], r["tier_min"]))
        else:
            new = azure_price(r, az_cache)
        if r["price_type"] != "page":
            status = "NOT FOUND" if new is None else ("OK" if same(new, r["price"]) else "CHANGED")
        if status != "OK":
            bad += 1
        extra = "" if status == "OK" or new is None else f" -> now {new}"
        print(f'{status:9} {r["provider"]:6} {r["service"]:26} {r["item"][:48]:48} {r["term"]:24} {r["price"]}{extra}')
    print(f"\n{len(rows)} rows, {len(rows) - bad} OK, {bad} not OK")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or DEFAULT))
