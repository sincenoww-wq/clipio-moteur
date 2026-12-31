"""Quels flux de presse répondent depuis GitHub, et leur robots.txt l'autorise-t-il ?"""
import concurrent.futures as cf, datetime as dt, email.utils as eu, re, urllib.parse, urllib.request, urllib.robotparser as rp
import xml.etree.ElementTree as ET
UA = "ClipioBot/1.0 (+https://github.com/sincenoww-wq/clipio-moteur)"
F = {
"fr": ["https://www.francetvinfo.fr/titres.rss","https://www.francetvinfo.fr/france.rss","https://www.lemonde.fr/rss/une.xml","https://www.rfi.fr/fr/france/rss","https://www.20minutes.fr/feeds/rss-une.xml","https://www.ouest-france.fr/rss/une","https://www.lefigaro.fr/rss/figaro_actualites.xml","https://www.publicsenat.fr/feed","https://www.huffingtonpost.fr/rss/all_headline.xml","https://www.liberation.fr/arc/outboundfeeds/rss-all/?outputType=xml","https://www.bfmtv.com/rss/news-24-7/","https://www.la-croix.com/RSS/UNIVERS","https://www.sudouest.fr/rss.xml"],
"monde_fr": ["https://www.lemonde.fr/international/rss_full.xml","https://news.un.org/feed/subscribe/fr/news/all/rss.xml","https://www.rfi.fr/fr/monde/rss","https://www.francetvinfo.fr/monde.rss","https://fr.euronews.com/rss","https://rss.dw.com/xml/rss-fr-all","https://www.rts.ch/info/monde/?format=rss/news","https://ici.radio-canada.ca/rss/96"],
"dz": ["https://www.tsa-algerie.com/feed/","https://www.algerie360.com/feed/","https://www.aps.dz/fr/feed","https://www.aps.dz/?format=feed&type=rss","https://www.algerie-eco.com/feed/","https://elwatan-dz.com/feed","https://www.dzairdaily.com/feed/","https://observalgerie.com/feed/","https://www.algeriepatriotique.com/feed/","https://www.jeune-independant.net/feed/","https://lapatrienews.dz/feed/","https://www.rfi.fr/fr/tag/alg%C3%A9rie/rss","https://www.lemonde.fr/algerie/rss_full.xml"],
"us": ["https://feeds.npr.org/1003/rss.xml","https://feeds.npr.org/1001/rss.xml","https://www.cbsnews.com/latest/rss/us","https://abcnews.go.com/abcnews/usheadlines","https://www.pbs.org/newshour/feeds/rss/headlines","https://feeds.nbcnews.com/nbcnews/public/news","https://rss.politico.com/politics-news.xml","https://thehill.com/feed/","https://www.voanews.com/api/zq$omekvi_"],
"monde_en": ["https://feeds.npr.org/1004/rss.xml","https://feeds.bbci.co.uk/news/world/rss.xml","https://www.aljazeera.com/xml/rss/all.xml","https://news.un.org/feed/subscribe/en/news/all/rss.xml","https://rss.dw.com/xml/rss-en-world","https://www.cbsnews.com/latest/rss/world","https://abcnews.go.com/abcnews/internationalheadlines"],
}
def get(u, t=20):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"}), timeout=t) as r:
        return r.read()
def sonde(u):
    p = urllib.parse.urlparse(u)
    rob = "?"
    try:
        r = rp.RobotFileParser(); r.parse(get(f"{p.scheme}://{p.netloc}/robots.txt").decode("utf8", "ignore").splitlines())
        rob = "oui" if r.can_fetch("ClipioBot", u) else "NON"
    except Exception as e:
        rob = "abs:" + str(e)[:20]
    try:
        it = [x for x in ET.fromstring(get(u).strip()).iter() if x.tag.split("}")[-1] == "item"]
        ds, lg = [], []
        for i in it:
            t = {c.tag.split("}")[-1]: (c.text or "") for c in i}
            try: ds.append((dt.datetime.now(dt.timezone.utc) - eu.parsedate_to_datetime(t.get("pubDate", ""))).total_seconds() / 3600)
            except Exception: pass
            lg.append(len(re.sub("<[^>]+>", "", t.get("encoded") or t.get("description") or "")))
        j = sum(1 for d in ds if d < 24)
        return f"robots={rob:<8} items={len(it):<4} <24h={j:<4} texte~{sum(lg)//max(1,len(lg)):<6} {u}"
    except Exception as e:
        return f"robots={rob:<8} ECHEC {str(e)[:60]} {u}"
for k, l in F.items():
    print("==", k)
    with cf.ThreadPoolExecutor(8) as ex:
        for r in ex.map(sonde, l): print(r, flush=True)
