"""Optional independent Google Flights check. No purchases, no booking actions."""
import datetime as dt
import json
import math
import os
import urllib.parse
import urllib.request
from pathlib import Path
from monitor import parse_date

def load(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default

def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False))

def amount(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0

def search(params, key):
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(dict(params, api_key=key))
    with urllib.request.urlopen(url, timeout=25) as r:
        data = json.load(r)
    if data.get("error") or data.get("search_metadata", {}).get("status") != "Success":
        raise ValueError("search unsuccessful")
    if str(data.get("search_parameters", {}).get("currency", "")).upper() != "CNY":
        raise ValueError("currency not confirmed")
    return data

def options(data):
    for name in ("best_flights", "other_flights"):
        for item in data.get(name, []) or []:
            if isinstance(item, dict):
                yield item

def leg(item, origins, destinations, date):
    flights = item.get("flights", [])
    if len(flights) != 1 or item.get("layovers"):
        return None
    f = flights[0]
    dep, arr = f.get("departure_airport", {}), f.get("arrival_airport", {})
    if (dep.get("id") not in origins or arr.get("id") not in destinations
            or str(dep.get("time", ""))[:10] != date
            or str(f.get("travel_class", "")).lower() != "economy"):
        return None
    return f

def main():
    status_path = "site/status.json"
    report = load(status_path, {})
    if not report:
        return
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    state_path = ".fare-state/verification-budget.json"
    state = load(state_path, {})
    now = dt.datetime.now(dt.timezone.utc)
    day = now.date().isoformat()
    month = day[:7]
    if state.get("month") != month:
        state = {"month": month, "calls": 0}
    if state.get("day") != day:
        state.update(day=day, batches=0)
    def publish(status, message, price=None):
        report.update(verification_status=status, verification_message=message,
                      secondary_price=price)
        save(status_path, report)
        print("Secondary verification:", status)
    if not key:
        publish("not_configured", "第二数据源待配置；目前仅提供缓存线索。")
        return
    # One independent check each UTC day, plus at most one extra if a low cached lead appears.
    if state.get("batches", 0) >= (2 if report.get("alert_eligible") else 1):
        publish("daily_limit", "今日二次核价次数已达到上限，本轮继续缓存监控。")
        return
    if state.get("calls", 0) + 3 > 186:
        publish("monthly_limit", "本项目月度核价预算已达上限。")
        return
    state["batches"] = state.get("batches", 0) + 1
    save(state_path, state)
    def call(params):
        state["calls"] += 1
        save(state_path, state)
        return search(params, key)
    try:
        out = parse_date(os.environ.get("FLIGHT_OUT", ""), "FLIGHT_OUT")
        back = parse_date(os.environ.get("FLIGHT_BACK", ""), "FLIGHT_BACK")
        target = report["target_cny"]
        base = dict(engine="google_flights", departure_id="CAN", arrival_id="NRT,HND",
                    outbound_date=out, return_date=back, type=1, travel_class=1,
                    adults=1, children=0, infants_in_seat=0, infants_on_lap=0,
                    stops=1, currency="CNY", hl="en", gl="us")
        a = call(base)
        candidates = [(i, leg(i, {"CAN"}, {"NRT","HND"}, out)) for i in options(a)]
        candidates = [(i,f) for i,f in candidates if f and amount(i.get("price")) and i.get("departure_token")]
        if not candidates:
            publish("no_match", "第二数据源未找到符合条件的去程。")
            return
        outbound, first = min(candidates, key=lambda x:x[0]["price"])
        if outbound["price"] > target:
            publish("above_target", "第二数据源最低已返回的符合条件去程组合参考价高于目标。", outbound["price"])
            return
        b = call(dict(base, departure_token=outbound["departure_token"]))
        returns = [(i,leg(i,{"NRT","HND"},{"CAN"},back)) for i in options(b)]
        returns = [(i,f) for i,f in returns if f and amount(i.get("price")) and i.get("booking_token")]
        if not returns:
            publish("no_match", "未找到符合条件的直飞经济舱返程。")
            return
        inbound, second = min(returns, key=lambda x:x[0]["price"])
        if inbound["price"] > target:
            publish("above_target", "已选往返组合报价高于目标。", inbound["price"])
            return
        c = call(dict(base, booking_token=inbound["booking_token"]))
        offers = []
        for item in c.get("booking_options", []):
            together = item.get("together", {})
            if item.get("separate_tickets") is True or not isinstance(together,dict):
                continue
            if amount(together.get("price")) and together.get("book_with"):
                offers.append(together)
        if not offers:
            publish("no_booking_option", "找到了往返候选，但未取得整程销售报价。")
            return
        offer = min(offers, key=lambda x:x["price"])
        price = offer["price"]
        if price > target:
            publish("above_target", "第二数据源整程销售报价高于目标。",price)
            return
        save(".fare-current/verified.json", {
            "price":price,"seller":str(offer["book_with"]),
            "outbound":str(first.get("flight_number","")),
            "returning":str(second.get("flight_number","")),
            "checked_at":report["checked_at"],
            "out_date":out,"back_date":back})
        publish("booking_quote", "第二数据源返回符合日期、直飞经济舱及人数条件的整程销售报价，最终付款价仍需确认。", price)
    except Exception:
        publish("error", "第二数据源查询未完成；不会将缓存报价标为已核价。")

if __name__ == "__main__":
    main()
