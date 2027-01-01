"""Clipio — presse par pays : flash info (Short vertical) et journal du soir (vidéo longue horizontale).

Principe : 1) vraies dépêches (flux RSS)  2) l'IA choisit et rédige à partir de ces seules dépêches
3) l'IA relit chaque phrase contre la source, puis le code vérifie les chiffres  4) montage  5) publication à l'heure.
Un sujet qui ne passe pas le contrôle est retiré : mieux vaut un journal plus court qu'une info fausse.
"""
import asyncio
import concurrent.futures as cf
import datetime as dt
import email.utils
import html
import json
import os
import random
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
POLICES = os.path.join(ICI, "polices")
AGENT = "ClipioBot/1.0 (+https://github.com/sincenoww-wq/clipio-moteur)"
FPS = 30
C = None  # le module clipio, branché par tour()

PAYS = {
    "fr": {
        "nom": "France", "etiquette": "FRANCE", "fuseau": "Europe/Paris", "langue": "fr",
        "voix_flash": "fr-FR-HenriNeural", "voix_journal": "fr-FR-VivienneMultilingualNeural",
        "accent": (255, 92, 72), "fond": (15, 24, 58), "lieux": "france french paris marseille lyon", "decor": ["paris city", "paris night", "france flag"],
        "national": [("franceinfo", "https://www.francetvinfo.fr/titres.rss"), ("franceinfo", "https://www.francetvinfo.fr/france.rss"),
                     ("Le Monde", "https://www.lemonde.fr/rss/une.xml"), ("RFI", "https://www.rfi.fr/fr/france/rss"),
                     ("20 Minutes", "https://www.20minutes.fr/feeds/rss-une.xml"), ("Le Figaro", "https://www.lefigaro.fr/rss/figaro_actualites.xml"),
                     ("Libération", "https://www.liberation.fr/arc/outboundfeeds/rss-all/?outputType=xml"),
                     ("La Croix", "https://www.la-croix.com/RSS/UNIVERS"), ("BFMTV", "https://www.bfmtv.com/rss/news-24-7/")],
    },
    "dz": {
        "nom": "Algérie", "etiquette": "ALGÉRIE", "fuseau": "Africa/Algiers", "langue": "fr",
        "voix_flash": "fr-FR-RemyMultilingualNeural", "voix_journal": "fr-FR-DeniseNeural",
        "accent": (64, 201, 128), "fond": (8, 40, 32), "lieux": "algeria algiers algeri", "decor": ["algiers", "algeria flag", "mediterranean sea coast", "sahara desert"],
        "national": [("TSA", "https://www.tsa-algerie.com/feed/"), ("Algérie360", "https://www.algerie360.com/feed/"),
                     ("Algérie Éco", "https://www.algerie-eco.com/feed/"), ("ObservAlgérie", "https://observalgerie.com/feed/"),
                     ("Le Jeune Indépendant", "https://www.jeune-independant.net/feed/"), ("RFI", "https://www.rfi.fr/fr/tag/alg%C3%A9rie/rss")],
    },
    "us": {
        "nom": "United States", "etiquette": "USA", "fuseau": "America/New_York", "langue": "en",
        "voix_flash": "en-US-GuyNeural", "voix_journal": "en-US-AvaMultilingualNeural",
        "accent": (255, 196, 61), "fond": (18, 22, 46), "lieux": "usa us america united states washington new york manhattan brooklyn chicago los angeles california texas miami capitol", "decor": ["washington capitol", "new york city", "american flag"],
        "national": [("NPR", "https://feeds.npr.org/1001/rss.xml"), ("NPR", "https://feeds.npr.org/1003/rss.xml"),
                     ("CBS News", "https://www.cbsnews.com/latest/rss/us"), ("ABC News", "https://abcnews.go.com/abcnews/usheadlines"),
                     ("PBS NewsHour", "https://www.pbs.org/newshour/feeds/rss/headlines"), ("NBC News", "https://feeds.nbcnews.com/nbcnews/public/news"),
                     ("The Hill", "https://thehill.com/feed/")],
    },
}
MONDE = {
    "fr": [("Le Monde", "https://www.lemonde.fr/international/rss_full.xml"), ("ONU Info", "https://news.un.org/feed/subscribe/fr/news/all/rss.xml"),
           ("franceinfo", "https://www.francetvinfo.fr/monde.rss"), ("Euronews", "https://fr.euronews.com/rss"),
           ("RTS", "https://www.rts.ch/info/monde/?format=rss/news"), ("RFI", "https://www.rfi.fr/fr/monde/rss")],
    "en": [("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"), ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
           ("NPR", "https://feeds.npr.org/1004/rss.xml"), ("UN News", "https://news.un.org/feed/subscribe/en/news/all/rss.xml"),
           ("CBS News", "https://www.cbsnews.com/latest/rss/world"), ("ABC News", "https://abcnews.go.com/abcnews/internationalheadlines"),
           ("DW", "https://rss.dw.com/xml/rss-en-world")],
}
# éditions du flash : (nom, début, fin) en heure locale du pays ; le journal se prépare dès 17 h 30 pour 20 h
EDITIONS = [("matin", 6, 11), ("midi", 11, 16), ("soir", 16, 22)]
JOURNAL_DEBUT, JOURNAL_HEURE, JOURNAL_FIN = 17.5, 20, 2  # fin : 2 h du matin le lendemain

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
T = {
    "fr": {"flash": "FLASH INFO", "journal": "LE JOURNAL", "illus": "Images d'illustration", "sources": "Sources", "source": "Source", "dp": " :",
           "matin": "MATIN", "midi": "MIDI", "soir": "SOIR", "monde": "MONDE", "titres": "Les titres",
           "fin_flash": "Abonnez-vous pour ne pas rater le prochain flash.",
           "vers_monde": "On passe maintenant à l'actualité dans le monde.",
           "note": "Texte rédigé avec l'aide de l'IA à partir des dépêches citées, voix de synthèse, images d'illustration."},
    "en": {"flash": "NEWS FLASH", "journal": "EVENING NEWS", "illus": "Illustrative footage", "sources": "Sources", "source": "Source", "dp": ":",
           "matin": "MORNING", "midi": "MIDDAY", "soir": "EVENING", "monde": "WORLD", "titres": "Tonight's headlines",
           "fin_flash": "Subscribe so you don't miss the next update.",
           "vers_monde": "Now, the news from around the world.",
           "note": "Written with the help of AI from the reports cited, synthetic voice, illustrative footage."},
}


def est_presse(style):
    return str(style or "").startswith(("presse_", "journal_"))


def est_journal(style):
    return str(style or "").startswith("journal_")


def pays_de(style):
    return PAYS[style.split("_", 1)[1]]


def date_longue(j, langue):
    if langue == "en":
        return f"{j:%A}, {j:%B} {j.day}, {j.year}"
    return f"{JOURS[j.weekday()]} {'1er' if j.day == 1 else j.day} {MOIS[j.month - 1]} {j.year}"


# ---------------------------------------------------------------- dépêches
def _texte(x):
    x = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", x or "", flags=re.S | re.I)
    x = html.unescape(re.sub(r"<[^>]+>", " ", x))
    return re.sub(r"\s+", " ", x).strip()


