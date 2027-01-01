import json, urllib.request, datetime as dt, time
def g(u):
    r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 Clipio"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read())
L = {"4334": "Ligue 1", "4328": "Premier League", "4335": "Liga", "4332": "Serie A", "4331": "Bundesliga", "4480": "LDC"}
def l(e): return f"{e.get('dateEvent')} {e.get('strHomeTeam')} {e.get('intHomeScore')}-{e.get('intAwayScore')} {e.get('strAwayTeam')} r{e.get('intRound')}"
for i, n in L.items():
    try:
        e = g(f"https://www.thesportsdb.com/api/v1/json/123/eventspastleague.php?id={i}").get("events") or []
        print("PASSÉ", n, len(e), [l(x) for x in e][:4]); time.sleep(2)
        if e:
            d = g(f"https://www.thesportsdb.com/api/v1/json/123/eventsround.php?id={i}&r={e[0]['intRound']}&s={e[0]['strSeason']}").get("events") or []
            print("  JOURNÉE", len(d), [l(x) for x in d]); time.sleep(2)
    except Exception as x: print(n, x)
for k in range(1, 5):
    j = (dt.date.today() - dt.timedelta(days=k)).isoformat()
    for n in ("English_Premier_League", "French_Ligue_1"):
        try:
            d = g(f"https://www.thesportsdb.com/api/v1/json/123/eventsday.php?d={j}&l={n}").get("events") or []
            print("JOUR", j, n, len(d), [l(x) for x in d]); time.sleep(2)
        except Exception as x: print(j, n, x)
try:
    a = dt.date.today(); m = g("https://api.openligadb.de/getmatchdata/bl1"); print("OPENLIGA", len(m), json.dumps(m[0])[:900])
except Exception as x: print("openliga", x)
