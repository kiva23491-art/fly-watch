import os, json, urllib.request, urllib.parse, urllib.error, datetime, re, unicodedata, math
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path

TRIP_DAYS = 7

def parse_date(value, name):
    s = unicodedata.normalize("NFKC", value).strip().strip("\"'").strip()
    s = re.sub(r"[\u2010-\u2015\u2212/.年月]", "-", s).replace("日", "")
    match = re.fullmatch(r"(\d{4})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})", s)
    if match:
        try:
            return datetime.date(*map(int, match.groups())).isoformat()
        except ValueError:
            pass
    raise SystemExit("Invalid date in " + name + "; use YYYY-MM-DD only")

def trip_date_pairs(window, out_raw, back_raw, today):
    if not window:
        out = parse_date(out_raw, "FLIGHT_OUT")
        back = parse_date(back_raw, "FLIGHT_BACK")
        if back < out:
            raise SystemExit("Return date must not precede departure date")
        if datetime.date.fromisoformat(out) < today:
            raise SystemExit("Travel date has passed; update the private date secrets")
        return [(out, back)]

    start_raw, separator, end_raw = window.partition(",")
    if not separator:
        raise SystemExit("FLIGHT_DATE_WINDOW must use YYYY-MM-DD,YYYY-MM-DD")
    start = datetime.date.fromisoformat(parse_date(start_raw, "FLIGHT_DATE_WINDOW start"))
    end = datetime.date.fromisoformat(parse_date(end_raw, "FLIGHT_DATE_WINDOW end"))
    if (end - start).days + 1 < TRIP_DAYS:
        raise SystemExit("FLIGHT_DATE_WINDOW must cover at least seven calendar days")

    return_offset = datetime.timedelta(days=TRIP_DAYS - 1)
    first_departure = max(start, today)
    last_departure = end - return_offset
    departures = (
        first_departure + datetime.timedelta(days=offset)
        for offset in range((last_departure - first_departure).days + 1)
    )
    return [(out.isoformat(), (out + return_offset).isoformat()) for out in departures]


def fetch_prices(query, token):
    out, back, market, dest = query
    params = {
        "origin": "CAN", "destination": dest,
        "departure_at": out, "return_at": back,
        "one_way": "false", "direct": "true",
        "sorting": "price", "unique": "false",
        "currency": "cny", "market": market,
        "limit": 100, "page": 1
    }
    url = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"X-Access-Token": token, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.load(response)
        if isinstance(data, dict) and data.get("success") is True and isinstance(data.get("data"), list):
            return data
        print(market, dest, "Unexpected provider response")
    except urllib.error.HTTPError as exc:
        print(market, dest, "HTTP", exc.code)
    except (urllib.error.URLError, TimeoutError, ValueError):
        print(market, dest, "Connection or JSON error")
    return None