def _flux(source, url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        racine = ET.fromstring(r.read().strip())
    out = []
    for it in (x for x in racine.iter() if x.tag.split("}")[-1] == "item"):
        ch = {}
        for c in it:
            ch.setdefault(c.tag.split("}")[-1], c.text or "")
        try:
            quand = email.utils.parsedate_to_datetime(ch.get("pubDate") or ch.get("date") or "")
            quand = quand if quand.tzinfo else quand.replace(tzinfo=dt.timezone.utc)
        except Exception:
            continue
        titre, resume, corps = _texte(ch.get("title")), _texte(ch.get("description")), _texte(ch.get("encoded"))
        if titre:
            out.append({"source": source, "titre": titre, "texte": (corps if len(corps) > len(resume) else resume)[:1700],
                        "lien": (ch.get("link") or "").strip(), "quand": quand})
    return out


def depeches(flux, heures, maxi):
    """Dépêches récentes, sans doublon, en alternant les sources pour qu'aucune ne domine."""
    limite = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=heures)
    par = {}

    def lire(f):
        try:
            return f[0], _flux(*f)
        except Exception as e:
            C.log("  flux", f[0], str(e)[:80])
            return f[0], []
    with cf.ThreadPoolExecutor(8) as ex:
        for source, l in ex.map(lire, flux):
            par.setdefault(source, []).extend(x for x in l if x["quand"] >= limite)
    vus, out = set(), []
    for l in par.values():
        l.sort(key=lambda x: x["quand"], reverse=True)
    while len(out) < maxi and any(par.values()):
        for l in par.values():
            if l:
                x = l.pop(0)
                cle = re.sub(r"\W+", "", x["titre"].lower())[:60]
                if cle not in vus:
                    vus.add(cle)
                    out.append(x)
    return out[:maxi]


# ---------------------------------------------------------------- rédaction et contrôle
# modèles gratuits, du meilleur au plus léger : chacun a sa propre limite (environ 20 demandes par jour), on passe au suivant quand elle est atteinte
MODELES = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-4-hydrogen", "gemini-3.6-flash", "gemini-helium", "gemini-3-flash-preview",
           "gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
_EPUISES = set()
_RATES = {}


def gemini(consigne, temperature):
    corps = {"contents": [{"parts": [{"text": consigne}]}], "generationConfig": {"responseMimeType": "application/json", "temperature": temperature}}
    for passage in range(2):
        for m in MODELES:
            for essai in range(2):
                if m in _EPUISES:
                    break
                try:
                    d = C.http(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", corps, {"x-goog-api-key": C.GEM}, timeout=120)
                    txt = "".join(q.get("text", "") for q in d["candidates"][0]["content"]["parts"] if not q.get("thought"))
                    r = json.loads(re.sub(r"^```(json)?|```$", "", txt.strip()))
                    C.log(f"  IA : {m}")
                    return r
                except urllib.error.HTTPError as e:
                    b = e.read().decode("utf8", "ignore")
                    delai = float((re.findall(r'"retryDelay": "([\d.]+)s"', b) or ["20"])[0])
                    if e.code == 404 or (e.code == 429 and delai > 300):
                        _EPUISES.add(m)  # limite du jour atteinte ou modèle retiré : inutile d'insister pendant ce tour
                    elif e.code == 429:
                        time.sleep(min(delai + 1, 60))
                    else:
                        time.sleep(6)
                        _RATES[m] = _RATES.get(m, 0) + 1
                except Exception as e:  # trop lent ou réponse illisible
                    C.log(f"  IA {m} : {str(e)[:80]}")
                    _RATES[m] = _RATES.get(m, 0) + (2 if "timed out" in str(e) else 1)
                    if _RATES[m] >= 4 or "timed out" in str(e):
                        _EPUISES.add(m)
                    break
                if _RATES.get(m, 0) >= 4 and "lite" not in m:
                    _EPUISES.add(m)  # serveur surchargé : on ne perd plus de temps dessus pendant ce tour
        time.sleep(30)
    raise RuntimeError("IA gratuite indisponible pour l'instant")


REGLES = """RÈGLES ABSOLUES
- Tu n'utilises QUE les faits écrits dans les dépêches fournies. Rien de ta mémoire, aucun contexte ajouté, aucune supposition.
- Ton neutre de journaliste d'agence : aucun avis, aucun adjectif de jugement, aucun parti pris politique, aucune ironie.
- Une accusation, une enquête ou un chiffre contesté est toujours attribué (« selon… », « d'après… ») et mis au conditionnel. Présomption d'innocence.
- Jamais le nom d'un mineur, d'une victime ou d'un simple particulier. Pas de détail macabre.
- Tu reformules entièrement : ne recopie aucune phrase des dépêches.
- Chaque nombre est écrit en chiffres, exactement comme dans la dépêche.
- Un sujet = un seul fait. Ne réunis jamais deux faits différents dans le même sujet.
- Écarte : crimes et violences sur des enfants, potins, people, horoscope, publicité, jeux, météo sans danger, faits divers sordides, tribunes et éditoriaux, sujets trop vagues."""


def _bloc(deps, debut=0):
    return "\n".join(f"[{i + debut}] ({d['source']}, {d['quand']:%d/%m %H:%M} UTC) {d['titre']} — {d['texte']}" for i, d in enumerate(deps))


def rediger(p, genre, deps, deja, jour, combien):
    """genre : flash, national ou monde."""
    langue = "français" if p["langue"] == "fr" else "anglais américain (American English)"
    if genre == "flash":
        forme = f"""Tu prépares un flash info vertical de 45 secondes sur l'actualité en {p['nom']}.
- Exactement 5 sujets qui concernent {p['nom']}, le plus fort en premier, thèmes variés (les 2 derniers sont des réserves).
- Chaque sujet : 2 phrases de 10 à 18 mots. La 1re donne directement l'information la plus forte, sans formule d'introduction."""
    else:
        ou = f"en {p['nom']}, uniquement des sujets qui concernent {p['nom']}" if genre == "national" else \
            f"dans le monde, hors {p['nom']}, dans des régions différentes"
        forme = f"""Tu prépares la partie « {genre} » du journal du soir ({date_longue(jour, 'fr')}) : l'actualité {ou}.
- {combien} sujets, du plus important au plus léger, thèmes variés : politique, économie, société, justice, santé, éducation, environnement, culture, sport.
- Le 1er sujet est développé en 5 à 6 phrases. Les autres en 3 à 5 phrases. Chaque phrase fait 14 à 24 mots.
- Regroupe TOUTES les dépêches qui parlent du même fait et utilise les détails de chacune : qui, quoi, où, quand, combien, réactions, suite attendue.
- Une dépêche pauvre donne un sujet de 2 phrases : ne meuble jamais."""
    s = gemini(f"""Tu es rédacteur en chef d'une chaîne d'information. Tu écris en {langue}.
{forme}
{REGLES}
Sujets déjà traités dans nos dernières éditions, à ne pas reprendre sauf élément vraiment nouveau : {' ; '.join(deja[-40:]) or 'aucun'}.

DÉPÊCHES
{_bloc(deps)}

Réponds uniquement en JSON (textes en {langue}) :
{{"sujets": [{{"ids": [numéros des dépêches utilisées],
"rubrique": "1 mot parmi : {'politics, economy, society, justice, health, sports, culture, weather, world' if p['langue'] == 'en' else 'politique, économie, société, justice, santé, sport, culture, éducation, environnement, international'}",
"bandeau": "titre factuel de 6 à 9 mots avec un verbe, 58 caractères max, sans point final",
"phrases": ["..."],
"recherches": ["pour chaque phrase, 2 mots en anglais : un lieu, un objet ou un paysage qu'une banque de vidéos possède forcément (ex : parliament building, storm clouds, prison, cargo port, bank notes, train station, courthouse). Jamais de personne, de violence, d'accident ni d'idée abstraite"]}}],
"titre": "titre YouTube factuel de 60 caractères max qui cite les 2 sujets principaux, sans les mots journal, flash ou info, sans date, sans exagération ni emoji",
"resume": "2 phrases neutres qui résument les principaux faits"}}""", 0.3)
    if isinstance(s, list):
        s = {"sujets": s}
    bons = []
    for x in s.get("sujets") or []:
        ids = [int(i) for i in x.get("ids") or [] if str(i).isdigit() and int(i) < len(deps)]
        ph = [normaliser(q, p["langue"]) for q in x.get("phrases") or [] if str(q).strip()]
        if ids and ph and x.get("bandeau"):
            x.update(ids=ids, phrases=ph, bandeau=normaliser(x["bandeau"], p["langue"]).rstrip("."), deps=[deps[i] for i in ids],
                     zone="monde" if genre == "monde" else "national")
            x["recherches"] = [str(q) for q in (x.get("recherches") or [])][:len(ph)]
            bons.append(x)
    s["sujets"] = bons
    return s


def normaliser(q, langue):
    """Écriture lisible à l'écran et bien prononcée : « 91.606 » se lit sinon « 91 virgule 606 »."""
    q = re.sub(r"\s+", " ", str(q)).strip()
    if langue == "fr":
        q = re.sub(r"\bEtat(s?)\b", r"État\1", q)
        q = re.sub(r"(?<=\d)[.\u00a0\u202f](?=\d{3}(?!\d))", " ", q)
        q = re.sub(r"\bDA\b", "dinars", q)
        q = re.sub(r"(milliards?|millions?) dinars", r"\1 de dinars", q)
    return q


def _nombres(t):
    out = set()
    for n in re.findall(r"\d(?:[\d\s\u00a0\u202f.,]*\d)?", t):
        n = re.sub(r"[\s\u00a0\u202f]", "", n)
        n = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", n).replace(",", ".")
        out.add(n.rstrip("0").rstrip(".") if "." in n else n)
    return out


UNITES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11,
          "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "vingt": 20, "vingts": 20, "trente": 30, "quarante": 40,
          "cinquante": 50, "soixante": 60, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
          "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
CENTAINES, MILLIERS = {"cent", "cents", "hundred"}, {"mille", "thousand"}


def nombres_en_mots(t):
    """« soixante-trois départements » -> {63} : un nombre écrit en lettres est contrôlé comme les autres."""
    out, total, cours, actif = set(), 0, 0, False
    for m in re.findall(r"[a-zà-ÿ]+|[^\sa-zà-ÿ-]+", t.lower()) + ["."]:
        if m in UNITES:
            v = UNITES[m]
            cours = cours - 4 + 80 if m.startswith("vingt") and cours % 100 == 4 else cours + v
            actif = True
        elif m in CENTAINES:
            cours, actif = max(1, cours) * 100, True
        elif m in MILLIERS:
            total, cours, actif = total + max(1, cours) * 1000, 0, True
        elif m in ("et", "and") and actif:
            continue
        elif actif:
            out.add(total + cours)
            total, cours, actif = 0, 0, False
    return out


PARTI_PRIS = re.compile(r"\b(escalad\w*|escalation|dramatiques?|spectaculaires?|heureusement|malheureusement|hélas|shocking|stunning|northern neighbor|crée un vide)\b", re.I)
JUGEMENT = re.compile(r"\b(majeure?s?|historiques?|inédite?s?|spectaculaires?|dramatiques?|escalad\w*|heureusement|malheureusement|hélas|remarquables?|"
                      r"exceptionnel\w*|scandal\w*|polémiques?|unprecedented|historic|dramatic|escalation|shocking|controversial|massive|stunning)\b", re.I)


def _en_lettres(t):
    """Nombres écrits en lettres dans la source : le script les écrit en chiffres, ce n'est pas une erreur."""
    mots = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11,
            "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50,
            "soixante": 60, "cent": 100, "mille": 1000, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
            "fifty": 50, "sixty": 60, "hundred": 100, "thousand": 1000, "premier": 1, "première": 1, "first": 1, "second": 2, "third": 3}
    return {str(mots[m]) for m in re.findall(r"\w+", t.lower()) if m in mots}


