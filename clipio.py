"""Clipio 3 — moteur cloud (GitHub Actions).

Chaque tour : 1) fabrique les vidéos IA du jour  2) découpe les sources des campagnes
3) publie sur YouTube ce qui est prévu  4) met à jour les vues.
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import unicodedata
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import presse

W = os.environ["WORKER_URL"].rstrip("/")
TOK = os.environ["SYNC_TOKEN"]
GEM = os.environ.get("GEMINI_KEY", "")
REPO = os.environ["GH_REPO"]
EVENT = os.environ.get("EVENT", "")
try:
    PAYLOAD = json.loads(os.environ.get("PAYLOAD") or "{}") or {}
except Exception:
    PAYLOAD = {}
PARIS = ZoneInfo("Europe/Paris")
DEBUT = time.time()
BUDGET = 60 * 60          # au-delà, on ne lance plus de nouvelle fabrication (le tour GitHub s'arrête à 80 min)
FONT = "DejaVu Sans"
UA = {"User-Agent": "Mozilla/5.0 Clipio"}


def log(*a):
    print(*a, flush=True)


ENFANT = False  # vrai pendant la fabrication d'une vidéo de la niche « dessins animés enfants »


def etape(nom, detail=""):
    """Étape en cours, affichée en direct dans l'onglet Workflow."""
    try:
        maj("c_reglages", "etape", valeur=json.dumps({"etape": nom, "detail": str(detail)[:160],
                                                      "heure": dt.datetime.now(dt.timezone.utc).isoformat(), "run": os.environ.get("GITHUB_RUN_ID", "")}))
    except Exception:
        pass


def temps_restant():
    return BUDGET - (time.time() - DEBUT)


# ---------------------------------------------------------------- réseau
def http(url, data=None, headers=None, timeout=60, brut=False):
    h = dict(UA)
    h.update(headers or {})
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode()
        h.setdefault("content-type", "application/json")
    r = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(r, timeout=timeout) as rep:
        b = rep.read()
    return b if brut else json.loads(b or b"{}")


def api(chemin, data=None):
    return http(W + chemin, data, {"Authorization": f"Bearer {TOK}"}, timeout=60)


def lire_plan():
    plan = api("/api/r/plan")
    for n in plan["niches"]:  # le tableau de bord ne connaît pas les formats presse : on les déduit du nom, même après une modification
        if re.fullmatch(r"(presse|journal)-(fr|dz|us)", n["id"]):
            n["style"] = n["id"].replace("-", "_")
    return plan


def maj(table, id_, **champs):
    try:
        api("/api/r/maj", {"lignes": [{"table": table, "id": id_, "champs": champs}]})
    except Exception as e:
        log("maj", table, id_, e)


def run(*args, **kw):
    r = subprocess.run(list(args), capture_output=True, text=True, **kw)
    if r.returncode:
        raise RuntimeError(f"{args[0]} : {r.stderr[-600:]}")
    return r.stdout


