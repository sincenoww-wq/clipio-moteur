"""Fabrique de vraies éditions sans rien publier ni écrire dans la base : fichiers rangés dans la version de test « essai-presse »."""
import datetime as dt, os, subprocess, sys, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import clipio, presse
presse.C = clipio
from zoneinfo import ZoneInfo
clipio.maj = lambda *a, **k: None
plan = clipio.api("/api/r/plan")
print("réglages :", sorted(plan["reglages"]), "| niches presse :", [n["id"] for n in plan["niches"] if presse.est_presse(n.get("style"))])
print("champs a_publier/niches :", sorted(plan["niches"][0]), sorted((plan["a_publier"] or [{}])[0]))
ok = 0
for st in sys.argv[1:]:
    print("=====", st, flush=True)
    n = next(x for x in plan["niches"] if x.get("style") == st)
    due = presse.edition_due(st) or ("soir", dt.datetime.now(ZoneInfo(presse.pays_de(st)["fuseau"])).date())
    d = f"/tmp/essai-{st}"
    try:
        f, fic, tit = presse.fabriquer(n, "test", st, [], due[0], due[1], d)
        import json
        print("TITRE", f["titre"], "|", f["duree"], "s |", os.path.getsize(fic[0]) // 10**6, "Mo"); print(f["description"]); print(f["hashtags"])
        for q in json.loads(f["script"])["phrases"]: print("  »", q)
        subprocess.run(["gh", "release", "upload", "essai-presse", *fic, "--clobber"], check=True); ok += 1
    except Exception:
        traceback.print_exc()
print("RÉUSSIS", ok, "/", len(sys.argv) - 1, "en", round(clipio.time.time() - clipio.DEBUT), "s")
