import os, json, urllib.request, urllib.parse, urllib.error, datetime, re, unicodedata, math
from pathlib import Path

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

def main():
    token = os.environ.get("FLIGHT_API_TOKEN", "").strip()
    out_raw = os.environ.get("FLIGHT_OUT", "")
    back_raw = os.environ.get("FLIGHT_BACK", "")
    target_raw = os.environ.get("FLIGHT_TARGET_CNY", "2800").strip()
    try:
        target = float(target_raw)
    except ValueError:
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")
    if not math.isfinite(target) or target <= 0:
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")
    missing = [name for name, value in (("FLIGHT_API_TOKEN", token), ("FLIGHT_OUT", out_raw), ("FLIGHT_BACK", back_raw)) if not value.strip()]
    if missing:
        raise SystemExit("Missing configuration: " + ", ".join(missing))
    out = parse_date(out_raw, "FLIGHT_OUT")
    back = parse_date(back_raw, "FLIGHT_BACK")
    if back < out:
        raise SystemExit("Return date must not precede departure date")
    print("Date configuration validated")
    if datetime.date.fromisoformat(out) < datetime.date.today():
        raise SystemExit("Travel date has passed; update the private date secrets")

    candidates = {}
    currencies = set()
    total = matched = errors = 0
    for market in ("ru", "us"):
        for dest in ("TYO", "NRT", "HND"):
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
                if data.get("success") is not True or not isinstance(data.get("data"), list):
                    print(market, dest, "Unexpected provider response")
                    errors += 1
                    continue
            except urllib.error.HTTPError as exc:
                print(market, dest, "HTTP", exc.code)
                errors += 1
                continue
            except (urllib.error.URLError, TimeoutError, ValueError):
                print(market, dest, "Connection or JSON error")
                errors += 1
                continue

            rows = data["data"]
            total += len(rows)
            currency = str(data.get("currency", "")).lower()
            currencies.add(currency or "unspecified")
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
                matched += 1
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
            print(market, dest, "raw rows:", len(rows), "direct date matches:", sum(
                1 for item in rows if isinstance(item, dict)
                and str(item.get("departure_at", ""))[:10] == out
                and str(item.get("return_at", ""))[:10] == back
                and item.get("transfers") == 0 and item.get("return_transfers") == 0
                and item.get("origin_airport") == "CAN"
                and item.get("destination_airport") in ("NRT", "HND")
            ))

    best = min(candidates.values(), key=lambda item: item["price"]) if candidates else None
    print("Successful requests:", 6 - errors, "/ 6")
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
        "successful_requests": 6 - errors,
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
    if errors == 6:
        raise SystemExit("All provider queries failed")

if __name__ == "__main__":
    main()
