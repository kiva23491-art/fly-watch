import datetime as dt
import json
import math
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

def main():
    report = load(Path("site/status.json"), None)
    if not isinstance(report, dict):
        print("No current report; skipping history and alerts")
        return
    state_path = Path(".fare-state/state.json")
    state = load(state_path, {})
    if not isinstance(state, dict):
        state = {}
    history = state.get("history", [])
    if not isinstance(history, list):
        history = []
    candidate = load(Path(".fare-state/candidate.json"), None)
    price = candidate.get("price") if isinstance(candidate, dict) else None
    valid = type(price) in (int,float) and math.isfinite(price) and price > 0 and report.get("currency") == "CNY"
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(days=60)).isoformat()
    history = [r for r in history if isinstance(r, dict) and isinstance(r.get("time"),str) and r["time"] >= cutoff]
    history.append({"time":report["checked_at"],"price":price if valid else None})
    state["history"] = history[-1500:]
    save(Path("site/history.json"),state["history"])
    save(state_path,state)
    key = os.environ.get("SERVERCHAN_SENDKEY","").strip()
    if not key:
        print("WeChat not configured")
        return
    if not re.fullmatch(r"SCT[A-Za-z0-9_-]+",key):
        print("Expected ServerChan Turbo SendKey")
        return
    test = os.environ.get("PUSH_TEST","") == "true"
    day = now.astimezone(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    if not test:
        if not valid:
            print("Alert skipped: no valid CNY candidate from this scan")
            return
        print("Lowest cached CNY candidate:", "¥{:,.0f}".format(price))
        if price > 2800:
            print("Alert skipped: candidate is above the ¥2,800 threshold")
            return
        if state.get("last_alert_day") == day:
            print("Alert skipped: daily notification limit already reached")
            return
    title = "FlightWatch 微信连接测试" if test else "广州东京：发现2800元以内缓存参考价"
    desc = "微信通道测试，非实际机票报价。" if test else f"缓存低价线索：人民币 {price:g} 元。已按往返日期及直飞条件筛选；该数据源未提供可核验的舱位、人数和税费明细，不能确认是经济舱、每人含税总价或仍可购买。请打开网站进一步核价。\n\nhttps://kiva23491-art.github.io/fly-watch/"
    req = urllib.request.Request("https://sctapi.ftqq.com/"+key+".send",data=urllib.parse.urlencode({"title":title,"desp":desc}).encode(),method="POST")
    try:
        with urllib.request.urlopen(req,timeout=15) as response:
            result=json.load(response)
        if result.get("code") != 0:
            print("WeChat provider rejected message")
            return
    except Exception:
        print("WeChat request failed")
        return
    if not test:
        state["last_alert_day"]=day
        save(state_path,state)
    print("WeChat provider accepted message; check phone delivery")

if __name__ == "__main__":
    main()
