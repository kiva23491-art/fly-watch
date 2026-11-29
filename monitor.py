import os,json,urllib.request,urllib.parse,datetime
def main():
    token=os.environ.get("FLIGHT_API_TOKEN")
    out=os.environ.get("FLIGHT_OUT")
    back=os.environ.get("FLIGHT_BACK")
    missing = [name for name in ("FLIGHT_API_TOKEN", "FLIGHT_OUT", "FLIGHT_BACK") if not os.environ.get(name, "").strip()]
    if missing:
        raise SystemExit("Missing configuration: " + ", ".join(missing))
    if datetime.date.fromisoformat(out)<datetime.date.today():
        print("Travel date passed")
        return
    q=urllib.parse.urlencode(dict(origin="CAN",destination="TYO",depart_date=out,return_date=back,currency="cny",trip_class=0,period_type="year",limit=100,page=1,sorting="price",show_to_affiliates="true"))
    req=urllib.request.Request("https://api.travelpayouts.com/v2/prices/latest?"+q,headers={"X-Access-Token":token})
    try:
        with urllib.request.urlopen(req,timeout=30) as r: data=json.load(r)
    except Exception:
        raise SystemExit("Provider request failed; check access and endpoint") from None
    if data.get("success") is not True or not isinstance(data.get("data"),list):
        raise SystemExit("Unexpected provider response")
    valid=[x for x in data["data"] if x.get("depart_date")==out and x.get("return_date")==back and x.get("number_of_changes")==0 and x.get("trip_class")==0 and x.get("actual") is True and isinstance(x.get("value"),(int,float)) and x["value"]>0]
    # Do not publish private trip details or send unverified currency/tax alerts.
    print("Cached candidates found:",len(valid))
    print("Currency and tax inclusion must be verified before enabling threshold alerts.")
if __name__=="__main__": main()
