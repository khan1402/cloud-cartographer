#!/usr/bin/env python3
# check-prices.py - reads the cloud prices again from the official sources and compares
# them with the saved price lists in docs/pricing/*.csv.
#
# Where it runs: on the laptop (WSL), from the repo root. It needs only Python 3 and internet
# access. It is read only: no account, no login, no API key, nothing is written.
#
# How to run:
#   python3 scripts/check-prices.py            # all four CSV files
#   python3 scripts/check-prices.py docs/pricing/azure-prices.csv
#
# Sources it reads:
#   - Azure Retail Prices API (prices.azure.com), one query per meter ID
#   - AWS Price List bulk files (pricing.us-east-1.amazonaws.com); the EC2 file for
#     eu-north-1 is about 185 MB, so it is streamed line by line and never saved
#   - the AWS spot price data file that the official spot pricing page uses
#   - AWS Compute Savings Plans file: the region index names the current file for eu-north-1;
#     the plan term (for example 3yrNoUpfront) is checked as well as the rate
#     (about 265 MB, streamed and searched for the rate code, never saved)
#   - Azure savings plan prices: the Retail Prices API with api-version=2023-01-01-preview
#   - Statistics Finland PxWeb API (POST of a table query, JSON-stat2), for the hourly labour
#     cost and the electricity price; the ECB data API (CSV) for the EUR/USD reference rate
#   - official pricing pages, for prices that have no machine-readable source: the script
#     only checks that the expected text (column "match") is still on the page
#
# Result per row: OK, CHANGED (with the new price) or NOT FOUND. Exit code 1 if any row is
# not OK. Spot prices change often, so a CHANGED spot row is expected after some days.

import csv
import gzip
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "price-check-script (read only)"}
DEFAULT = ["docs/pricing/aws-prices.csv", "docs/pricing/azure-prices.csv", "docs/pricing/gitlab-prices.csv",
           "docs/pricing/other-prices.csv"]


def get(url):
    # One HTTP GET with a timeout; returns the response object. The Azure API answers
    # "429 Too Many Requests" after many queries in a row, so the script waits and tries
    # again (up to 6 times, waiting longer each time, or as long as Retry-After says).
    print(f"reading {url}", file=sys.stderr)
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(6):
        try:
            return urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 5:
                raise
            wait = int(e.headers.get("Retry-After") or 0) or 5 * 2 ** attempt
            print(f"  429, waiting {wait} s", file=sys.stderr)
            time.sleep(wait)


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
    # Official page as plain text, for the "match" check. Some servers send gzip even when
    # it was not asked for, so the body is unpacked when the header says gzip.
    resp = get(url)
    body = resp.read()
    if resp.headers.get("Content-Encoding") == "gzip":
        body = gzip.decompress(body)
    t = body.decode("utf-8", errors="replace")
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def load_aws_savings_plan(index_url, wanted):
    # The region index names the current savings plan file per region. The file is too big
    # to parse as one JSON object in little memory, so it is read in pieces and searched for
    # each wanted rate code; the price follows it in the same "discountedRate" block.
    index = json.load(get(index_url))
    region = [r for r in index["regions"] if r["regionCode"] == "eu-north-1"][0]
    resp = get("https://pricing.us-east-1.amazonaws.com" + region["versionUrl"])
    out, plans, tail = {}, {}, ""
    pattern = re.compile(r'"rateCode" : "([A-Z0-9.]+)",\s*"unit" : "Hrs",\s*"discountedRate" : \{\s*"price" : "([0-9.]+)"')
    # The products part names the term and payment option of each plan, for example
    # "ComputeSP:3yrNoUpfront". It is read too, so a row cannot point to the wrong plan.
    plan_pattern = re.compile(r'"sku" : "([A-Z0-9]+)",\s*"productFamily" : "ComputeSavingsPlans",\s*'
                              r'"serviceCode" : "ComputeSavingsPlans",\s*"usageType" : "ComputeSP:(\w+)"')
    while True:
        chunk = resp.read(8 * 1024 * 1024)
        if not chunk:
            break
        text = tail + chunk.decode("utf-8", errors="replace")
        for code, price in pattern.findall(text):
            if code in wanted:
                out[code] = price
        for sku, usage in plan_pattern.findall(text):
            plans[sku] = usage
        tail = text[-2000:]
    # Keep a price only if its plan has the term of the row ("3yr No Upfront compute" -> "3yrNoUpfront").
    return {code: price for code, price in out.items() if plans.get(code.split(".")[0]) == wanted[code]}


def statfin_value(row):
    # Posts the table query of column "match" (dimension=values;...) and returns the sum of
    # the selected price components, averaged over the time periods. For a table with one
    # value (the labour cost) this is simply that value.
    query, time_dim = [], None
    for part in row["match"].split(";"):
        code, values = part.split("=")
        query.append({"code": code, "selection": {"filter": "item", "values": values.split(",")}})
        if code.startswith("timeperiod"):
            time_dim = code
    body = json.dumps({"query": query, "response": {"format": "json-stat2"}}).encode()
    print(f"reading {row['source_url']} (POST)", file=sys.stderr)
    req = urllib.request.Request(row["source_url"], data=body, headers=dict(UA, **{"Content-Type": "application/json"}))
    data = json.load(urllib.request.urlopen(req, timeout=120))
    values = [v for v in data["value"] if v is not None]
    periods = data["size"][data["id"].index(time_dim)] if time_dim else 1
    if len(values) != len(data["value"]):
        return None
    # The CSV keeps 4 decimals of the mean, so the new value is rounded the same way.
    return round(sum(values) / periods, 4)


def ecb_value(row):
    # The ECB data API returns CSV; the rate is in the column named in "match" (OBS_VALUE).
    lines = list(csv.DictReader(io.StringIO(get(row["source_url"]).read().decode("utf-8"))))
    return lines[0][row["match"]] if len(lines) == 1 else None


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
        if row["price_type"] == "SavingsPlan":
            # Savings plan prices are a list inside the pay-as-you-go item of the meter.
            if it["type"] == "Consumption" and it["armRegionName"] == row["region"]:
                for plan in it.get("savingsPlan") or []:
                    if plan["term"] == row["term"]:
                        return plan["retailPrice"]
            continue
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
        if url.endswith("region_index.json"):
            # Rate code -> expected plan term, taken from the term column of the row.
            wanted = {r["id"]: r["term"].replace(" compute", "").replace(" ", "") for r in rows if r["source_url"] == url}
            aws_cache[url] = load_aws_savings_plan(url, wanted)
        elif url.endswith(".csv"):
            aws_cache[url] = load_aws_csv(url, wanted)
        else:
            aws_cache[url] = load_aws_json(url, wanted)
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
        elif r["provider"] == "AWS" and r["price_type"] == "SavingsPlan":
            new = aws_cache[r["source_url"]].get(r["id"])
        elif r["provider"] == "AWS":
            new = aws_cache[r["source_url"]].get((r["id"], r["price_type"], r["term"], r["tier_min"]))
        elif r["price_type"] == "StatFin":
            new = statfin_value(r)
        elif r["price_type"] == "ECB":
            new = ecb_value(r)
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
