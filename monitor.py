import os,json,urllib.request,urllib.parse,urllib.error,datetime,re,unicodedata

def parse_date(value, name):
    s = unicodedata.normalize('NFKC', value).strip().strip('\"\'').strip()
    s = re.sub(r'[\u2010-\u2015\u2212/\.年月]', '-', s).replace('日', '')
    m = re.fullmatch(r'(\d{4})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})', s)
    if m:
        try:
            return datetime.date(*map(int, m.groups())).isoformat()
        except ValueError:
            pass
    raise SystemExit('Invalid date in ' + name + '; use YYYY-MM-DD only, without labels or other text')

def main():
    token=os.environ.get("FLIGHT_API_TOKEN")
    out=os.environ.get("FLIGHT_OUT")
    back=os.environ.get("FLIGHT_BACK")
    missing = [name for name in ("FLIGHT_API_TOKEN", "FLIGHT_OUT", "FLIGHT_BACK") if not os.environ.get(name, "").strip()]
    if missing:
        raise SystemExit("Missing configuration: " + ", ".join(missing))
    token = token.strip()
    out = parse_date(out, "FLY_OUT")
    back = parse_date(back, "FLY_BACK")
    if back < out:
        raise SystemExit("Return date must not precede departure date")
    print("Date configuration validated")
    if datetime.date.fromisoformat(out)<datetime.date.today():
        print("Travel date passed")
        return
    import math
    from pathlib import Path
    candidates = {}
    currencies = set()
    total = 0
    matched = 0
    errors = 0
    for market in ("ru", "us"):
        for dest in ("TYO", "NRT", "HND"):
            q = urllib.parse.urlencode(dict(origin="CAN", destination=dest, departure_at=out, return_at=back, one_way="false", direct="true", currency="cny", market=market, limit=100, page=1, sorting="price", unique="false", token=token))
            req = urllib.request.Request("https://api.travelpayouts.com/aviasales/v3/prices_for_dates?"+q, headers={"X-Access-Token":token})
            try:
                with urllib.request.urlopen(req, timeout=12) as r:
                    data=json.load(r)
                if data.get("success") is not True or not isinstance(data.get("data"),list):
                    print(market, dest, "Unexpected response")
                    errors+=1
                    continue
            except urllib.error.HTTPError as e:
                print(market, dest, "HTTP",e.code)
                errors+=1
                continue
            except (urllib.error.URLError, TimeoutError, ValueError):
                print(market, dest, "Connection or JSON error")
                errors+=1
                continue
            total+=len(data["data"])
            rows=[x for x in data["data"] if isinstance(x,dict) and str(x.get("departure_at",""))[:10]==out and str(x.get("return_at",""))[:10]==back and x.get("transfers")==0 and x.get("return_transfers")==0 and x.get("origin_airport")=="CAN" and x.get("destination_airport") in ("NRT","HND") and type(x.get("price")) in (int,float) and x["price"]>0]
            matched+=len(rows)
            currency = str(data.get("currency","")).lower()
            currencies.add(currency or "unspecified")
            if currency == "cny":
                for x in rows:
                    price=x["price"]
                    if not math.isfinite(price):
                        continue
                    key=(x.get("destination_airport"),str(x.get("airline","")),str(x.get("flight_number","")),str(x.get("departure_at","")),str(x.get("return_at","")),price)
                    candidates[key]=price
            print(market,dest,"raw rows:",len(data["data"]),"direct date matches:",len(rows))
    print("Successful requests:",6-errors,"/ 6")
    print("Total raw rows:",total,"(may overlap)")
    print("Direct date matches:",matched,"(may overlap)")
    print("Cached only; cabin, passenger count, currency and tax inclusion not verified. No threshold alerts enabled.")
    print("Response currencies:", ", ".join(sorted(currencies)) or "none")
    print("Distinct CNY cached records:",len(candidates))
    # Public dashboard deliberately omits dates, links, tokens, and flight identifiers.
    report={"checked_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),"successful_requests":6-errors,"matched_records":matched,"distinct_cny_records":len(candidates),"currency":"CNY","lowest_cached":min(candidates.values()) if candidates else None,"verified_total":False,"source":"Travelpayouts cached data"}
    Path("site").mkdir(exist_ok=True)
    Path("site/status.json").write_text(json.dumps(report),encoding="utf-8")
    if errors==6:
        print("All provider queries failed; dashboard reports unavailable")
if __name__=="__main__": main()