def ffmpeg(*a):
    run("ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *a)


def duree(f):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- Gemini
_MODELES = []


def modeles():
    if _MODELES:
        return _MODELES
    _MODELES.extend(["gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-3.1-flash-lite", "gemini-flash-latest"])  # les meilleurs sont réservés à la presse
    try:
        d = http("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers={"x-goog-api-key": GEM})
        for m in d.get("models", []):
            n = m["name"].split("/")[-1]
            if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n \
                    and not re.search(r"image|tts|audio|live|thinking|2\.5|omni", n) and n not in _MODELES:
                _MODELES.append(n)
    except Exception as e:
        log("Liste des modèles :", e)
    return _MODELES


def gemini(consigne, temperature=0.9):
    if not GEM:
        raise RuntimeError("Clé Gemini manquante (secret GEMINI_KEY)")
    corps = {"contents": [{"parts": [{"text": consigne}]}],
             "generationConfig": {"responseMimeType": "application/json", "temperature": temperature}}
    for essai in range(4):
        for m in modeles()[:5]:
            try:
                d = http(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", corps,
                         {"x-goog-api-key": GEM}, timeout=120)
                txt = d["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(re.sub(r"^```(json)?|```$", "", txt.strip()))
            except Exception as e:
                log("Gemini", m, str(e)[:160])
        time.sleep(8 * (essai + 1))
    raise RuntimeError("Gemini indisponible")


# ---------------------------------------------------------------- planning
class Planning:
    """Répartit les publications sur les créneaux de chaque compte (heure de Paris)."""

    def __init__(self, plan):
        self.heures = json.loads(plan["reglages"].get("heures") or '["08:30","12:15","17:45","19:30","21:15"]')
        self.comptes = {c["id"]: c for c in plan["comptes"]}
        self.pris = {}
        for p in plan.get("prevus", []):
            if p.get("prevu"):
                self.pris.setdefault(p["compte"], set()).add(p["prevu"][:16])

    def creneau(self, compte):
        c = self.comptes.get(compte) or {}
        quota = int(c.get("quota") or 6)
        maint = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)
        pris = self.pris.setdefault(compte, set())
        alea = random.Random(compte).randint(-12, 12)  # chaque chaîne publie à des minutes différentes
        for j in range(0, 21):
            jour = (dt.datetime.now(PARIS) + dt.timedelta(days=j)).date()
            deja = sum(1 for x in pris if self._jour(x) == jour)
            if deja >= min(quota, len(self.heures)):
                continue
            for h in self.heures:
                hh, mm = map(int, h.split(":"))
                loc = dt.datetime(jour.year, jour.month, jour.day, hh, mm, tzinfo=PARIS) + dt.timedelta(minutes=alea)
                utc = loc.astimezone(dt.timezone.utc)
                cle = utc.strftime("%Y-%m-%dT%H:%M")
                if utc < maint or cle in pris:
                    continue
                pris.add(cle)
                return utc.strftime("%Y-%m-%dT%H:%M:00.000Z")
        return None

    @staticmethod
    def _jour(cle):
        try:
            return dt.datetime.strptime(cle, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc).astimezone(PARIS).date()
        except Exception:
            return None

    def choisir(self, comptes):
        """Le compte de la liste qui a le moins de vidéos prévues."""
        ok = [c for c in comptes if c in self.comptes]
        if not ok:
            return None
        return min(ok, key=lambda c: (len(self.pris.get(c, ())), random.random()))


# ---------------------------------------------------------------- publication (release GitHub)
def release_jour():
    tag = "jour-" + dt.date.today().strftime("%Y%m%d")
    if subprocess.run(["gh", "release", "view", tag], capture_output=True).returncode:
        subprocess.run(["gh", "release", "create", tag, "--title", f"Vidéos du {dt.date.today():%d/%m/%Y}",
                        "--notes", "Clipio", "--prerelease"], capture_output=True)
    return tag


def envoyer(fichiers):
    tag = release_jour()
    run("gh", "release", "upload", tag, *fichiers, "--clobber")
    return f"https://github.com/{REPO}/releases/download/{tag}/"


# ---------------------------------------------------------------- sous-titres dynamiques (ASS)
def ass_temps(s):
    s = max(0, s)
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


def ass_echap(t):
    return t.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def sous_titres(mots, chemin, accroche="", couleur="&H0000E5FF&", par=3, bas=False):
    """mots = [(debut, fin, mot)] -> fichier .ass : 3 mots à la fois, le mot prononcé en couleur et grossi."""
    y = 1500 if bas else 1180
    lignes = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Mot,{FONT},86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1",
        f"Style: Accroche,{FONT},64,&H00000000,&H00000000,&H0000E5FF,&H0000E5FF,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,190,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if accroche:
        acc = ass_echap(accroche.upper())
        if len(acc) > 22:  # coupe en deux lignes équilibrées
            ws = acc.split()
            best = min(range(1, len(ws)), key=lambda k: abs(len(" ".join(ws[:k])) - len(" ".join(ws[k:])))) if len(ws) > 1 else 1
            acc = " ".join(ws[:best]) + "\\N" + " ".join(ws[best:])
        lignes.append(f"Dialogue: 1,{ass_temps(0)},{ass_temps(2.8)},Accroche,,0,0,0,,{{\\fad(120,200)}}{acc}")
    groupes, g = [], []
    for w in mots:  # 3 mots max et ~16 caractères par ligne pour ne jamais déborder
        if g and (len(g) >= par or sum(len(x[2]) + 1 for x in g) + len(w[2]) > 16 or w[0] - g[-1][1] > 0.2):  # une pause = nouvelle phrase
            groupes.append(g)
            g = []
        g.append(w)
    if g:
        groupes.append(g)
    for n, g in enumerate(groupes):
        suite = groupes[n + 1][0][0] if n + 1 < len(groupes) else 10 ** 6  # jamais deux lignes affichées ensemble
        for k, (d, f, _) in enumerate(g):
            fin = g[k + 1][0] if k + 1 < len(g) else min(max(f, d + 0.25), suite)
            txt = []
            for j, (_, _, m) in enumerate(g):
                m = ass_echap(m.upper())
                txt.append(f"{{\\c{couleur}\\fscx118\\fscy118}}{m}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}" if j == k else m)
            pop = "{\\t(0,90,\\fscx104\\fscy104)}" if k == 0 else ""
            lignes.append(f"Dialogue: 0,{ass_temps(d)},{ass_temps(fin)},Mot,,0,0,0,,{{\\pos(540,{y})}}{pop}{' '.join(txt)}")
    open(chemin, "w", encoding="utf-8").write("\n".join(lignes) + "\n")


# ---------------------------------------------------------------- vidéo IA
STYLES = {
    "faits": "un top de faits insolites et vérifiables, chaque phrase apporte une info surprenante",
    "histoire": "une mini-histoire vraie racontée comme un thriller, avec du suspense jusqu'à la chute",
    "rappel": "un rappel calme, inspirant et bienveillant qui touche le cœur",
    "explication": "une explication claire et neutre, comme un prof génial qui simplifie",
    "enfants": "une mini-histoire douce et joyeuse pour les tout-petits (2-6 ans) avec un petit animal mignon pour héros, des mots très simples et une petite leçon gentille (partager, dire merci, avoir du courage), sans peur ni violence",
    "actu_foot": "un tour rapide et rythmé des résultats d'une journée de championnat, score après score, avec les plus larges victoires",
}

LIGUES = {"4334": "Ligue 1", "4328": "Premier League", "4335": "Liga", "4332": "Serie A", "4331": "Bundesliga", "4480": "Ligue des champions"}


def resultats_foot():
    """Journées complètes récentes (TheSportsDB, gratuit). « eventspastleague » ne donne que le dernier match : il sert à trouver la journée."""
    out, limite = [], (dt.date.today() - dt.timedelta(days=6)).isoformat()

    def lire(chemin):
        for essai in range(3):
            time.sleep(2.2)  # la formule gratuite limite les rafales
            try:
                return http("https://www.thesportsdb.com/api/v1/json/123/" + chemin, timeout=30).get("events") or []
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    raise
                time.sleep(20)
        return []
    for lid, nom in LIGUES.items():
        try:
            der = lire(f"eventspastleague.php?id={lid}")
            if not der or (der[0].get("dateEvent") or "") < limite:
                continue
            e0 = der[0]
            evs = lire(f"eventsround.php?id={lid}&r={e0['intRound']}&s={e0['strSeason']}") or der
            for e in evs:
                if (e.get("dateEvent") or "") >= limite and e.get("intHomeScore") not in (None, "") and e.get("intAwayScore") not in (None, ""):
                    out.append({"ligue": nom, "journee": e.get("intRound"), "date": e["dateEvent"], "dom": e["strHomeTeam"], "ext": e["strAwayTeam"],
                                "bd": int(e["intHomeScore"]), "be": int(e["intAwayScore"]), "cle": f"{e['strHomeTeam']}|{e['strAwayTeam']}"})
        except Exception as ex:
            log("résultats", nom, str(ex)[:80])
    return out


def choisir_matchs(res, faits):
    """Jusqu'à 5 matchs jamais racontés, du même championnat si possible, les plus spectaculaires d'abord."""
    neufs = [m for m in res if m["cle"] not in faits]
    par = {}
    for m in neufs:
        par.setdefault(m["ligue"], []).append(m)
    lot = max(par.values(), key=len) if par else []
    if len(lot) < 3:
        lot = neufs
    if len(lot) < 3:
        raise PasDeNouveau("pas assez de nouveaux matchs")
    return sorted(lot, key=lambda m: (m["bd"] + m["be"] + 2 * abs(m["bd"] - m["be"]), m["date"]), reverse=True)[:5]


# ---------------------------------------------------------------- mémoire des sujets : jamais deux fois la même vidéo
class PasDeNouveau(Exception):
    pass


MEMOIRE = {"sujets": {}, "matchs": [], "pause": {}}
VIDES = set("""les des une aux par pour dans sur avec sans que qui est son ses leur plus tout tous comment pourquoi histoire incroyable incroyables secret secrets
insolite insolites fous folles faits trois cinq the and trading football foot boxe mma ufc jeu jeux video intelligence artificielle combat combattant record records""".split())


def mots_cles(t):
    t = unicodedata.normalize("NFD", str(t).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return {m for m in re.findall(r"[a-z0-9]+", t) if (len(m) > 2 or m.isdigit() or re.fullmatch("[ivx]+", m)) and m not in VIDES}


def deja_fait(cle, sujet, anciens):
    """Le nom central (marque, personne, jeu, notion) est déjà dans un ancien sujet, ou les deux sujets se ressemblent trop."""
    k, t = mots_cles(cle), mots_cles(sujet)
    for a in anciens:
        m = mots_cles(a)
        if (k and k <= m) or (t and m and len(t & m) / len(t | m) > 0.6):
            return a
    return None


ENF = """- Public : jeunes enfants. Phrases de 5 à 10 mots, voix de conteur tendre. Pas d'appel à s'abonner ni à commenter (interdit pour les vidéos enfants) : termine par une petite morale.
- Chaque mot-clé de recherche commence par « cute cartoon » (ex : cute cartoon bunny, cute cartoon forest, cute cartoon puppy).
"""


def script_ia(niche, deja):
    style, foot = niche.get("style"), niche.get("style") == "actu_foot"
    infos, matchs, lignes = "", [], ""
    anciens = MEMOIRE["sujets"].get(niche["id"]) or list(reversed(deja))
    if foot:
        matchs = choisir_matchs(resultats_foot(), set(MEMOIRE["matchs"]))
        lignes = "\n".join(f"- {m['ligue']}, journée {m['journee']}, {m['date']} : {m['dom']} {m['bd']} - {m['be']} {m['ext']} (à domicile : {m['dom']})" for m in matchs)
        infos = f"""
MATCHS RÉELS à raconter, tous, dans une seule vidéo « tour des résultats » :
{lignes}
Tu ne connais RIEN d'autre que ces scores. Interdit d'inventer ou de sous-entendre : buteur, minute, possession, occasions, domination, ambiance, blessure, entraîneur, classement, course au titre, série en cours.
Ce que tu peux dire : le score, qui recevait, qui s'est imposé ou a fait match nul, l'écart, le nombre total de buts, la plus large victoire de la liste, et une question au public.
"""
    fenetre = anciens[-20:] if style == "rappel" else [] if foot else anciens[-150:]
    refus = []
    for essai in range(4):
        consigne = f"""Tu écris des vidéos verticales courtes (YouTube Shorts / TikTok) en {('français' if niche.get('langue', 'fr') == 'fr' else niche['langue'])} qui font des millions de vues.
Thème de la chaîne : {niche['theme']}
Format : {STYLES.get(style, STYLES['faits'])}.
Sujets déjà traités, INTERDITS même sous un autre angle ou un autre titre : {'; '.join(reversed(fenetre)) or 'aucun'}.
{('Tu viens de proposer ces sujets, refusés car déjà faits : ' + '; '.join(refus) + '. Change complètement de personne, de marque, de jeu ou de notion.') if refus else ''}
{infos}
Règles :
- 1re phrase = accroche choc qui donne envie de rester (question, chiffre fou, promesse).
- {'7 à 9 phrases courtes, 90 à 120 mots' if foot else '8 à 10 phrases courtes, 110 à 140 mots'} au total, ton oral et vivant, tutoiement.
- Dernière phrase = appel à s'abonner ou à commenter, naturel.
- Aucune information inventée, aucune citation inventée, rien de choquant ni de trompeur.
{"" if foot or style in ("rappel", "enfants") else "- Une histoire vraie se raconte avec ses vrais noms (personne, marque, jeu, événement) et sa date. Interdit : « un combattant », « un homme », « une entreprise » sans nom. Si tu n'es pas sûr des noms et des faits, choisis une autre histoire que tu connais avec certitude. N'écris un chiffre précis (spectateurs, somme, poids, durée, nombre de coups, date) que si tu en es certain : sinon raconte sans le chiffre."}
- Pour chaque phrase, un prompt d'image en anglais très visuel (sujet, décor, lumière), sans texte dans l'image, sans personne célèbre réelle.
{ENF if style == "enfants" else ""}
Réponds uniquement en JSON :
{{"cle": "le nom précis au centre du sujet, 1 à 4 mots : la personne, la marque, le combat, le jeu ou la notion (ex : FedEx, Zelda Majora's Mask, biais d'ancrage)",
"sujet": "le sujet en une phrase courte, avec les noms propres", "titre": "titre YouTube accrocheur de 70 caractères max avec 1 emoji",
"accroche": "4 à 6 mots en haut de l'écran", "phrases": ["..."], "images": ["..."],
"recherches": ["pour chaque phrase, 1 à 3 mots-clés en anglais simples et concrets pour trouver une vidéo ou photo d'illustration (ex: octopus ocean, stadium crowd, money cash)"],
"description": "2 phrases engageantes pour la description", "hashtags": ["#shorts", "...5 à 8 hashtags"]}}"""
        s = gemini(consigne)
        if not s.get("phrases"):
            raise RuntimeError("Script vide")
        double = None if foot else deja_fait(s.get("cle", ""), s.get("sujet", ""), fenetre)
        if not double:
            break
        log(f"  sujet déjà fait, on en cherche un autre : {s.get('cle')} (voir « {double[:60]} »)")
        refus.append(f"{s.get('cle')} ({s.get('sujet')})")
    else:
        raise PasDeNouveau("4 propositions déjà faites")
    if foot:
        s = corriger_foot(s, lignes)
        s["matchs"] = [m["cle"] for m in matchs]
    s["images"] = (s.get("images") or [])[:len(s["phrases"])]
    while len(s["images"]) < len(s["phrases"]):
        s["images"].append(niche["theme"][:80])
    s["recherches"] = (s.get("recherches") or [])[:len(s["phrases"])]
    while len(s["recherches"]) < len(s["phrases"]):
        s["recherches"].append(" ".join(s["images"][len(s["recherches"])].split()[:3]))
    return s


def corriger_foot(s, lignes):
    """Relecture : chaque phrase doit se déduire des scores, rien de plus."""
    r = gemini(f"""Tu vérifies un texte sur des résultats de football. Les SEULS faits connus :
{lignes}

Texte : {json.dumps({k: s.get(k) for k in ("titre", "accroche", "phrases", "description")}, ensure_ascii=False)}

Réécris chaque phrase qui contient un score faux, une équipe inversée (domicile / extérieur, gagnant / perdant) ou quoi que ce soit qui ne se déduit pas de ces scores :
déroulé du match, possession, occasions, ambiance, buteur, minute, joueur, entraîneur, classement, titre, maintien, série, « habitude », « champion en titre ».
Garde le même nombre de phrases, le ton oral et le tutoiement. Les phrases déjà exactes restent telles quelles.
Réponds uniquement en JSON : {{"titre": "70 caractères max avec 1 emoji", "accroche": "4 à 6 mots", "phrases": ["..."], "description": "..."}}""", 0.1)
    if isinstance(r, dict) and len(r.get("phrases") or []) == len(s["phrases"]):
        s.update({k: r[k] for k in ("titre", "accroche", "phrases", "description") if r.get(k)})
    return s


async def _voix_phrase(texte, voix, fichier):
    import edge_tts
    try:
        com = edge_tts.Communicate(texte, voix, rate="+8%", boundary="WordBoundary")
    except TypeError:
        com = edge_tts.Communicate(texte, voix, rate="+8%")
    mots = []
    with open(fichier, "wb") as f:
        async for c in com.stream():
            if c["type"] == "audio":
                f.write(c["data"])
            elif c["type"] == "WordBoundary":
                mots.append((c["offset"] / 1e7, (c["offset"] + c["duration"]) / 1e7, c["text"]))
    return mots


def voix(phrases, voix_id, dossier):
    import asyncio
    morceaux, mots, t = [], [], 0.0
    for i, p in enumerate(phrases):
        f = f"{dossier}/v{i}.mp3"
        m = []
        for essai in range(3):
            try:
                m = asyncio.run(_voix_phrase(p, voix_id, f))
                break
            except Exception as e:
                log("voix", e)
                time.sleep(3)
        d = duree(f)
        if d <= 0:
            raise RuntimeError("Synthèse vocale impossible")
        if not m:  # pas de minutage : on répartit les mots sur la durée
            ws = p.split()
            m = [(k * d / len(ws), (k + 1) * d / len(ws), w) for k, w in enumerate(ws)]
        mots += [(a + t, b + t, w) for a, b, w in m]
        morceaux.append((f, d + 0.18))
        t += d + 0.18
    return morceaux, mots, t


_IMG_GEMINI = {"ok": True}


def image_gemini(prompt, f):
    """Image générée par Gemini (si la clé y a droit gratuitement)."""
    if not GEM or not _IMG_GEMINI["ok"]:
        return False
    import base64
    for m in ("gemini-2.5-flash-image",):
        try:
            d = http(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                     {"contents": [{"parts": [{"text": "Vertical 9:16 photo, no text: " + prompt}]}],
                      "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}, {"x-goog-api-key": GEM}, timeout=120)
            for part in d["candidates"][0]["content"]["parts"]:
                if "inlineData" in part or "inline_data" in part:
                    b = (part.get("inlineData") or part.get("inline_data"))["data"]
                    open(f, "wb").write(base64.b64decode(b))
                    return True
        except Exception as e:
            log("image Gemini", m, str(e)[:100])
    _IMG_GEMINI["ok"] = False   # pas de quota gratuit : on n'insiste pas
    return False


def image_commons(mots, f, graine):
    """Photo libre de droits sur Wikimedia Commons (gratuit, sans clé)."""
    q = urllib.parse.urlencode({"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                                "gsrsearch": f"{mots} filetype:bitmap -map -diagram -logo -flag -chart", "gsrlimit": 12,
                                "prop": "imageinfo", "iiprop": "url|size", "iiurlwidth": 1280})
    try:
        d = http("https://commons.wikimedia.org/w/api.php?" + q, headers={"User-Agent": "ClipioBot/1.0 (contact via github)"}, timeout=40)
        pages = [p for p in (d.get("query", {}).get("pages", {}) or {}).values() if p.get("imageinfo")]
        pages = [p for p in pages if p["imageinfo"][0].get("width", 0) >= 600]
        if not pages:
            return False
        random.Random(graine).shuffle(pages)
        for p in pages[:3]:
            url = p["imageinfo"][0].get("thumburl") or p["imageinfo"][0]["url"]
            b = b""
            for essai in range(3):
                try:
                    b = http(url, headers={"User-Agent": "ClipioBot/1.0 (https://github.com/sincenoww-wq/clipio-moteur)"}, timeout=60, brut=True)
                    break
                except Exception as e:
                    if "429" not in str(e):
                        raise
                    time.sleep(6 * (essai + 1))
            if len(b) > 15000:
                open(f, "wb").write(b)
                return True
    except Exception as e:
        log("image Commons", str(e)[:120])
    return False


def image_pexels(mots, f, graine):
    cle = os.environ.get("PEXELS_KEY")
    if not cle:
        return False
    try:
        d = http("https://api.pexels.com/v1/search?" + urllib.parse.urlencode({"query": mots, "orientation": "portrait", "per_page": 10}),
                 headers={"Authorization": cle}, timeout=40)
        ph = d.get("photos") or []
        if not ph:
            return False
        p = random.Random(graine).choice(ph)
        open(f, "wb").write(http(p["src"]["large2x"], timeout=60, brut=True))
        return True
    except Exception as e:
        log("image Pexels", str(e)[:120])
        return False


def video_pexels(mots, f, graine, dd, deja):
    cle = os.environ.get("PEXELS_KEY")
    if not cle:
        return False
    try:
        d = http("https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
            {"query": mots, "orientation": "portrait", "per_page": 15, "size": "medium"}), headers={"Authorization": cle}, timeout=40)
        vids = [v for v in d.get("videos") or [] if v["id"] not in deja and v.get("duration", 0) >= min(dd, 6)]
        if not vids:
            return False
        v = random.Random(graine).choice(vids[:8])
        fichiers = [x for x in v.get("video_files", []) if x.get("file_type") == "video/mp4" and (x.get("height") or 0) >= 1000]
        fichiers.sort(key=lambda x: x.get("height") or 9999)
        if not fichiers:
            return False
        open(f, "wb").write(http(fichiers[0]["link"], timeout=120, brut=True))
        deja.add(v["id"])
        return True
    except Exception as e:
        log("vidéo Pexels", str(e)[:120])
        return False


def image_openverse(mots, f, graine):
    """Photo sous licence libre (Openverse, sans clé)."""
    try:
        d = http("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
            {"q": mots, "page_size": 20, "license_type": "commercial", "mature": "false"}), timeout=40)
        res = [r for r in d.get("results") or [] if (r.get("width") or 0) >= 700]
        random.Random(graine).shuffle(res)
        for r in res[:4]:
            try:
                b = http(r["url"], timeout=40, brut=True)
                if len(b) > 20000 and (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n"):
                    open(f, "wb").write(b)
                    return True
            except Exception:
                continue
    except Exception as e:
        log("image Openverse", str(e)[:120])
    return False


def video_pixabay(mots, f, graine, dd, deja):
    cle = os.environ.get("PIXABAY_KEY")
    if not cle:
        return False
    try:
        d = http("https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
            {"key": cle, "q": mots[:90], "safesearch": "true", "per_page": 20}), timeout=40)
        hits = [h for h in d.get("hits") or [] if h["id"] not in deja and h.get("duration", 0) >= min(dd, 5)
                and not re.search(r"green ?screen|chroma|alpha|transparent|overlay" + ("" if ENFANT else "|animation|cartoon"), (h.get("tags") or "").lower())]
        if not hits:
            return False
        h = random.Random(graine).choice(hits[:10])
        v = h["videos"].get("medium") or h["videos"].get("large") or h["videos"].get("small")
        if not v or not v.get("url"):
            return False
        open(f, "wb").write(http(v["url"], timeout=120, brut=True))
        deja.add(h["id"])
        return True
    except Exception as e:
        log("vidéo Pixabay", str(e)[:120])
        return False


def image_pixabay(mots, f, graine):
    cle = os.environ.get("PIXABAY_KEY")
    if not cle:
        return False
    try:
        d = http("https://pixabay.com/api/?" + urllib.parse.urlencode(
            {"key": cle, "q": mots[:90], "image_type": "illustration" if ENFANT else "photo", "safesearch": "true", "per_page": 20}), timeout=40)
        hits = d.get("hits") or []
        if not hits:
            return False
        h = random.Random(graine).choice(hits[:10])
        open(f, "wb").write(http(h.get("largeImageURL") or h["webformatURL"], timeout=60, brut=True))
        return True
    except Exception as e:
        log("image Pixabay", str(e)[:120])
        return False


# plans de secours dans le thème de la chaîne, quand la banque n'a rien qui corresponde vraiment à la phrase
_FOOT = ["soccer stadium", "soccer goal", "soccer ball", "soccer field", "soccer match", "soccer player", "football stadium", "football field", "football goal",
         "soccer training", "football match", "soccer team", "football player"]
DECORS = {
    "resume-foot": _FOOT, "football": _FOOT,
    "ko": ["boxing ring", "boxing gloves", "boxing training", "boxer", "punching bag", "martial arts", "kickboxing", "boxing"],
    "trading": ["stock market", "trading chart", "bitcoin", "money cash", "euro money", "financial chart", "coins money", "dollar money", "laptop chart"],
    "business": ["office building", "money cash", "business district", "factory industry", "typing laptop", "city night", "skyscrapers city", "warehouse"],
    "gaming": ["video game", "gamer", "gaming keyboard", "game controller", "joystick", "gaming computer", "arcade game"],
    "ia": ["robot", "artificial intelligence", "data center", "computer code", "technology computer", "circuit board", "laptop typing"],
    "islam": ["mosque", "sunrise", "sunset sea", "mountains clouds", "candle light", "desert dunes", "forest light", "calm lake"],
}
_BANQUE = {}


def video_precise(q, f, graine, dd, deja, niche=""):
    """Pixabay, mais seulement les vidéos dont les mots-clés contiennent tous les mots cherchés (fini le paon pour « Fulham »)."""
    cle, foot = os.environ.get("PIXABAY_KEY"), niche in ("resume-foot", "football")
    utiles = [m.lower().rstrip("s") for m in re.findall(r"\w+", q) if len(m) > 2]
    if not cle or not utiles:
        return False
    try:
        if (q, niche) not in _BANQUE:
            hits = http("https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
                {"key": cle, "q": q[:90], "safesearch": "true", "per_page": 80}), timeout=40).get("hits") or []
            non = r"green ?screen|chroma|alpha|transparent|overlay" + ("" if ENFANT else "|animation|cartoon")
            if foot:  # le football américain n'est pas du foot
                non += r"|american football|\bnfl\b|helmet|quarterback|touchdown|rugby|baseball|cricket|basket|construct|barrier|fence|street|road|traffic|watching|televis|\btv\b|computer|laptop|monitor"
            if niche == "resume-foot":  # un maillot ou un drapeau d'un autre pays ferait croire à un autre match
                non += r"|\bflag|world ?cup|fifa|" + presse.AILLEURS.pattern
            _BANQUE[(q, niche)] = [h for h in hits if all(re.search(r"\b" + re.escape(m), (h.get("tags") or "").lower()) for m in utiles)
                                   and not re.search(non, (h.get("tags") or "").lower())]
        l = [h for h in _BANQUE[(q, niche)] if h["id"] not in deja and h.get("duration", 0) >= min(dd, 5)]
        if not l:
            return False
        h = random.Random(graine).choice(l[:10])
        v = h["videos"].get("medium") or h["videos"].get("large") or h["videos"].get("small") or {}
        if not v.get("url"):
            return False
        open(f, "wb").write(http(v["url"], timeout=120, brut=True))
        deja.add(h["id"])
        return True
    except Exception as e:
        log("vidéo Pixabay", str(e)[:120])
        return False


def media(prompt, mots, d, k, graine, dd, deja, niche=""):
    """Renvoie (chemin, 'video'|'image') ou (None, None) : la recherche exacte, puis le thème de la chaîne, puis ce qui s'en approche."""
    v = f"{d}/m{k}.mp4"
    decor = list(DECORS.get(niche, []))
    random.Random(graine).shuffle(decor)
    precis = [] if niche == "resume-foot" else [mots]  # résumé de foot : uniquement des images de foot
    for q in precis:
        if video_precise(q, v, graine, dd, deja, niche) or video_pexels(q, v, graine, dd, deja):
            return v, "video"
    for q in decor:
        if video_precise(q, v, graine, dd, deja, niche):
            return v, "video"
    if video_pixabay(mots, v, graine, dd, deja) or video_pexels(mots, v, graine, dd, deja):
        return v, "video"
    i = f"{d}/i{k}.jpg"
    if image_pixabay(mots, i, graine) or image_pexels(mots, i, graine) or image_openverse(mots, i, graine) or image_gemini(prompt, i):
        return i, "image"
    return None, None


PALETTES = [("0x0b1d3a", "0x6a1b9a"), ("0x081c15", "0x1b4332"), ("0x2b0b3f", "0xd6336c"), ("0x0d1b2a", "0x1b6ca8"),
            ("0x3a0ca3", "0x4361ee"), ("0x1a1a1a", "0xb5179e"), ("0x03071e", "0x9d0208"), ("0x10002b", "0x5a189a")]


def largeur_hauteur(f):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", f],
                         capture_output=True, text=True).stdout.strip().split(",")
    try:
        return int(out[0]) / int(out[1])
    except Exception:
        return 0.56


def fabriquer_ia(niche, compte, planning, deja, vid):
    global ENFANT
    ENFANT = niche.get("style") == "enfants"
    d = f"/tmp/{vid}"
    os.makedirs(d, exist_ok=True)
    s = script_ia(niche, deja)
    log(f"  script : {s.get('titre')}")
    morceaux, mots, total = voix(s["phrases"], niche.get("voix") or "fr-FR-HenriNeural", d)
    graine = random.randint(1, 10 ** 6)
    medias, deja_v = [], set()
    for k, pr in enumerate(s["images"]):  # une par une : les banques d'images limitent les rafales
        medias.append(media(pr, s["recherches"][k], d, k, graine + k * 7, morceaux[k][1], deja_v, niche["id"]))
        time.sleep(1)
    ok = [m[0] is not None for m in medias]
    log(f"  visuels : {sum(ok)}/{len(ok)} ({sum(1 for m in medias if m[1] == 'video')} vidéos)")
    segs = []
    for i, (fa, dd) in enumerate(morceaux):
        src, genre = medias[i]
        out = f"{d}/s{i}.mp4"
        sens = ["(iw-ow)*t/%f" % dd, "(iw-ow)*(1-t/%f)" % dd][i % 2]
        vy = ["(ih-oh)/2", "(ih-oh)*t/%f" % dd][(i // 2) % 2]
        try:
            if genre == "video":
                ffmpeg("-stream_loop", "-1", "-t", f"{dd:.3f}", "-i", src, "-an", "-vf",
                       "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,eq=saturation=1.1:contrast=1.05,fps=30,format=yuv420p",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", out)
            elif genre == "image" and largeur_hauteur(src) > 0.8:
                # photo horizontale : fond flou + photo entière qui glisse doucement
                ffmpeg("-loop", "1", "-t", f"{dd:.3f}", "-i", src, "-filter_complex",
                       "[0]split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:2,eq=brightness=-0.18[bg];"
                       f"[b]scale=1300:-2,crop=1080:ih:x='{sens}':y=0,eq=saturation=1.15:contrast=1.05[fg];"
                       "[bg][fg]overlay=0:(H-h)/2-140,fps=30,format=yuv420p",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", out)
            elif genre == "image":
                ffmpeg("-loop", "1", "-t", f"{dd:.3f}", "-i", src, "-vf",
                       f"scale=1240:2204:force_original_aspect_ratio=increase,crop=1240:2204,crop=1080:1920:x='{sens}':y='{vy}',"
                       "eq=saturation=1.15:contrast=1.05,fps=30,format=yuv420p",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", out)
            else:
                raise RuntimeError("pas de visuel")
        except Exception as e:
            if genre:
                log("  segment", i, str(e)[:120])
            c0, c1 = PALETTES[(hash(niche["id"]) + i) % len(PALETTES)]
            try:
                ffmpeg("-f", "lavfi", "-t", f"{dd:.3f}", "-i",
                       f"gradients=s=1080x1920:c0={c0}:c1={c1}:x0=0:y0=0:x1=1080:y1=1920:speed=0.012:r=30",
                       "-vf", "noise=alls=6:allf=t,vignette=PI/4,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", out)
            except Exception:
                ffmpeg("-f", "lavfi", "-t", f"{dd:.3f}", "-i", f"color=c={c0}:s=1080x1920:r=30", "-c:v", "libx264", "-preset", "veryfast", out)
        segs.append(out)
    open(f"{d}/l.txt", "w").write("".join(f"file '{x}'\n" for x in segs))
    # voix assemblée avec une petite pause entre les phrases
    ent = []
    for fa, dd in morceaux:
        ent += ["-i", fa]
    filtre = "".join(f"[{k}:a]apad=pad_dur=0.18[a{k}];" for k in range(len(morceaux))) + \
        "".join(f"[a{k}]" for k in range(len(morceaux))) + f"concat=n={len(morceaux)}:v=0:a=1,loudnorm=I=-14:TP=-1.5[a]"
    ffmpeg(*ent, "-filter_complex", filtre, "-map", "[a]", "-ar", "44100", f"{d}/voix.m4a")
    sous_titres(mots, f"{d}/st.ass", s.get("accroche", ""))
    sortie = f"{d}/{vid}.mp4"
    ffmpeg("-f", "concat", "-safe", "0", "-i", f"{d}/l.txt", "-i", f"{d}/voix.m4a",
           "-vf", f"ass={d}/st.ass:fontsdir=/usr/share/fonts", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", sortie)
    ffmpeg("-ss", "1.2", "-i", sortie, "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", f"{d}/{vid}.jpg")
    base = envoyer([sortie, f"{d}/{vid}.jpg"])
    tags = " ".join(h if h.startswith("#") else "#" + h for h in s.get("hashtags", []))
    desc = s.get("description", "")
    if niche.get("cta"):
        desc += "\n\n" + niche["cta"]
    if any(ok):
        desc += "\n\nVisuels : Pexels / Openverse (licences libres)."
    connecte = bool((planning.comptes.get(compte) or {}).get("token"))
    maj("c_videos", vid, type="ia", niche=niche["id"], titre=s.get("titre", s.get("sujet", ""))[:100],
        description=desc, hashtags=tags, script=json.dumps(s, ensure_ascii=False), compte=compte, plateforme="youtube",
        video_url=base + f"{vid}.mp4", mini_url=base + f"{vid}.jpg", duree=round(duree(sortie), 1),
        statut="pret" if connecte else "manuel", prevu=planning.creneau(compte) if connecte else None, erreur=None,
        cree=dt.datetime.now(dt.timezone.utc).isoformat())
    subprocess.run(["rm", "-rf", d])
    MEMOIRE["sujets"].setdefault(niche["id"], []).append(f"{s.get('cle', '')} : {s.get('sujet', '')}"[:160])
    MEMOIRE["sujets"][niche["id"]] = MEMOIRE["sujets"][niche["id"]][-200:]
    MEMOIRE["matchs"] = (MEMOIRE["matchs"] + s.get("matchs", []))[-300:]
    maj("c_reglages", "memoire", valeur=json.dumps(MEMOIRE, ensure_ascii=False))
    return s.get("titre")


# ---------------------------------------------------------------- radar des campagnes payées
CR = "https://contentrewards.com"


def comptes_pour(nom, cat, desc):
    t = f"{nom} {cat} {desc}".lower()
    regles = [(r"nba|basket", ["yt9"]), (r"ufc|mma|boxe|boxing|fight|combat|kick", ["yt10"]),
              (r"foot|soccer|ligue|premier league|match", ["yt4"]), (r"gaming|game|jeu|fortnite|minecraft|twitch|stream", ["yt8"]),
              (r"trading|crypto|forex|bourse|invest|prop firm|funded", ["yt6"]), (r"politi|news|actu|debate|débat", ["yt3"]),
              (r"\bai\b|\bia\b|tech|software|saas", ["yt2"]), (r"islam|muslim|quran|coran|imam|relig", ["yt1"]),
              (r"charit|ong|humanit|solidar|donat", ["yt7"])]
    for motif, c in regles:
        if re.search(motif, t):
            return c
    return ["yt5"]


def radar(plan):
    """Relève toutes les campagnes payées publiques, les note, active les meilleures, et branche leurs sources."""
    reg = plan["reglages"]
    maint = dt.datetime.now(dt.timezone.utc)
    derniere = reg.get("radar_maj") or ""
    force = bool(PAYLOAD.get("radar"))
    if not force and derniere and (maint - dt.datetime.fromisoformat(derniere)).total_seconds() < 5 * 3600:
        return
    statuts = {r["id"]: r["statut"] for r in plan.get("radar", [])}
    vus, curseur, lignes = [], None, []
    for page in range(10):
        q = {"collapseGroups": "true", "limit": 50, "view": "summary"}
        if curseur:
            q["cursor"] = curseur
        try:
            d = http(f"{CR}/api/campaign/campaigns/discover?" + urllib.parse.urlencode(q), timeout=40)
        except Exception as e:
            log("radar", str(e)[:150])
            break
        vus += d.get("data") or []
        curseur = (d.get("pagination") or {}).get("nextCursor")
        if not curseur:
            break
    log(f"Radar : {len(vus)} campagnes trouvées")
    cands = []
    for c in vus:
        if c.get("status") != "active" or c.get("private"):
            continue
        plats = c.get("platforms") or []
        pay = {p["platform"]: p for p in c.get("payouts") or []}
        cpm = ((pay.get("youtube") or {}).get("rateCents") or c.get("primaryPayoutCents") or 0) / 100
        budget = (c.get("budgetCents") or 0) / 100
        m = c.get("metrics") or {}
        restant = max(0.0, budget - (m.get("budgetSpentCents") or 0) / 100)
        crea = int(m.get("creatorCount") or 0)
        cat = ", ".join(x.get("name", "") for x in c.get("categories") or [])
        yt = "youtube" in plats
        score = round(cpm * min(restant, 8000) / 1000 * (1.0 if yt else 0.3) / (1 + crea / 80) * (0.5 if c.get("requiresApplication") else 1), 3)
        champs = {"nom": c.get("name", "")[:120], "marque": c.get("organizationName", ""), "cpm": cpm, "budget": budget,
                  "restant": round(restant, 2), "createurs": crea, "plateformes": ",".join(plats), "categorie": cat,
                  "description": (c.get("description") or "")[:1500], "candidature": 1 if c.get("requiresApplication") else 0,
                  "lancee": c.get("launchDate"), "score": score, "maj": maint.isoformat()}
        if c["id"] not in statuts:
            champs["statut"] = "nouveau"
        lignes.append({"table": "c_radar", "id": c["id"], "champs": champs})
        deja_branchee = any(x.get("cr_id") == c["id"] for x in plan["campagnes"])
        # jamais en automatique : jeux d'argent, contenu adulte, ou marque qui demande de cacher le partenariat
        douteux = re.search(r"gambl|casino|betting|pari|adult|onlyfans|dating", cat.lower()) or \
            re.search(r"no paid partnership|don.?t (disclose|label)|without (#ad|disclosure)|sans mention", (c.get("description") or "").lower())
        if yt and not deja_branchee and not douteux and statuts.get(c["id"], "nouveau") == "nouveau" and not c.get("requiresApplication") and restant > 300:
            cands.append((score, c, champs))
    for i in range(0, len(lignes), 60):
        try:
            api("/api/r/maj", {"lignes": lignes[i:i + 60]})
        except Exception as e:
            log("radar envoi", e)
    # activation automatique des meilleures campagnes qui visent un public francophone
    if reg.get("radar_auto", "1") == "1":
        actives = [x for x in plan["campagnes"] if x.get("cr_id") and x.get("actif")]
        place = int(reg.get("radar_max") or 6) - len(actives)
        for score, c, champs in sorted(cands, key=lambda x: -x[0]):
            if place <= 0:
                break
            try:
                det = http(f"{CR}/api/campaign/campaigns/{c['id']}", timeout=30).get("data") or {}
            except Exception:
                continue
            conf = det.get("configuration") or {}
            types = [t.get("id") for t in ((conf.get("content") or {}).get("contentTypes") or [])]
            if types and "clipping" not in types:
                continue  # UGC (filmer soi-même) : pas automatisable
            pays = ((conf.get("discover") or {}).get("heroCountries")) or []
            texte = (c.get("description") or "").lower()
            if "FR" not in pays and not re.search(r"fran[çc]ais|french|france|francophone", texte):
                continue
            cid = "cr-" + c["id"][:8]
            api("/api/r/maj", {"lignes": [
                {"table": "c_campagnes", "id": cid, "champs": {"nom": champs["nom"], "cpm": champs["cpm"], "lien": f"{CR}/c/campaigns/{c['id']}",
                 "cr_id": c["id"], "comptes": comptes_pour(champs["nom"], champs["categorie"], texte), "actif": 1,
                 "hashtags": "#shorts", "cree": maint.isoformat()}},
                {"table": "c_radar", "id": c["id"], "champs": {"statut": "actif"}}]})
            log(f"  campagne activée : {champs['nom']} ({champs['cpm']} $/1k)")
            place -= 1
    api("/api/r/maj", {"lignes": [{"table": "c_reglages", "id": "radar_maj", "champs": {"valeur": maint.isoformat()}}]})


def cr_id_de(c):
    """Identifiant Content Rewards d'une campagne : champ cr_id, sinon tiré de son lien."""
    if c.get("cr_id"):
        return c["cr_id"]
    m = re.search(r"/campaigns/([0-9a-f-]{36})", c.get("lien") or "")
    return m.group(1) if m else None


def fusion(existant, ajouts):
    """Ajoute à une liste de mots (#hashtags, @mentions) ceux qui manquent, sans doublon (casse ignorée)."""
    mots = (existant or "").split()
    vus = {m.lower() for m in mots}
    for a in ajouts:
        a = a.strip()
        if a and a.lower() not in vus:
            mots.append(a)
            vus.add(a.lower())
    return " ".join(mots)


def regles_officielles(c):
    """Hashtags et mentions exigés par la campagne, lus dans ses règles officielles Content Rewards."""
    cid = cr_id_de(c)
    if not cid:
        return None
    det = http(f"{CR}/api/campaign/campaigns/{cid}", timeout=30).get("data") or {}
    cap = (((det.get("configuration") or {}).get("rules") or {}).get("caption") or {})
    tags = ["#" + t.lstrip("#") for t in cap.get("hashtags") or [] if t.strip("# ")]
    ments = ["@" + t.lstrip("@") for t in cap.get("mentions") or [] if t.strip("@ ")]
    return {"hashtags": fusion(c.get("hashtags") or "#shorts", tags), "mentions": fusion(c.get("mentions"), ments)}


def preparer_campagnes(plan):
    """Pour chaque campagne branchée : règles (mentions, hashtags) lues par l'IA, puis nouvelles vidéos sources."""
    for c in plan["campagnes"]:
        if not c.get("actif"):
            continue
        # règles officielles (hashtags / mentions obligatoires) : sinon le clip est rejeté à la soumission
        try:
            r = regles_officielles(c)
            if r and (r["hashtags"] != (c.get("hashtags") or "") or r["mentions"] != (c.get("mentions") or "")):
                maj("c_campagnes", c["id"], **r)
                c.update(r)
                log(f"  règles de {c['nom']} : {r['hashtags']} {r['mentions']}")
        except Exception as e:
            log("règles officielles", c.get("nom"), str(e)[:150])
        champs = {}
        if c.get("cr_id") and not c.get("consigne") and GEM:
            try:
                det = http(f"{CR}/api/campaign/campaigns/{c['cr_id']}", timeout=30).get("data") or {}
                r = gemini(f"""Voici une campagne de clipping payée. Extrais ses règles pour les respecter à la lettre.
Nom : {det.get('name')}
Description : {det.get('description')}
Réponds en JSON : {{"mentions": "@comptes à mentionner obligatoirement (ou vide)", "hashtags": "#hashtags obligatoires séparés par des espaces (inclure #shorts)",
"consigne": "1 ou 2 lignes en français à mettre dans la description (appel à l'action demandé par la marque, ou vide)",
"sources": ["liens vers les vidéos à découper si la description en donne (YouTube, Google Drive, Dropbox), sinon liste vide"]}}""", 0.2)
                champs = {"mentions": fusion(c.get("mentions"), re.findall(r"@[\w.]+", r.get("mentions") or ""))[:300],
                          "hashtags": fusion(c.get("hashtags") or "#shorts", re.findall(r"#\w+", r.get("hashtags") or ""))[:300],
                          "consigne": (r.get("consigne") or " ")[:500]}
                if r.get("sources") and not c.get("sources_auto"):
                    champs["sources_auto"] = "\n".join(r["sources"][:5])
                    c["sources_auto"] = champs["sources_auto"]
                maj("c_campagnes", c["id"], **champs)
            except Exception as e:
                log("règles campagne", c["nom"], str(e)[:150])
        liens = [x.strip() for x in (c.get("sources_auto") or "").split() if x.strip().startswith("http")]
        if not liens:
            continue
        deja = set(json.loads(c.get("vus") or "[]"))
        nouveaux = []
        for l in liens:
            try:
                nouveaux += [x for x in lister_source(l) if x not in deja]
            except Exception as e:
                log("source auto", l[:80], str(e)[:150])
        for u in nouveaux[:3]:
            sid = f"a{random.randint(10 ** 8, 10 ** 9 - 1)}"
            api("/api/r/maj", {"lignes": [{"table": "c_sources", "id": sid, "champs": {
                "campagne": c["id"], "lien": u, "nb": 3, "statut": "a_faire", "message": "Ajoutée automatiquement",
                "cree": dt.datetime.now(dt.timezone.utc).isoformat()}}]})
            deja.add(u)
        if nouveaux:
            log(f"  {c['nom']} : {min(3, len(nouveaux))} nouvelle(s) vidéo(s) à découper")
            maj("c_campagnes", c["id"], vus=list(deja)[-500:])


def lister_source(lien):
    """Liste les vidéos d'un lien : dossier Google Drive, chaîne ou playlist YouTube, ou fichier direct."""
    if "drive.google.com" in lien and "folders" in lien:
        import gdown
        fichiers = gdown.download_folder(url=lien, skip_download=True, quiet=True) or []
        return [f"https://drive.google.com/uc?id={f.id}" for f in fichiers
                if str(getattr(f, "path", "")).lower().endswith((".mp4", ".mov", ".mkv", ".webm"))]
    if re.search(r"youtube\.com/(@|channel/|c/|playlist|user/)", lien):
        out = run("yt-dlp", "--flat-playlist", "-J", "--playlist-end", "8", lien, timeout=120)
        return [f"https://www.youtube.com/watch?v={e['id']}" for e in json.loads(out).get("entries", []) if e.get("id")]
    return [lien]


# ---------------------------------------------------------------- découpe des campagnes
def telecharger_source(src, d):
    f = f"{d}/src.mp4"
    if src.get("fichier"):
        run("gh", "release", "download", src["fichier"], "-p", "src.mp4", "-D", d, "--clobber")
        return f
    if "drive.google.com" in src["lien"]:
        import gdown
        gdown.download(url=src["lien"], output=f, quiet=True, fuzzy=True)
        if os.path.exists(f) and os.path.getsize(f) > 10000:
            return f
        raise RuntimeError("Téléchargement Google Drive impossible")
    run("yt-dlp", "-q", "--no-playlist", "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "--merge-output-format", "mp4", "-o", f, src["lien"], timeout=1500)
    return f


def transcrire(f):
    from faster_whisper import WhisperModel
    m = WhisperModel("base", device="cpu", compute_type="int8")
    segs, info = m.transcribe(f, word_timestamps=True, vad_filter=True)
    segs = list(segs)
    mots = [(w.start, w.end, w.word.strip()) for s in segs for w in (s.words or []) if w.word.strip()]
    return segs, mots, info.language


def moments(segs, total, nb, campagne):
    texte = "\n".join(f"[{s.start:.1f}-{s.end:.1f}] {s.text.strip()}" for s in segs)[:60000]
    if texte and GEM:
        try:
            r = gemini(f"""Voici la transcription horodatée d'une vidéo (durée {total:.0f} s) pour la campagne « {campagne.get('nom', '')} ».
Choisis les {nb} meilleurs moments viraux pour des Shorts : chacun doit être compréhensible seul, commencer fort et durer entre 20 et 55 secondes.
{texte}
Réponds uniquement en JSON : [{{"debut": secondes, "fin": secondes, "titre": "titre YouTube 70 caractères max avec 1 emoji", "accroche": "4 à 6 mots choc", "description": "1 phrase"}}]""", 0.6)
            if isinstance(r, dict):
                r = r.get("moments") or r.get("clips") or []
            out = []
            for m in r:
                a, b = float(m["debut"]), float(m["fin"])
                b = min(b, a + 55, total)
                if b - a >= 12:
                    out.append(dict(m, debut=a, fin=b))
            if out:
                return out[:nb]
        except Exception as e:
            log("moments IA", e)
    pas = max(total / (nb + 1), 30)
    return [{"debut": min(i * pas + 5, max(total - 50, 0)), "fin": min(i * pas + 50, total),
             "titre": campagne.get("nom", "Clip"), "accroche": "", "description": ""} for i in range(nb)]


def decouper(src, plan, planning):
    camp = next((c for c in plan["campagnes"] if c["id"] == src.get("campagne")), {"id": src.get("campagne") or "", "nom": "Clips", "comptes": "[]"})
    maj("c_sources", src["id"], statut="en_cours", message="Téléchargement…")
    d = f"/tmp/src-{src['id']}"
    os.makedirs(d, exist_ok=True)
    try:
        f = telecharger_source(src, d)
    except Exception as e:
        if src.get("lien") and re.search(r"youtube\.com|youtu\.be", src["lien"]) and not src.get("fichier"):
            # YouTube bloque les serveurs du cloud : le relais du PC télécharge la vidéo et la renvoie
            return maj("c_sources", src["id"], statut="attente_pc", message="YouTube bloque le cloud : ton PC va la récupérer")
        return maj("c_sources", src["id"], statut="erreur", message=str(e)[:200] or "Téléchargement impossible")
    total = min(duree(f), 40 * 60)
    maj("c_sources", src["id"], message="Transcription…")
    try:
        segs, mots, langue = transcrire(f)
    except Exception as e:
        log("transcription", e)
        segs, mots = [], []
    ms = moments(segs, total, int(src.get("nb") or 5), camp)
    comptes = json.loads(camp.get("comptes") or "[]")
    vf = ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=26:2,eq=brightness=-0.1[f];"
          "[b]scale=1080:-2[v];[f][v]overlay=(W-w)/2:(H-h)/2-80,fps=30,format=yuv420p")
    faits = 0
    for k, m in enumerate(ms):
        if temps_restant() < 120:
            break
        vid = f"c{src['id'][:5]}{k}{random.randint(10, 99)}"
        a, b = m["debut"], m["fin"]
        mm = [(x - a, y - a, w) for x, y, w in mots if x >= a and y <= b]
        sous_titres(mm, f"{d}/{vid}.ass", m.get("accroche", ""), bas=True)
        out = f"{d}/{vid}.mp4"
        try:
            ffmpeg("-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", f, "-filter_complex",
                   vf + f",ass={d}/{vid}.ass:fontsdir=/usr/share/fonts", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "21", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", out)
            ffmpeg("-ss", "1", "-i", out, "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", f"{d}/{vid}.jpg")
            base = envoyer([out, f"{d}/{vid}.jpg"])
        except Exception as e:
            log("clip", e)
            continue
        compte = planning.choisir(comptes)
        connecte = bool(compte and (planning.comptes.get(compte) or {}).get("token"))
        desc = (m.get("description") or "") + ("\n\n" + camp["consigne"] if camp.get("consigne") else "") + \
            ("\n" + camp["mentions"] if camp.get("mentions") else "")
        titre = (m.get("titre") or camp.get("nom", ""))[:95]
        maj("c_videos", vid, type="clip", campagne=camp["id"], source=src["id"], titre=titre, description=desc,
            hashtags=camp.get("hashtags", "") or "#shorts", compte=compte, plateforme="youtube",
            video_url=base + f"{vid}.mp4", mini_url=base + f"{vid}.jpg", duree=round(b - a, 1),
            statut="pret" if connecte else "manuel", prevu=planning.creneau(compte) if connecte else None,
            cree=dt.datetime.now(dt.timezone.utc).isoformat())
        faits += 1
    maj("c_sources", src["id"], statut="fait" if faits else "erreur", message=f"{faits} clip(s) créé(s)" if faits else "Aucun clip créé")
    subprocess.run(["rm", "-rf", d])


# ---------------------------------------------------------------- YouTube
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]


def youtube(compte):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    info = json.loads(compte["token"])
    cr = Credentials.from_authorized_user_info(info, info.get("scopes") or SCOPES)
    if not cr.valid:
        cr.refresh(Request())
    return build("youtube", "v3", credentials=cr, cache_discovery=False)


NTFY = os.environ.get("NTFY_TOPIC", "").strip()  # sinon : réglage « ntfy_topic » du tableau de bord


def notifier_soumission(v, camp, url):
    """Notification iPhone (appli ntfy) : un clip de campagne vient d'être publié, il reste 30 min pour le soumettre.
    Toucher la notification lance le raccourci iPhone « Clipio » : il copie le lien du clip et ouvre la campagne."""
    if not NTFY:
        return
    lien = camp.get("lien") if "contentrewards.com" in (camp.get("lien") or "") else f"{CR}/c/submissions"
    raccourci = "shortcuts://run-shortcut?" + urllib.parse.urlencode(
        {"name": "Clipio", "input": "text", "text": f"{url} {lien}"}, quote_via=urllib.parse.quote)
    try:
        http("https://ntfy.sh/", {
            "topic": NTFY, "title": f"À soumettre avant {(dt.datetime.now(PARIS) + dt.timedelta(minutes=30)):%H:%M}",
            "message": f"{camp.get('nom') or 'Campagne'}\n{(v.get('titre') or '')[:80]}\n{url}",
            "click": raccourci, "priority": 5, "tags": ["moneybag"],
            "actions": [{"action": "view", "label": "Ouvrir la campagne", "url": lien}]}, timeout=20)
    except Exception as e:
        log("notification", str(e)[:150])


def publier(plan):
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    comptes = {c["id"]: c for c in plan["comptes"]}
    campagnes = {c["id"]: c for c in plan.get("campagnes", [])}
    global NTFY
    NTFY = NTFY or (plan.get("reglages") or {}).get("ntfy_topic", "").strip()
    auj = dt.date.today().isoformat()
    clients = {}
    enfants = {n["id"] for n in plan.get("niches", []) if n.get("style") == "enfants"}
    niches = {n["id"]: n for n in plan.get("niches", [])}
    for v in plan["a_publier"]:
        c = comptes.get(v.get("compte"))
        if not c or not c.get("token") or c.get("sature") == auj:
            continue
        if c.get("jour") != auj:
            c["jour"], c["faits"] = auj, 0
        if int(c.get("faits") or 0) >= int(c.get("quota") or 6):
            continue
        etape("publication", f"{(v.get('titre') or '')[:60]} → {c['id']}")
        f = f"/tmp/pub-{v['id']}.mp4"
        try:
            open(f, "wb").write(http(v["video_url"], timeout=300, brut=True))
            yt = clients.get(c["id"]) or youtube(c)
            clients[c["id"]] = yt
            titre = v["titre"] or "Short"
            style = (niches.get(v.get("niche")) or {}).get("style")
            journal = presse.est_journal(style)
            if not journal and "#shorts" not in titre.lower() and len(titre) < 90:
                titre += " #Shorts"
            camp = campagnes.get(v.get("campagne")) or {}
            desc = v.get("description") or ""
            # règles de la campagne appliquées même aux clips fabriqués avant leur mise à jour
            manque = [m for m in (camp.get("mentions") or "").split() if m.lower() not in desc.lower()]
            if manque:
                desc = (desc + "\n" + " ".join(manque)).strip()
            hashtags = fusion(v.get("hashtags") or "#shorts", (camp.get("hashtags") or "").split())
            tags = [t.strip("#") for t in hashtags.split() if t.startswith("#")][:12]
            corps = {"paidProductPlacementDetails": {"hasPaidProductPlacement": bool(v.get("campagne"))},
                     "snippet": {"title": titre[:100], "description": (desc + "\n\n" + hashtags).strip()[:4900],
                                 "tags": tags, "categoryId": "24", "defaultLanguage": "fr"},
                     "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": v.get("niche") in enfants}}
            quand = None
            if presse.est_presse(style):
                corps["snippet"].update(categoryId="25", defaultLanguage=presse.pays_de(style)["langue"], defaultAudioLanguage=presse.pays_de(style)["langue"])
                quand = presse.heure_publication(style)
                if quand:  # journal prêt en avance : YouTube le met en ligne tout seul à l'heure dite
                    corps["status"].update(privacyStatus="private", publishAt=quand.strftime("%Y-%m-%dT%H:%M:%SZ"))
            try:
                r = yt.videos().insert(part="snippet,status,paidProductPlacementDetails", body=corps,
                                       media_body=MediaFileUpload(f, chunksize=-1, resumable=True, mimetype="video/mp4")).execute()
            except HttpError as e:
                if "uploadLimitExceeded" in str(e) or "quotaExceeded" in str(e):
                    raise
                corps.pop("paidProductPlacementDetails", None)  # champ refusé : on publie sans
                r = yt.videos().insert(part="snippet,status", body=corps,
                                       media_body=MediaFileUpload(f, chunksize=-1, resumable=True, mimetype="video/mp4")).execute()
            url = f"https://www.youtube.com/watch?v={r['id']}" if journal else f"https://youtube.com/shorts/{r['id']}"
            maj("c_videos", v["id"], statut="publie", ext_id=r["id"], url_pub=url,
                publie=(quand or dt.datetime.now(dt.timezone.utc)).isoformat(), erreur=None)
            if journal and v.get("mini_url"):
                try:  # miniature maison (demande une chaîne au téléphone vérifié)
                    m = f"/tmp/mini-{v['id']}.jpg"
                    open(m, "wb").write(http(v["mini_url"], timeout=60, brut=True))
                    yt.thumbnails().set(videoId=r["id"], media_body=MediaFileUpload(m, mimetype="image/jpeg")).execute()
                except Exception as e:
                    log("  miniature refusée :", str(e)[:120])
            if v.get("campagne"):
                notifier_soumission(v, camp, url)
            c["faits"] = int(c.get("faits") or 0) + 1
            maj("c_comptes", c["id"], jour=auj, faits=c["faits"])
            log(f"  publié sur {c['nom']} : {r['id']}")
        except HttpError as e:
            raison = str(e)
            if "uploadLimitExceeded" in raison or "quotaExceeded" in raison:
                c["sature"] = auj
                maj("c_comptes", c["id"], sature=auj)
                log(f"  {c['nom']} : limite du jour atteinte")
            else:
                maj("c_videos", v["id"], statut="erreur", erreur=raison[:300])
        except Exception as e:
            maj("c_videos", v["id"], erreur=str(e)[:300])
            if "invalid_grant" in str(e):
                maj("c_comptes", c["id"], token="")
        finally:
            if os.path.exists(f):
                os.remove(f)


def stats(plan):
    comptes = {c["id"]: c for c in plan["comptes"] if c.get("token")}
    par = {}
    for v in plan["stats"]:
        par.setdefault(v["compte"], []).append(v)
    lignes = []
    for cid, c in comptes.items():
        try:
            yt = youtube(c)
            ch = yt.channels().list(part="statistics,snippet", mine=True).execute().get("items", [])
            if ch:
                st = ch[0]["statistics"]
                lignes.append({"table": "c_comptes", "id": cid, "champs": {
                    "abonnes": int(st.get("subscriberCount", 0)), "vues_total": int(st.get("viewCount", 0)),
                    "handle": ch[0]["snippet"].get("customUrl", ""), "maj": dt.datetime.now(dt.timezone.utc).isoformat()}})
            vids = par.get(cid, [])
            for i in range(0, len(vids), 50):
                lot = {x["ext_id"]: x["id"] for x in vids[i:i + 50]}
                for it in yt.videos().list(part="statistics", id=",".join(lot)).execute().get("items", []):
                    s = it["statistics"]
                    lignes.append({"table": "c_videos", "id": lot[it["id"]], "champs": {"vues": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0))}})
        except Exception as e:
            log("stats", cid, str(e)[:200])
    for i in range(0, len(lignes), 80):
        try:
            api("/api/r/maj", {"lignes": lignes[i:i + 80]})
        except Exception as e:
            log("envoi stats", e)
    # total du jour (vues cumulées de toutes les vidéos)
    try:
        tot = sum(x["champs"].get("vues", 0) for x in lignes if x["table"] == "c_videos")
        if tot:
            api("/api/r/maj", {"lignes": [{"table": "c_jours", "id": dt.datetime.now(PARIS).date().isoformat(), "champs": {"vues": tot}}]})
    except Exception as e:
        log("jour", e)


# ---------------------------------------------------------------- tour complet
def main():
    plan = lire_plan()
    planning = Planning(plan)
    pilote = plan["reglages"].get("pilote", "1") == "1"
    manuel = EVENT != "schedule"
    if plan["reglages"].get("campagnes", "1") == "1" or PAYLOAD.get("radar"):
        etape("radar", "Recherche des campagnes payées")
        try:
            radar(plan)
            etape("sources", "Préparation des campagnes et des sources")
            preparer_campagnes(plan)
            plan = lire_plan()
            planning = Planning(plan)
        except Exception as e:
            log("radar / campagnes :", str(e)[:200])
    log(f"Tour Clipio — {len(plan['niches'])} niches, {len(plan['sources'])} sources, {len(plan['a_publier'])} à publier")

    # 0. presse par pays et journaux du soir : en premier, l'info n'attend pas
    cible = PAYLOAD.get("niche")
    if (pilote or manuel) and not PAYLOAD.get("sources") and not PAYLOAD.get("radar"):
        if not cible or any(n["id"] == cible and presse.est_presse(n.get("style")) for n in plan["niches"]):
            try:
                presse.tour(sys.modules[__name__], plan, planning, cible)
            except Exception as e:
                log("presse :", str(e)[:300])

    # 1. sources des campagnes
    for src in plan["sources"]:
        if temps_restant() < 300:
            break
        log(f"Découpe de la source {src['id']}")
        etape("decoupe", f"Clips de la campagne {src.get('campagne')}")
        try:
            decouper(src, plan, planning)
        except Exception as e:
            maj("c_sources", src["id"], statut="erreur", message=str(e)[:200])

    # 2. vidéos IA
    if pilote or manuel:
        fait = {x["niche"]: x["n"] for x in plan["fait_jour"]}
        titres = {}
        for t in plan.get("titres", []):
            titres.setdefault(t["niche"], []).append(t["titre"] or "")
        try:
            MEMOIRE.update(json.loads(plan["reglages"].get("memoire") or "{}"))
        except Exception as e:
            log("mémoire illisible :", e)
        file = []
        cible = PAYLOAD.get("niche")
        maintenant = dt.datetime.now(dt.timezone.utc).isoformat()
        for n in plan["niches"]:
            if (cible and n["id"] != cible) or presse.est_presse(n.get("style")):
                continue
            if not cible and MEMOIRE["pause"].get(n["id"], "") > maintenant:
                continue
            reste = int(PAYLOAD.get("nb") or 0) if cible else int(n.get("par_jour") or 0) - fait.get(n["id"], 0)
            if (PAYLOAD.get("sources") or PAYLOAD.get("radar")) and not cible:
                reste = 0
            file += [n] * max(0, reste)
        random.shuffle(file)
        maxi = int(PAYLOAD.get("max") or 10)
        for n in file[:maxi]:
            if temps_restant() < 240:
                break
            if not cible and MEMOIRE["pause"].get(n["id"], "") > maintenant:
                continue
            compte = planning.choisir(json.loads(n.get("comptes") or "[]"))
            if not compte:
                log(f"Niche {n['nom']} : aucun compte associé")
                continue
            vid = f"ia{random.randint(10 ** 7, 10 ** 8 - 1)}"
            log(f"Vidéo IA « {n['nom']} » pour {compte}")
            etape("fabrication", f"{n['nom']} → {compte}")
            try:
                t = fabriquer_ia(n, compte, planning, titres.get(n["id"], []), vid)
                titres.setdefault(n["id"], []).insert(0, t or "")
            except PasDeNouveau as e:  # rien de neuf à raconter : on attend au lieu de se répéter
                log(f"  {n['nom']} : {e}, nouvel essai dans 6 h")
                MEMOIRE["pause"][n["id"]] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=6)).isoformat()
                maj("c_reglages", "memoire", valeur=json.dumps(MEMOIRE, ensure_ascii=False))
            except Exception as e:
                log("  échec :", e)
                maj("c_videos", vid, type="ia", niche=n["id"], compte=compte, statut="erreur", erreur=str(e)[:300],
                    titre=f"Échec {n['nom']}", cree=dt.datetime.now(dt.timezone.utc).isoformat())

    # 3. vidéos en attente d'une chaîne connectée : on les programme dès que la connexion arrive
    plan = lire_plan()
    planning = Planning(plan)
    lignes = []
    for v in plan.get("manuels", []):
        c = planning.comptes.get(v.get("compte")) or {}
        if c.get("token"):
            cr = planning.creneau(v["compte"])
            if cr:
                lignes.append({"table": "c_videos", "id": v["id"], "champs": {"statut": "pret", "prevu": cr}})
    if lignes:
        api("/api/r/maj", {"lignes": lignes})
        log(f"{len(lignes)} vidéo(s) en attente programmée(s)")
    # 4. publication + 5. vues
    plan = lire_plan()
    etape("publication", f"{len(plan.get('a_publier', []))} vidéo(s) à l'heure")
    publier(plan)
    etape("stats", "Mise à jour des vues")
    stats(plan)
    etape("fini", "Tour terminé")
    log("Tour terminé")


if __name__ == "__main__":
    main()
