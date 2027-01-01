import sys, json
sys.path.insert(0, ".")
import clipio as C
ecrits = []
C.maj = lambda *a, **k: ecrits.append(a)
plan = C.lire_plan()
C.MEMOIRE.update(json.loads(plan["reglages"]["memoire"]))
print("T| mémoire", {k: len(v) for k, v in C.MEMOIRE["sujets"].items()}, len(C.MEMOIRE["matchs"]))
N = {n["id"]: n for n in plan["niches"]}
res = C.resultats_foot()
print("T| matchs récents", [(m["cle"], m["bd"], m["be"]) for m in res])
C.resultats_foot = lambda: res
for i in ("resume-foot", "resume-foot", "resume-foot", "ko", "business", "trading", "islam"):
    try:
        s = C.script_ia(N[i], [])
        C.MEMOIRE["sujets"].setdefault(i, []).append(f"{s.get('cle')} : {s.get('sujet')}")
        C.MEMOIRE["matchs"] += s.get("matchs", [])
        print("T|", i, json.dumps({k: s.get(k) for k in ("cle", "sujet", "titre", "accroche", "phrases", "description", "matchs")}, ensure_ascii=False))
    except C.PasDeNouveau as e:
        print("T|", i, "RIEN DE NEUF :", e)
    except Exception as e:
        print("T|", i, "ERREUR", type(e), str(e)[:200])
# doublon forcé : la 1re réponse de l'IA est un sujet déjà fait, la 2e est nouvelle ; puis 4 refus d'affilée
faux = {"cle": "FedEx", "sujet": "Fred Smith sauve FedEx", "titre": "x", "phrases": ["a"]}
neuf = {"cle": "Patagonia", "sujet": "Yvon Chouinard donne Patagonia", "titre": "y", "phrases": ["a"]}
r = iter([dict(faux), dict(neuf)]); C.gemini = lambda *a: next(r)
print("T| doublon forcé ->", C.script_ia(N["business"], [])["cle"])
C.gemini = lambda *a: dict(faux)
try: C.script_ia(N["business"], []); print("T| ÉCHEC : doublon accepté")
except C.PasDeNouveau as e: print("T| 4 doublons ->", e)
print("T| écritures :", ecrits)
