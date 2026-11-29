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

def set_alert_status(report, status, message):
    report["alert_status"] = status
    report["alert_message"] = message
    save(Path("site/status.json"), report)

def main():
    report = load(Path("site/status.json"), None)
    if not isinstance(report, dict):
        print("No current report; skipping history and alerts")
        return

    try:
        target = float(os.environ.get("FLIGHT_TARGET_CNY", "2800").strip())
    except ValueError:
        set_alert_status(report, "config_error", "提醒阈值配置无效；本次未发送提醒")
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")
    if not math.isfinite(target) or target <= 0:
        set_alert_status(report, "config_error", "提醒阈值配置无效；本次未发送提醒")
        raise SystemExit("Invalid FLIGHT_TARGET_CNY; use a positive number")

    state_path = Path(".fare-state/state.json")
    state = load(state_path, {})
    if not isinstance(state, dict):
        state = {}
    history = state.get("history", [])
    if not isinstance(history, list):
        history = []
    candidate = load(Path(".fare-current/candidate.json"), None)
    price = candidate.get("price") if isinstance(candidate, dict) else None
    valid = (
        type(price) in (int, float)
        and math.isfinite(price)
        and price > 0
        and report.get("currency") == "CNY"
    )

    now = dt.datetime.now(dt.timezone.utc)
    cutoff = (now - dt.timedelta(days=60)).isoformat()
    history = [
        row for row in history
        if isinstance(row, dict)
        and isinstance(row.get("time"), str)
        and row["time"] >= cutoff
    ]
    history.append({"time": report["checked_at"], "price": price if valid else None})
    state["history"] = history[-1500:]
    save(Path("site/history.json"), state["history"])
    save(state_path, state)

    key = os.environ.get("SERVERCHAN_SENDKEY", "").strip()
    if not key:
        set_alert_status(report, "not_configured", "未配置微信推送；本次没有发送提醒")
        print("WeChat not configured")
        return
    if not re.fullmatch(r"SCT[A-Za-z0-9_-]+", key):
        set_alert_status(report, "config_error", "Server酱 SendKey 格式不正确；本次没有发送提醒")
        print("Expected ServerChan Turbo SendKey")
        return

    test = os.environ.get("PUSH_TEST", "") == "true"
    day = now.astimezone(dt.timezone(dt.timedelta(hours=8))).date().isoformat()

    verified = load(Path(".fare-current/verified.json"), None)
    verified_ok = isinstance(verified, dict) and verified.get("checked_at") == report.get("checked_at") and type(verified.get("price")) in (int,float) and math.isfinite(verified["price"]) and 0 < verified["price"] <= target
    if not test and not verified_ok:
        if not valid:
            set_alert_status(report, "no_candidate", "本次扫描没有有效的人民币缓存候选，未发送提醒")
            print("Alert skipped: no valid CNY candidate from this scan")
            return
        print("Lowest cached CNY candidate:", "¥{:,.0f}".format(price))
        print("Alert threshold CNY:", "{:,.0f}".format(target))
        if price > target:
            set_alert_status(report, "above_threshold", "最低缓存参考价高于提醒阈值，未发送微信提醒")
            print("Alert skipped: candidate is above the configured threshold")
            return
        if state.get("last_alert_day") == day:
            set_alert_status(report, "already_sent_today", "今天的低价提醒已经发送过，按每日限频规则不重复发送")
            print("Alert skipped: daily notification limit already reached")
            return

    if not test and state.get("last_alert_day") == day:
        set_alert_status(report, "already_sent_today", "今日已发送低价消息")
        return
    if test:
        title = "FlightWatch 微信连接测试"
        desc = "微信通道测试，非实际机票报价。"
    elif verified_ok:
        title = "广州东京：第二数据源核价达到目标"
        desc = (f"Google Flights 整程销售报价：人民币 ¥{verified['price']:,.0f}。\n"
                f"卖家：{verified['seller']}\n去程 {verified['out_date']} {verified['outbound']}\n"
                f"返程 {verified['back_date']} {verified['returning']}\n"
                "已筛选1成人、往返直飞经济舱；最终付款价格、行李和库存仍以购票页面为准。\n\n"
                "https://www.google.com/travel/flights")
    else:
        destination = str(candidate.get("destination_airport") or "东京机场")
        airline = str(candidate.get("airline") or "未知")
        flight_number = str(candidate.get("flight_number") or "未知")
        departure = str(candidate.get("departure_at") or "未知")
        returning = str(candidate.get("return_at") or "未知")
        title = "广州⇄东京：发现低于目标价的缓存低价线索"
        desc = (
            "FlightWatch 发现一条达到提醒阈值的缓存报价线索。\n\n"
            f"参考价格：人民币 ¥{price:,.0f}\n"
            f"提醒阈值：人民币 ¥{target:,.0f}\n"
            f"航线：广州 CAN ⇄ {destination}\n"
            f"航司 / 航班：{airline} / {flight_number}\n"
            f"去程：{departure}\n"
            f"返程：{returning}\n\n"
            "重要说明：这只是缓存低价线索，不是已核验的可购买报价。当前数据源没有提供可核验的舱位、乘客人数和税费拆分，不能据此确认经济舱、每人含税总价或库存仍然有效。请打开查询入口二次核价。\n\n"
            "FlightWatch：\nhttps://kiva23491-art.github.io/fly-watch/"
        )
        link = str(candidate.get("link") or "").strip()
        parsed = urllib.parse.urlsplit(link)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and (host == "aviasales.com" or host.endswith(".aviasales.com")):
            desc += "\n\n候选查询链接：\n" + link

    req = urllib.request.Request(
        "https://sctapi.ftqq.com/" + key + ".send",
        data=urllib.parse.urlencode({"title": title, "desp": desc}).encode(),
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            result = json.load(response)
        if result.get("code") != 0:
            set_alert_status(report, "provider_rejected", "Server酱未接受本次推送请求")
            print("WeChat provider rejected message")
            return
    except Exception:
        set_alert_status(report, "send_failed", "微信推送接口请求失败；下一轮扫描可再次尝试")
        print("WeChat request failed")
        return

    if not test:
        state["last_alert_day"] = day
        save(state_path, state)
        set_alert_status(report, "sent", "Server酱已接受低价提醒请求；手机送达情况以微信端为准")
    else:
        set_alert_status(report, "test_sent", "Server酱已接受测试消息；这不是实际低价提醒")
    print("WeChat provider accepted message; check phone delivery")

if __name__ == "__main__":
    main()