ATTRIBUE = re.compile(r"selon|d.après|affirm|indiqu|annonc|déclar|estim|précis|rapport|according|said|says|report|officials|announc|told", re.I)


def controler(p, sujets, jour):
    """Deuxième lecture par l'IA contre les sources, puis contrôle des chiffres par le code. Renvoie les sujets sûrs."""
    if not sujets:
        return []
    bloc = "\n\n".join(f"SUJET {k}\nSource(s) :\n" + "\n".join(f"- ({d['source']}) {d['titre']} — {d['texte']}" for d in x["deps"][:4]) +
                       "\nTexte à vérifier :\n" + json.dumps({"bandeau": x["bandeau"], "phrases": x["phrases"]}, ensure_ascii=False)
                       for k, x in enumerate(sujets))
    r = gemini(f"""Tu es vérificateur dans une rédaction. Pour chaque sujet, compare le texte à ses sources, mot à mot.
Refuse ou corrige : fait absent des sources, cause ou conséquence ajoutée, nom, fonction, lieu, date ou chiffre différent, commentaire ou mise en perspective, accusation présentée comme un fait établi,
avis ou adjectif de jugement, nom d'un mineur, d'une victime ou d'un particulier.
Dans un conflit, chaque affirmation est attribuée à celui qui la fait.
Une phrase vague, incomplète ou sans fait précis (« La mesure prévoit une exception. », « Il a aussi évoqué ses réformes. ») devient "".
Un sujet qui mélange deux faits sans lien : garde seulement les phrases du fait annoncé par le bandeau, les autres deviennent "".
Garde le même nombre de phrases quand c'est possible, la même langue, et des phrases orales. Une phrase impossible à corriger devient "".

{bloc}

Réponds uniquement en JSON : [{{"sujet": 0, "verdict": "ok" | "corrige" | "rejet", "bandeau": "58 caractères max", "phrases": ["..."],
"sensible": true si le sujet parle de morts, d'une accusation ou d'une enquête contre quelqu'un, de santé ou d'un conflit, sinon false, "raison": "courte"}}]""", 0.0)
    if isinstance(r, dict):
        r = r.get("sujets") or r.get("resultats") or [r]
    verdicts = {int(v.get("sujet", -1)): v for v in r if isinstance(v, dict)}
    surs = []
    for k, x in enumerate(sujets):
        v = verdicts.get(k)
        if not v or v.get("verdict") not in ("ok", "corrige"):
            C.log(f"  retiré : {x['bandeau']} ({(v or {}).get('raison', 'non vérifié')})")
            continue
        if v["verdict"] == "corrige" and v.get("phrases"):
            x["phrases"] = [normaliser(q, p["langue"]) for q in v["phrases"]]
            x["bandeau"] = normaliser(v.get("bandeau") or x["bandeau"], p["langue"]).rstrip(".")
        source = " ".join(f"{d['titre']} {d['texte']} {d['quand']:%d %Y}" for d in x["deps"])
        permis = _nombres(source) | _en_lettres(source) | {str(n) for n in nombres_en_mots(source)} | {str(jour.year), str(jour.day)}
        bas = source.lower()
        rech = x["recherches"] + [""] * len(x["phrases"])
        gardees = []
        for q, m in zip(x["phrases"], rech):
            inconnus = (_nombres(q) | {str(n) for n in nombres_en_mots(q) if n > 12}) - permis
            avis = [m.group(0) for m in JUGEMENT.finditer(q) if m.group(0).lower()[:6] not in bas] + PARTI_PRIS.findall(q)
            if inconnus or avis:
                C.log(f"  phrase retirée ({'chiffre absent de la source' if inconnus else 'jugement'} {sorted(inconnus) or avis}) : {q[:80]}")
            elif q:
                gardees.append((q, m))
        if _nombres(x["bandeau"]) - permis or not gardees or (len(x["phrases"]) > 1 and len(gardees) < 2):
            C.log(f"  retiré : {x['bandeau']} (chiffres ou contenu insuffisants)")
            continue
        if v.get("sensible") and len({d["source"] for d in x["deps"]}) < 2 and not any(ATTRIBUE.search(q) for q, _ in gardees):
            C.log(f"  retiré : {x['bandeau']} (sensible, une seule source, sans attribution)")
            continue
        x["phrases"], x["recherches"] = [q for q, _ in gardees], [m for _, m in gardees]
        surs.append(x)
    return surs


# ---------------------------------------------------------------- voix
SECOURS_VOIX = {"fr": ["fr-FR-HenriNeural", "fr-FR-DeniseNeural"], "en": ["en-US-GuyNeural", "en-US-JennyNeural", "en-US-AriaNeural"]}