def main():
    token = os.environ.get("FLIGHT_API_TOKEN", "").strip()
    out_raw = os.environ.get("FLIGHT_OUT", "")
    back_raw = os.environ.get("FLIGHT_BACK", "")
    window = os.environ.get("FLIGHT_DATE_WINDOW", "").strip()
    target_raw = os.environ.get("FLIGHT_TARGET_CNY", "2800").strip()
    try:
        target = float(target_raw)
    except ValueError:
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")
    if not math.isfinite(target) or target <= 0:
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")
    required = [("FLIGHT_API_TOKEN", token)]
    if not window:
        required.extend([("FLIGHT_OUT", out_raw), ("FLIGHT_BACK", back_raw)])
    missing = [name for name, value in required if not value.strip()]
    if missing:
        raise SystemExit("Missing configuration: " + ", ".join(missing))

    china_time = datetime.timezone(datetime.timedelta(hours=8))
    today = datetime.datetime.now(china_time).date()
    pairs = trip_date_pairs(window, out_raw, back_raw, today)
    print("Date configuration validated")
    print("Scan mode:", "Flexible seven-day trips" if window else "Fixed dates")
    print("Date pairs to scan:", len(pairs))

    candidates = {}
    currencies = set()
    total = matched = errors = total_requests = 0
    stages = (
        ("Primary", ("ru", "us"), ("TYO", "NRT", "HND")),
        ("Fallback", ("kz", "uz", "in"), ("TYO",)),
    )
    with ThreadPoolExecutor(max_workers=6) as pool:
        for stage, markets, destinations in stages:
            if candidates or not pairs:
                break
            queries = [
                (out, back, market, dest)
                for (out, back), market, dest in product(pairs, markets, destinations)
            ]
            total_requests += len(queries)
            print(stage, "cache market requests:", len(queries))
            responses = pool.map(lambda query: fetch_prices(query, token), queries)
            for (out, back, market, dest), data in zip(queries, responses):
                if data is None:
                    errors += 1
                    continue
                rows = data["data"]
                total += len(rows)
                currency = str(data.get("currency", "")).lower()
                currencies.add(currency or "unspecified")
                query_matches = 0
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    dep = str(item.get("departure_at", ""))
                    ret = str(item.get("return_at", ""))
                    if (dep[:10] != out or ret[:10] != back or
                        item.get("transfers") != 0 or item.get("return_transfers") != 0 or
                        item.get("origin_airport") != "CAN" or
                        item.get("destination_airport") not in ("NRT", "HND")):
                        continue
                    query_matches += 1
                    price = item.get("price")
                    if currency != "cny" or type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
                        continue
                    # V3 cached-price records do not expose reliable cabin-class,
                    # passenger-count or tax-breakdown fields. Treat as a lead only.
                    key = (item.get("destination_airport"), item.get("airline"),
                           item.get("flight_number"), dep, ret, float(price))
                    candidates[key] = {
                        "price": float(price),
                        "currency": "CNY",
                        "airline": str(item.get("airline", "")),
                        "flight_number": str(item.get("flight_number", "")),
                        "destination_airport": str(item.get("destination_airport", "")),
                        "departure_at": dep,
                        "return_at": ret,
                        "link": str(item.get("link", ""))
                    }
                matched += query_matches
                print(market, dest, "raw rows:", len(rows), "direct date matches:", query_matches)

    best = min(candidates.values(), key=lambda item: item["price"]) if candidates else None
    print("Successful requests:", total_requests - errors, "/", total_requests)
    print("Total raw rows:", total, "(markets and city/airport searches may overlap)")
    print("Direct date matches:", matched, "(may overlap)")
    print("Response currencies:", ", ".join(sorted(currencies)) or "none")
    print("Distinct CNY cached records:", len(candidates))
    print("Alert threshold CNY:", "{:,.0f}".format(target))
    print("Lowest CNY cached reference:", ("¥{:,.0f}".format(best["price"]) if best else "none"))
    print("Threshold reached:", bool(best and best["price"] <= target))
    print("Cabin class, passenger count and tax breakdown are not exposed by this cached endpoint; alert is a low-price lead only.")

    airline_code = best["airline"].strip().upper() if best else ""
    report = {
        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "successful_requests": total_requests - errors,
        "total_requests": total_requests,
        "raw_rows": total,
        "trip_days": TRIP_DAYS if window else None,
        "matched_records": matched,
        "distinct_cny_records": len(candidates),
        "currency": "CNY",
        "lowest_cached": best["price"] if best else None,
        "lowest_cached_airline": airline_code if re.fullmatch(r"[A-Z0-9]{2}", airline_code) else None,
        "target_cny": target,
        "alert_eligible": bool(best and best["price"] <= target),
        "alert_status": "pending",
        "alert_message": "等待微信推送步骤完成判断",
        "verified_total": False,
        "source": "Travelpayouts cached data"
    }
    Path("site").mkdir(exist_ok=True)
    Path("site/status.json").write_text(json.dumps(report), encoding="utf-8")
    state_dir = Path(".fare-current")
    state_dir.mkdir(exist_ok=True)
    candidate_path = state_dir / "candidate.json"
    if best:
        candidate_path.write_text(json.dumps(best, ensure_ascii=False), encoding="utf-8")
    elif candidate_path.exists():
        candidate_path.unlink()
    if total_requests and errors == total_requests:
        raise SystemExit("All provider queries failed")

if __name__ == "__main__":
    main()
