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
    q=urllib.parse.urlencode(dict(origin="CAN",destination="TYO",depart_date=out,return_date=back,currency="cny",trip_class=0,period_type="year",limit=100,page=1,sorting="price",show_to_affiliates="true"))
    req=urllib.request.Request("https://api.travelpayouts.com/v2/prices/latest?"+q,headers={"X-Access-Token":token})
    try:
        with urllib.request.urlopen(req,timeout=30) as r: data=json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit("Provider HTTP status: " + str(e.code)) from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise SystemExit("Provider connection or JSON response failed") from None
    if data.get("success") is not True or not isinstance(data.get("data"),list):
        raise SystemExit("Unexpected provider response")
    valid=[x for x in data["data"] if x.get("depart_date")==out and x.get("return_date")==back and x.get("number_of_changes")==0 and x.get("trip_class")==0 and x.get("actual") is True and isinstance(x.get("value"),(int,float)) and x["value"]>0]
    # Do not publish private trip details or send unverified currency/tax alerts.
    print("Cached candidates found:",len(valid))
    print("Currency and tax inclusion must be verified before enabling threshold alerts.")
if __name__=="__main__": main()