async def _parler(texte, voix, vitesse, f):
    import edge_tts
    try:
        com = edge_tts.Communicate(texte, voix, rate=vitesse, boundary="WordBoundary")
    except TypeError:
        com = edge_tts.Communicate(texte, voix, rate=vitesse)
    mots = []
    with open(f, "wb") as s:
        async for c in com.stream():
            if c["type"] == "audio":
                s.write(c["data"])
            elif c["type"] == "WordBoundary":
                mots.append((c["offset"] / 1e7, (c["offset"] + c["duration"]) / 1e7, c["text"]))
    return mots


def dire(texte, voix, vitesse, f):
    for essai in range(4):
        try:
            mots = asyncio.run(_parler(texte, voix, vitesse, f))
            d = C.duree(f)
            if d > 0:
                if not mots:
                    ws = texte.split()
                    mots = [(i * d / len(ws), (i + 1) * d / len(ws), w) for i, w in enumerate(ws)]
                return d, mots
        except Exception as e:
            C.log("  voix", str(e)[:100])
        time.sleep(3 * (essai + 1))
    raise RuntimeError("Synthèse vocale impossible")


# ---------------------------------------------------------------- habillage (images PNG transparentes)
def police(nom, taille):
    from PIL import ImageFont
    return ImageFont.truetype(os.path.join(POLICES, nom + ".otf"), taille)


GRAS, FORT, DEMI, MOYEN = "InterDisplay-ExtraBold", "InterDisplay-Bold", "Inter-SemiBold", "Inter-Medium"
ENCRE = (11, 14, 26)


def couper(d, texte, pol, large, lignes):
    """Coupe un texte en lignes qui tiennent dans la largeur ; None s'il en faut trop."""
    out, l = [], ""
    for m in texte.split():
        essai = (l + " " + m).strip()
        if d.textlength(essai, font=pol) <= large:
            l = essai
        else:
            if l:
                out.append(l)
            l = m
    out.append(l)
    return out if len(out) <= lignes and all(d.textlength(x, font=pol) <= large for x in out) else None


def ajuster(d, texte, nom, tailles, large, lignes):
    for t in tailles:
        pol = police(nom, t)
        l = couper(d, texte, pol, large, lignes)
        if l:
            return pol, t, l
    pol = police(nom, tailles[-1])
    mots = texte.split()
    while len(mots) > 1 and not couper(d, " ".join(mots) + "…", pol, large, lignes):
        mots.pop()
    return pol, tailles[-1], couper(d, " ".join(mots) + "…", pol, large, lignes) or [texte[:30]]


def noms_sources(deps, maxi=3):
    return " · ".join(list(dict.fromkeys(d["source"] for d in deps))[:maxi])


def voile(W, H, f, haut, bas):
    """Dégradé sombre en haut et en bas pour garder le texte lisible sur n'importe quelle image."""
    from PIL import Image
    im = Image.new("L", (1, H))
    for y in range(H):
        a = max(haut[1] * max(0, 1 - y / haut[0]), bas[1] * max(0, 1 - (H - y) / bas[0]), 40)
        im.putpixel((0, y), int(a))
    r = Image.new("RGBA", (W, H), ENCRE + (0,))
    r.putalpha(im.resize((W, H)))
    r.save(f)


def carte_flash(p, sujet, k, n, edition, jour, f_fixe, f_carte):
    from PIL import Image, ImageDraw
    t = T[p["langue"]]
    im = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x, y = 60, 150
    pol = police(GRAS, 44)
    l1 = d.textlength(t["flash"], font=pol)
    d.rectangle((x, y, x + l1 + 44, y + 76), fill=p["accent"])
    d.text((x + 22, y + 38), t["flash"], font=pol, fill=ENCRE, anchor="lm")
    l2 = d.textlength(p["etiquette"], font=pol)
    d.rectangle((x + l1 + 44, y, x + l1 + l2 + 88, y + 76), fill=(255, 255, 255))
    d.text((x + l1 + 66, y + 38), p["etiquette"], font=pol, fill=ENCRE, anchor="lm")
    quand = f"{jour:%d/%m}" if p["langue"] == "fr" else f"{jour:%b} {jour.day}"
    d.text((1020, y + 38), f"{quand}  {t[edition]}", font=police(DEMI, 32), fill=(255, 255, 255), anchor="rm")
    larg = (960 - 14 * (n - 1)) / n
    for i in range(n):  # avancement : un trait par sujet
        a = x + i * (larg + 14)
        d.rectangle((a, y + 100, a + larg, y + 108), fill=p["accent"] if i <= k else (255, 255, 255, 90))
    im.save(f_fixe)
    im = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pol, taille, lignes = ajuster(d, sujet["bandeau"], GRAS, (78, 72, 66, 60, 54), 850, 3)
    h = 44 + len(lignes) * int(taille * 1.14) + 26 + 40 + 40
    d.rectangle((60, 300, 1020, 300 + h), fill=ENCRE + (232,))
    d.rectangle((60, 300, 72, 300 + h), fill=p["accent"])
    yy = 300 + 40
    for l in lignes:
        d.text((112, yy), l, font=pol, fill=(255, 255, 255))
        yy += int(taille * 1.14)
    bas = f"{noms_sources(sujet['deps'])}  |  {t['illus']}"
    ps = next((police(MOYEN, z) for z in (30, 28, 26, 24, 22) if d.textlength(bas, font=police(MOYEN, z)) <= 870), police(MOYEN, 22))
    d.text((112, yy + 26), bas, font=ps, fill=(196, 202, 220))
    im.save(f_carte)


def carte_journal(p, sujet, jour, f_fixe, f_carte):
    from PIL import Image, ImageDraw
    t = T[p["langue"]]
    im = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pol = police(GRAS, 34)
    l1 = d.textlength(t["journal"], font=pol)
    d.rectangle((80, 60, 80 + l1 + 40, 122), fill=p["accent"])
    d.text((100, 91), t["journal"], font=pol, fill=ENCRE, anchor="lm")
    l2 = d.textlength(p["etiquette"], font=pol)
    d.rectangle((120 + l1, 60, 160 + l1 + l2, 122), fill=(255, 255, 255))
    d.text((140 + l1, 91), p["etiquette"], font=pol, fill=ENCRE, anchor="lm")
    d.text((190 + l1 + l2, 91), date_longue(jour, p["langue"]), font=police(DEMI, 28), fill=(255, 255, 255), anchor="lm")
    d.text((1840, 91), t["illus"], font=police(MOYEN, 24), fill=(214, 219, 232), anchor="rm")
    im.save(f_fixe)
    im = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pol, taille, lignes = ajuster(d, sujet["bandeau"], GRAS, (68, 62, 56, 50), 1330, 2)
    h = 34 + len(lignes) * int(taille * 1.14) + 18 + 32 + 30
    y = 1000 - h
    rub = (t["monde"] if sujet["zone"] == "monde" else str(sujet.get("rubrique") or p["nom"]).upper())[:22]
    pr = police(GRAS, 30)
    d.rectangle((80, y - 54, 80 + d.textlength(rub, font=pr) + 40, y), fill=(255, 255, 255) if sujet["zone"] == "monde" else p["accent"])
    d.text((100, y - 27), rub, font=pr, fill=ENCRE, anchor="lm")
    larg = max(max(d.textlength(l, font=pol) for l in lignes) + 90, 620)
    src = f"{t['sources'] if len({q['source'] for q in sujet['deps']}) > 1 else t['source']}{t['dp']} {noms_sources(sujet['deps'], 4)}"
    ps = police(MOYEN, 28)
    larg = max(larg, d.textlength(src, font=ps) + 90)
    d.rectangle((80, y, 80 + larg, y + h), fill=ENCRE + (236,))
    yy = y + 28
    for l in lignes:
        d.text((120, yy), l, font=pol, fill=(255, 255, 255))
        yy += int(taille * 1.14)
    d.text((120, yy + 18), src, font=ps, fill=(196, 202, 220))
    im.save(f_carte)


def carte_titres(p, jour, titres, actif, f):
    """Ouverture : les titres du jour, celui qui est lu ressort."""
    from PIL import Image, ImageDraw
    t = T[p["langue"]]
    im = Image.new("RGBA", (1920, 1080), p["fond"] + (214,))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 28, 1080), fill=p["accent"])
    d.text((140, 116), t["journal"].capitalize() if p["langue"] == "fr" else "Evening News", font=police(GRAS, 118), fill=(255, 255, 255))
    d.text((146, 268), f"{p['nom']}  |  {date_longue(jour, p['langue'])}", font=police(DEMI, 42), fill=p["accent"])
    y = 400
    for i, x in enumerate(titres):
        fort = actif is None or i == actif
        pol, taille, l = ajuster(d, x, FORT, (54, 50, 46, 42), 1560, 1)
        if i == actif:
            d.rectangle((140, y - 4, 152, y + 74), fill=p["accent"])
        d.text((186, y + 35), l[0], font=pol, fill=(255, 255, 255) if fort else (146, 155, 182), anchor="lm")
        y += 122
    im.save(f)


def carte_pleine(p, grand, petit, f):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (1920, 1080), p["fond"] + (206,))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 28, 1080), fill=p["accent"])
    pol, taille, l = ajuster(d, grand, GRAS, (132, 116, 100, 84), 1560, 2)
    y = 540 - len(l) * int(taille * 1.1) // 2 - 40
    for x in l:
        d.text((140, y), x, font=pol, fill=(255, 255, 255))
        y += int(taille * 1.1)
    d.text((146, y + 28), petit, font=police(DEMI, 42), fill=p["accent"])
    im.save(f)


def miniature(p, jour, sujets, fond, f):
    from PIL import Image, ImageDraw, ImageFilter
    t = T[p["langue"]]
    try:
        im = Image.open(fond).convert("RGB").resize((1280, 720)).filter(ImageFilter.GaussianBlur(2))
    except Exception:
        im = Image.new("RGB", (1280, 720), p["fond"])
    im = Image.blend(im, Image.new("RGB", (1280, 720), p["fond"]), 0.62)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 24, 720), fill=p["accent"])
    pol = police(GRAS, 46)
    ent = f"{t['journal']}  {p['etiquette']}"
    d.rectangle((80, 62, 80 + d.textlength(ent, font=pol) + 48, 138), fill=p["accent"])
    d.text((104, 100), ent, font=pol, fill=ENCRE, anchor="lm")
    pol, taille, l = ajuster(d, sujets[0]["bandeau"], GRAS, (108, 98, 88, 78, 68), 1110, 4)
    y = 190
    for x in l:
        d.text((80, y), x, font=pol, fill=(255, 255, 255))
        y += int(taille * 1.1)
    quand = date_longue(jour, p["langue"])
    d.text((82, 640), quand[0].upper() + quand[1:], font=police(DEMI, 40), fill=p["accent"], anchor="lm")
    im.save(f, quality=92)


# ---------------------------------------------------------------- montage
# jamais dans un sujet d'information : effets, dessins, images générées, et personnes reconnaissables (on croirait voir l'intéressé)
INTERDIT = re.compile(r"alien|neon|fantasy|abstract|sci-?fi|futur|\b3d\b|render|animat|cartoon|generated|\bai\b|robot|loop|background|wallpaper|green ?screen|chroma|"
                      r"particle|glitch|hologra|cyberpunk|magic|horror|halloween|christmas|santa|wedding|party|dance|sexy|bikini|toy|game|"
                      r"\b(wo)?m[ae]n\b|\bboy|\bgirl|child|\bkid|baby|portrait|\bface|model|businessm|businessw|couple|selfie|gun|weapon|blood|corpse|"
                      r"\bpeople|\bperson|pedestrian|meeting|conference|presentation|speaker|politician|president|election|\bvote|interview|businesspe|\b20[12]\d\b", re.I)
# un lieu reconnaissable d'un autre pays tromperait : on l'écarte, sauf si la recherche ou le pays de la chaîne le nomme
AILLEURS = re.compile(r"\busa?\b|america|united states|washington|new york|manhattan|brooklyn|chicago|los angeles|california|las vegas|texas|miami|capitol|"
                      r"canad|mexic|brazil|argentin|peru|chile|colombia|cuba|france|french|paris|marseille|\blyon|german|berlin|munich|hamburg|spain|spanish|barcelona|"
                      r"madrid|ital|\brome|milan|venice|portug|lisbon|london|england|\buk\b|britain|british|scotland|ireland|dublin|netherland|dutch|holland|amsterdam|"
                      r"belgi|brussels|switzerland|swiss|austria|vienna|czech|prague|poland|warsaw|hungar|budapest|roman|greece|greek|athens|turk|istanbul|russia|moscow|"
                      r"kremlin|ukrain|india|delhi|mumbai|pakistan|bangladesh|sri lanka|china|chinese|beijing|shanghai|hong kong|taiwan|japan|tokyo|osaka|kyoto|korea|seoul|"
                      r"vietnam|hanoi|saigon|ho chi minh|thai|bangkok|indonesia|bali\b|malaysia|kuala|singapore|philippin|australia|sydney|melbourne|new zealand|dubai|emirates|"
                      r"qatar|saudi|egypt|cairo|moroc|marrakech|algeri|algiers|tunis|kenya|nigeria|south africa|cape town|norway|sweden|stockholm|finland|denmark|iceland|sofia|"
                      r"bulgari|serbia|croatia|fiji|puerto|edinburgh|nepal|tibet|montreal|philadelphia|arizona", re.I)
# jolies images sans rapport avec l'info : gardées seulement si la recherche les demande
HORS_SUJET = re.compile(r"bird|sparrow|gull|animal|insect|\bbee|butterfly|\bcats?\b|\bdogs?\b|horse|coffee|\bcup|\bmug|\btea\b|food|cook|breakfast|flower|garden|"
                        r"ferris|carousel|firework|candle|vinyl|turntable|music|guitar|snowfall|holiday|vacation|temple|monaster|castle|cathedral|church|skull|"
                        r"skelet|\bcow|cattle|lifeguard|abandon|\bruin|urbex|cycling|bicycle|classic car|smash|piggy|comics|jellyfish|aurora|carpent|woodwork|handmade", re.I)
_SOC = ["city traffic", "city street", "train station", "highway traffic", "bridge city", "buildings aerial", "subway train"]
_ECO = ["business district", "euro money", "container port", "skyscrapers city", "factory industry", "stock market", "warehouse", "office building"]
_POL = ["government building", "city hall", "flags wind", "documents desk", "typing keyboard", "buildings aerial"]
_MON = ["earth globe", "world map", "airplane sky", "city night", "ocean aerial", "mountains aerial", "road aerial"]
_SAN = ["hospital", "laboratory", "ambulance", "medicine pills", "microscope"]
_JUS = ["courthouse", "gavel", "law books", "police car", "documents desk"]
SECOURS = {"politique": _POL, "politics": ["capitol washington"] + _POL, "économie": _ECO, "economie": _ECO, "economy": ["dollar money"] + _ECO, "justice": _JUS,
           "santé": _SAN, "sante": _SAN, "health": _SAN, "sport": ["stadium", "football field", "running track"], "sports": ["stadium", "football field"],
           "culture": ["theater", "museum", "library", "cinema"], "société": _SOC, "societe": _SOC, "society": _SOC, "international": _MON, "world": _MON,
           "environnement": ["storm clouds", "forest aerial", "wind turbines", "ocean waves", "river aerial"], "weather": ["storm clouds", "rain street", "ocean waves"],
           "éducation": ["classroom", "library", "school building", "books library"], "education": ["classroom", "library", "school building"]}
_BANQUE = {}


def _pixabay(q, permis=""):
    """Vidéos filmées (pas d'animation) dont les mots-clés correspondent vraiment à la recherche."""
    if (q, permis) in _BANQUE:
        return _BANQUE[(q, permis)]
    cle, out = os.environ.get("PIXABAY_KEY"), []
    if cle:
        try:
            u = urllib.parse.urlencode({"key": cle, "q": q[:90], "video_type": "film", "safesearch": "true", "per_page": 80})
            utiles = [m.lower().rstrip("s") for m in q.split() if len(m) > 2]
            for h in C.http("https://pixabay.com/api/videos/?" + u, timeout=40).get("hits") or []:
                tags = (h.get("tags") or "").lower()
                complet = all(re.search(r"\b" + re.escape(m), tags) for m in utiles)  # tous les mots de la recherche, pas un sur deux
                hors = [m.group(0) for m in HORS_SUJET.finditer(tags) if m.group(0).strip().lower() not in q.lower()]
                v = h["videos"].get("large") or {}
                v = v if v.get("url") and (v.get("height") or 0) <= 2200 else h["videos"].get("medium") or {}
                ailleurs = [m.group(0).lower() for m in AILLEURS.finditer(tags) if m.group(0).lower() not in f"{q} {permis}".lower()]
                if complet and utiles and v.get("url") and not ailleurs and not hors and not INTERDIT.search(tags):
                    out.append((0, len(out), h["id"], h.get("duration") or 0, v["url"], tags))
        except Exception as e:
            C.log("  Pixabay", str(e)[:100])
            return []
    _BANQUE[(q, permis)] = sorted(out)
    return _BANQUE[(q, permis)]


def _prendre(q, f, graine, dd, deja, permis=""):
    l = [x for x in _pixabay(q, permis) if x[2] not in deja and x[3] >= min(dd, 5)]
    if not l:
        return False
    x = random.Random(graine).choice(l[:8])
    deja.add(x[2])
    try:
        open(f, "wb").write(C.http(x[4], timeout=120, brut=True))
        return True
    except Exception as e:
        C.log("  téléchargement", str(e)[:80])
        return False


def visuel(mots, d, k, graine, dd, deja, decor, rubrique="", permis=""):
    """Vidéo d'illustration générique : la recherche précise, sinon le thème de la rubrique, sinon le pays."""
    v = f"{d}/m{k}.mp4"
    mots = re.sub(r"[^\w\s]", " ", mots or "").strip()
    secours = list(SECOURS.get(str(rubrique).lower().strip(), _SOC)) if mots else []
    random.Random(graine).shuffle(secours)  # varie les plans d'un sujet à l'autre
    for q in dict.fromkeys([m for m in (mots, " ".join(mots.split()[:2])) if m] + secours + decor):
        if _prendre(q, v, graine, dd, deja, permis):
            return v, "video"
    return None, None


def sous_titres(mots, f, p, y=1250):
    couleur = "&H%02X%02X%02X&" % p["accent"][::-1]
    t = C.ass_temps
    out = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           "Style: Mot,Inter Display ExtraBold,88,&H00FFFFFF,&H00FFFFFF,&H001A0E0B,&H96000000,0,0,0,0,100,100,0,0,1,7,2,5,60,60,0,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    groupes, g = [], []
    for w in mots:
        if g and (len(g) >= 3 or sum(len(x[2]) + 1 for x in g) + len(w[2]) > 19):
            groupes.append(g)
            g = []
        g.append(w)
    if g:
        groupes.append(g)
    for n, g in enumerate(groupes):
        suite = groupes[n + 1][0][0] if n + 1 < len(groupes) else g[-1][1] + 0.3
        for k, (a, b, _) in enumerate(g):
            fin = g[k + 1][0] if k + 1 < len(g) else suite
            txt = " ".join((f"{{\\c{couleur}}}{C.ass_echap(m)}{{\\c&HFFFFFF&}}" if j == k else C.ass_echap(m)) for j, (_, _, m) in enumerate(g))
            out.append(f"Dialogue: 0,{t(a)},{t(max(fin, a + 0.05))},Mot,,0,0,0,,{{\\pos(540,{y})}}{txt}")
    open(f, "w", encoding="utf-8").write("\n".join(out) + "\n")


def plan_video(src, genre, images, W, H, N, sortie, p, sens=0, ass=None, avance=None, anime=True):
    """Un plan : fond + habillage, encodé une seule fois, au nombre d'images exact."""
    ent, dd = [], N / FPS
    if genre == "video":
        ent += ["-stream_loop", "-1", "-i", src]
        f = f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,setpts=PTS-STARTPTS"
    elif genre == "image":
        ent += ["-loop", "1", "-framerate", str(FPS), "-i", src]
        L, K = int(W * 1.12) // 2 * 2, int(H * 1.12) // 2 * 2
        x = f"(iw-ow)*t/{dd:.3f}" if sens % 2 == 0 else f"(iw-ow)*(1-t/{dd:.3f})"
        f = f"[0:v]scale={L}:{K}:force_original_aspect_ratio=increase,crop={L}:{K},crop={W}:{H}:x='{x}':y=(ih-oh)/2,setsar=1"
    else:
        c = "0x%02x%02x%02x" % p["fond"]
        ent += ["-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0={c}:c1=0x0b0e1a:x0=0:y0=0:x1={W}:y1={H}:speed=0.01:r={FPS}"]
        f = "[0:v]setsar=1"
    f += "[b0]"
    for i, im in enumerate(images):
        ent += ["-i", im]
        x = "0"
        if anime and i == len(images) - 1:  # seule la carte du sujet glisse, une fois, à son arrivée
            x = f"'if(lt(t,0.45),-{W}*pow(1-t/0.45,3),0)'"
        f += f";[b{i}][{i + 1}:v]overlay=x={x}:y=0[b{i + 1}]"
    n = len(images)
    if avance:  # trait d'avancement du journal, en bas de l'écran
        c = "0x%02x%02x%02x" % p["accent"]
        ent += ["-f", "lavfi", "-i", f"color=c={c}:s={W}x8:r={FPS}"]
        f += f";[b{n}][{n + 1}:v]overlay=x='-{W}+{W}*({avance[0]:.3f}+t)/{avance[1]:.3f}':y={H - 8}[b{n + 1}]"
        n += 1
    if ass:
        f += f";[b{n}]ass={ass}:fontsdir={POLICES}[b{n + 1}]"
        n += 1
    tmp = sortie.replace(".mp4", ".tmp.mp4")
    C.ffmpeg("-threads", "2", *ent, "-filter_complex", f + f";[b{n}]format=yuv420p[v]", "-map", "[v]", "-an", "-frames:v", str(N), "-r", str(FPS),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-maxrate", "7M", "-bufsize", "14M", "-g", "60", tmp)
    os.replace(tmp, sortie)


def assembler(plans, d, vid, W, H, p):
    """plans = liste de {texte, voix, vitesse, pause, fond, images, ...} -> vidéo finale + instants de départ."""
    for k, x in enumerate(plans):
        x["mp3"] = f"{d}/v{k}.mp3"
    voix = list(dict.fromkeys([plans[0]["voix"]] + SECOURS_VOIX[p["langue"]]))
    for i, vx in enumerate(voix):  # une seule voix par vidéo : si elle tombe en panne, on relit tout avec la suivante
        try:
            with cf.ThreadPoolExecutor(2) as ex:
                lus = list(ex.map(lambda x: dire(x["texte"], vx, x["vitesse"], x["mp3"]), plans))
            break
        except Exception as e:
            C.log(f"  voix {vx} en panne : {str(e)[:60]}")
            if i == len(voix) - 1:
                raise
    for x, (dd, mots) in zip(plans, lus):
        x["mots"], x["N"] = mots, max(12, round((dd + x["pause"]) * FPS + 0.499))
    total = sum(x["N"] for x in plans) / FPS
    t = 0.0
    for x in plans:
        x["t"] = t
        t += x["N"] / FPS
    graine, deja = random.randint(1, 10 ** 6), set()

    def chercher(k):
        x = plans[k]
        time.sleep((k % 4) * 0.4)
        return visuel(x.get("fond"), d, k, graine + 7 * k, x["N"] / FPS, deja, p["decor"], x.get("rubrique", ""), p["lieux"])
    with cf.ThreadPoolExecutor(4) as ex:
        fonds = list(ex.map(chercher, range(len(plans))))
    for x, (src, _) in zip(plans, fonds):
        x["src"] = src
    C.log(f"  visuels : {sum(1 for a, _ in fonds if a)}/{len(plans)} pour {total:.0f} s")

    def monter(k):
        x, (src, genre) = plans[k], fonds[k]
        ass = None
        if x.get("st"):
            ass = f"{d}/a{k}.ass"
            sous_titres(x["mots"], ass, p)
        out = f"{d}/s{k:03d}.mp4"
        args = dict(sens=k, ass=ass, avance=(x["t"], total) if W > H else None, anime=x.get("anime", False))
        try:
            plan_video(src, genre, x["images"], W, H, x["N"], out, p, **args)
        except Exception as e:
            C.log("  plan", k, str(e)[:160])
            plan_video(None, None, x["images"], W, H, x["N"], out, p, **args)
        # la voix de ce plan, à la durée exacte de l'image : jamais de décalage, même sur 6 minutes
        dd = x["N"] / FPS
        C.ffmpeg("-i", x["mp3"], "-af", f"aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={dd:.5f},atrim=0:{dd:.5f}", "-c:a", "pcm_s16le", f"{d}/s{k:03d}.wav")
        return out
    with cf.ThreadPoolExecutor(2) as ex:
        segs = list(ex.map(monter, range(len(plans))))
    open(f"{d}/v.txt", "w").write("".join(f"file '{s}'\n" for s in segs))
    open(f"{d}/a.txt", "w").write("".join(f"file '{s[:-4]}.wav'\n" for s in segs))
    sortie = f"{d}/{vid}.mp4"
    C.ffmpeg("-f", "concat", "-safe", "0", "-i", f"{d}/v.txt", "-f", "concat", "-safe", "0", "-i", f"{d}/a.txt", "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", sortie)
    return sortie, total


# ---------------------------------------------------------------- fabrication
def preparer_texte(niche, deja, jour):
    p, journal = pays_de(niche["style"]), est_journal(niche["style"])

    def partie(genre, deps, combien, mini):
        """Rédige, contrôle, et recommence une fois si trop de sujets sont tombés."""
        meilleur = ({}, [])
        for essai in range(3):
            if essai and C.temps_restant() < 900:
                break
            s = rediger(p, genre, deps, deja, jour, combien)
            surs = controler(p, s["sujets"], jour)
            C.log(f"  {genre} : {len(s['sujets'])} sujets écrits, {len(surs)} vérifiés")
            if len(surs) > len(meilleur[1]):
                meilleur = (s, surs)
            if len(surs) >= mini:
                break
        return meilleur

    if journal:
        nat = depeches(p["national"], 26, 90)
        monde = depeches(MONDE[p["langue"]], 26, 60)
        C.log(f"  dépêches : {len(nat)} nationales, {len(monde)} monde")
        s, a = partie("national", nat, "9 à 11", 6)
        try:
            _, b = partie("monde", monde, "6 à 7", 4)
        except Exception as e:
            C.log("  monde", str(e)[:100])
            b = []
        vus = {i for x in a for i in (d["lien"] for d in x["deps"])}
        b = [x for x in b if not vus & {d["lien"] for d in x["deps"]}]
        if len(a) < 4 or len(b) < 2 or len(a) + len(b) < 7:
            raise RuntimeError("Pas assez de sujets vérifiés : édition annulée")
        return p, dict(s, sujets=a + b)
    nat = depeches(p["national"], 14, 50)
    if len(nat) < 12:
        nat = depeches(p["national"], 36, 50)
    C.log(f"  dépêches : {len(nat)}")
    if len(nat) < 3:
        raise RuntimeError("Pas assez de dépêches récentes")
    s, a = partie("flash", nat, "5", 3)
    if len(a) < 2:
        raise RuntimeError("Pas assez de sujets vérifiés : édition annulée")
    return p, dict(s, sujets=a[:3])


<<<<<<< HEAD
=======
def voix_de(niche, p, cle):
    """La voix choisie dans le tableau de bord, sauf si elle parle une autre langue (ou si c'est la voix mise par défaut)."""
    v = niche.get("voix") or ""
    return v if v.startswith(p["langue"] + "-") and v != "fr-FR-HenriNeural" else p[cle]


>>>>>>> main
def fabriquer(niche, compte, vid, deja, edition, jour, dossier=None):
    """Fabrique l'édition et renvoie (fiche pour c_videos, fichiers, titres traités)."""
    C.ENFANT = False
    journal = est_journal(niche["style"])
    d = dossier or f"/tmp/{vid}"
    os.makedirs(d, exist_ok=True)
    p, s = preparer_texte(niche, deja, jour)
    t, sujets, lg = T[p["langue"]], s["sujets"], p["langue"]
    plans = []
    W, H = (1920, 1080) if journal else (1080, 1920)
    voile(W, H, f"{d}/voile.png", (260, 190) if journal else (900, 215), (520, 170) if journal else (900, 150))
    if journal:
<<<<<<< HEAD
        base = dict(voix=niche.get("voix") or p["voix_journal"], vitesse="+4%")
=======
        base = dict(voix=voix_de(niche, p, "voix_journal"), vitesse="+4%")
>>>>>>> main
        tetes = [x["bandeau"] for x in ([x for x in sujets if x["zone"] == "national"][:3] + [x for x in sujets if x["zone"] == "monde"][:1])]
        carte_titres(p, jour, tetes, None, f"{d}/t.png")
        bonsoir = (f"Bonsoir, nous sommes le {date_longue(jour, 'fr')}. Voici les titres de votre journal." if lg == "fr"
                   else f"Good evening. It's {date_longue(jour, 'en')}. Here are tonight's headlines.")
        plans.append(dict(base, texte=bonsoir, pause=0.35, fond=p["decor"][0], images=[f"{d}/t.png"]))
        for i, x in enumerate(tetes):
            carte_titres(p, jour, tetes, i, f"{d}/t{i}.png")
            plans.append(dict(base, texte=x.rstrip(".") + ".", pause=0.3, fond=p["decor"][(i + 1) % len(p["decor"])], images=[f"{d}/t{i}.png"]))
        zone = "national"
        for k, x in enumerate(sujets):
            if x["zone"] == "monde" and zone != "monde":
                zone = "monde"
                carte_pleine(p, "Dans le monde" if lg == "fr" else "Around the world", date_longue(jour, lg), f"{d}/monde.png")
                plans.append(dict(base, texte=t["vers_monde"], pause=0.4, fond="earth space night", images=[f"{d}/monde.png"]))
            carte_journal(p, x, jour, f"{d}/f{k}.png", f"{d}/c{k}.png")
            for i, q in enumerate(x["phrases"]):
                der = i == len(x["phrases"]) - 1
                plans.append(dict(base, texte=q, pause=0.7 if der else 0.22, fond=x["recherches"][i], rubrique=x.get("rubrique", ""), anime=i == 0, sujet=k if i == 0 else None,
                                  images=[f"{d}/voile.png", f"{d}/f{k}.png", f"{d}/c{k}.png"]))
        carte_pleine(p, "À demain soir" if lg == "fr" else "See you tomorrow", f"{p['nom']}  |  {t['journal'].capitalize()}", f"{d}/fin.png")
        adieu = ("C'était votre journal du soir. Abonnez-vous pour le retrouver chaque soir. Bonne soirée." if lg == "fr"
                 else "That's the news tonight. Subscribe to get it every evening. Good night.")
        plans.append(dict(base, texte=adieu, pause=0.9, fond=p["decor"][0], images=[f"{d}/fin.png"]))
    else:
<<<<<<< HEAD
        base = dict(voix=niche.get("voix") or p["voix_flash"], vitesse="+8%", st=True)
=======
        base = dict(voix=voix_de(niche, p, "voix_flash"), vitesse="+8%", st=True)
>>>>>>> main
        for k, x in enumerate(sujets):
            carte_flash(p, x, k, len(sujets), edition, jour, f"{d}/f{k}.png", f"{d}/c{k}.png")
            for i, q in enumerate(x["phrases"]):
                plans.append(dict(base, texte=q, pause=0.4 if i == len(x["phrases"]) - 1 else 0.15, fond=x["recherches"][i], rubrique=x.get("rubrique", ""), anime=i == 0 and k > 0,
                                  sujet=k if i == 0 else None, images=[f"{d}/voile.png", f"{d}/f{k}.png", f"{d}/c{k}.png"]))
        plans.append(dict(base, texte=t["fin_flash"], pause=0.3, fond=p["decor"][0], images=[f"{d}/voile.png", f"{d}/f{len(sujets) - 1}.png"]))
    C.log(f"  texte : {len(sujets)} sujets, {sum(len(x['texte'].split()) for x in plans)} mots")
    sortie, total = assembler(plans, d, vid, W, H, p)
    mini = f"{d}/{vid}.jpg"
    if journal:
        prem = next((x["src"] for x in plans if x.get("sujet") == 0), None) or plans[0]["src"]
        try:
            C.ffmpeg("-ss", "1", "-i", prem, "-frames:v", "1", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720", f"{d}/fond.jpg")
        except Exception:
            pass
        miniature(p, jour, sujets, f"{d}/fond.jpg", mini)
    else:
        C.ffmpeg("-ss", "1.2", "-i", sortie, "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", mini)
    # fiche : titre, chapitres, sources
    court = f"{jour:%d/%m/%Y}" if lg == "fr" else f"{jour:%b} {jour.day}, {jour.year}"
    tete = re.sub(r"\s+", " ", str(s.get("titre") or sujets[0]["bandeau"])).strip().rstrip(".")
    if journal:
        titre = f"{tete} | {'Journal du' if lg == 'fr' else 'Evening News'} {court}"
    else:
        titre = f"{sujets[0]['bandeau']} | {'Flash info ' + p['nom'] if lg == 'fr' else 'US News Flash'}"
    lignes = [str(s.get("resume") or "").strip(), ""]
    if journal:
        lignes.append("00:00 " + t["titres"])
        for x in plans:
            if x.get("sujet") is not None:
                lignes.append(f"{int(x['t'] // 60):02d}:{int(x['t'] % 60):02d} {sujets[x['sujet']]['bandeau']}")
        lignes.append("")
    lignes.append(t["sources"] + t["dp"])
    vus = set()
    for x in sujets:
        for q in x["deps"][:2 if journal else 3]:
            if q["lien"] and q["lien"] not in vus:
                vus.add(q["lien"])
                lignes.append(f"• {q['source']} : {q['lien'].split('?')[0].split('#')[0]}")
    lignes += ["", t["note"]]
    tags = {"fr": ["#actualité", "#info", "#journal" if journal else "#flashinfo", "#" + p["nom"].lower().replace("é", "e")],
            "en": ["#news", "#usnews", "#eveningnews" if journal else "#breakingnews", "#usa"]}[lg]
    fiche = {"type": "ia", "niche": niche["id"], "titre": titre[:100], "description": "\n".join(lignes).strip()[:4500],
             "hashtags": " ".join(tags if journal else ["#shorts"] + tags), "compte": compte, "plateforme": "youtube", "duree": round(C.duree(sortie), 1),
             "script": json.dumps({"titre": titre, "phrases": [x["texte"] for x in plans], "edition": edition}, ensure_ascii=False)}
    return fiche, [sortie, mini], [x["bandeau"] for x in sujets]


# ---------------------------------------------------------------- éditions à faire
def edition_due(style, maint=None):
    """(clé d'édition, date du journal) à fabriquer maintenant, ou None. Heure locale du pays."""
    loc = (maint or dt.datetime.now(dt.timezone.utc)).astimezone(ZoneInfo(pays_de(style)["fuseau"]))
    h = loc.hour + loc.minute / 60
    if est_journal(style):
        if h >= JOURNAL_DEBUT:
            return "journal", loc.date()
        if h < JOURNAL_FIN:  # tour en retard : le journal de la veille part quand même
            return "journal", loc.date() - dt.timedelta(days=1)
        return None
    for nom, a, b in EDITIONS:
        if a <= h < b:
            return nom, loc.date()
    return None


def heure_publication(style, maint=None):
    """Le journal prêt en avance est programmé sur YouTube pour 20 h (heure du pays). None = tout de suite."""
    if not est_journal(style):
        return None
    maint = maint or dt.datetime.now(dt.timezone.utc)
    loc = maint.astimezone(ZoneInfo(pays_de(style)["fuseau"]))
    cible = loc.replace(hour=JOURNAL_HEURE, minute=0, second=0, microsecond=0)
    if loc.hour + loc.minute / 60 >= JOURNAL_DEBUT and cible - loc > dt.timedelta(minutes=15):
        return cible.astimezone(dt.timezone.utc)
    return None


def tour(module, plan, planning, cible=None):
    """Fabrique les éditions de presse dues. Appelé avant les autres vidéos : l'info n'attend pas."""
    global C
    C = module
    niches = [n for n in plan["niches"] if est_presse(n.get("style"))]
    if not niches:
        return
    try:
        etat = json.loads(plan["reglages"].get("presse_etat") or "{}")
    except Exception:
        etat = {}
    faits, vus = etat.setdefault("faits", {}), etat.setdefault("vus", {})
    niches.sort(key=lambda n: not est_journal(n["style"]))
    for n in niches:
        if cible and n["id"] != cible:
            continue
        due = edition_due(n["style"])
        if cible and not due:
            due = ("soir", dt.datetime.now(ZoneInfo(pays_de(n["style"])["fuseau"])).date())
        if not due or (not cible and int(n.get("par_jour") or 0) <= 0):
            continue
        ed, jour = due
        cle = f"{n['id']}|{jour.isoformat()}"
        hier = faits.setdefault(cle, {})
        nb_ok = sum(1 for v in hier.values() if v == "ok")
        if not cible and (hier.get(ed) == "ok" or nb_ok >= int(n.get("par_jour") or 0) or int(hier.get(ed) or 0) >= 3):
            continue
        if C.temps_restant() < 480:
            C.log("  plus le temps pour", n["nom"])
            break
        compte = next((c for c in json.loads(n.get("comptes") or "[]") if c in planning.comptes), None)
        if not compte:
            C.log(f"Presse {n['nom']} : aucun compte associé")
            continue
        vid = f"pr{random.randint(10 ** 7, 10 ** 8 - 1)}"
        C.log(f"Presse « {n['nom']} » ({ed} du {jour}) pour {compte}")
        C.etape("fabrication", f"{n['nom']} → {compte}")
        pays = n["style"].split("_", 1)[1]
        maint = dt.datetime.now(dt.timezone.utc)
        try:
            # le journal récapitule la journée : il ne s'interdit que les sujets des journaux précédents
            memoire = "journal_" + pays if est_journal(n["style"]) else pays
            fiche, fichiers, titres = fabriquer(n, compte, vid, vus.get(memoire, []), ed, jour)
            base = C.envoyer(fichiers)
            connecte = bool((planning.comptes.get(compte) or {}).get("token"))
            C.maj("c_videos", vid, **fiche, video_url=base + f"{vid}.mp4", mini_url=base + f"{vid}.jpg", statut="pret" if connecte else "manuel",
                  prevu=maint.strftime("%Y-%m-%dT%H:%M:00.000Z") if connecte else None, erreur=None, cree=maint.isoformat())
            hier[ed] = "ok"
            vus[memoire] = (vus.get(memoire, []) + titres)[-40:]
            C.log(f"  prêt : {fiche['titre']} ({fiche['duree']:.0f} s)")
        except Exception as e:
            C.log("  échec :", str(e)[:300])
            hier[ed] = int(hier.get(ed) or 0) + 1 if hier.get(ed) != "ok" else "ok"
            C.maj("c_videos", vid, type="ia", niche=n["id"], compte=compte, statut="erreur", erreur=str(e)[:300], titre=f"Échec {n['nom']}", cree=maint.isoformat())
        finally:
            subprocess.run(["rm", "-rf", f"/tmp/{vid}"])
            limite = (dt.date.today() - dt.timedelta(days=4)).isoformat()
            etat["faits"] = faits = {k: v for k, v in faits.items() if k.split("|")[1] >= limite}
            C.maj("c_reglages", "presse_etat", valeur=json.dumps(etat, ensure_ascii=False))
