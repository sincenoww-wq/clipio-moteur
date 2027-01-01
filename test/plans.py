import sys, os, json, random, subprocess
sys.path.insert(0, ".")
import clipio as C
print("T| clé pexels", bool(os.environ.get("PEXELS_KEY")))
import tempfile
os.makedirs("/tmp/x", exist_ok=True)
for n, l in C.DECORS.items():
    for q in l:
        C.video_precise(q, "/tmp/x/a.mp4", 1, 10**6, set(), n)  # durée impossible : remplit la banque sans rien télécharger
        b = C._BANQUE.get((q, n), [])
        print("T|", n, "|", q, "|", len(b), "|", sum(h["duration"] >= 5 for h in b))
essais = {"resume-foot": ["x"] * 9, "ko": ["boxing ring lights", "exhausted boxer ropes", "hospital corridor night", "vintage meeting room"],
          "business": ["red paperclip", "fish pen", "snowmobile mountain", "suburban house"], "trading": ["worried trader phone", "broken piggy bank", "falling stock chart", "plant coins growth"],
          "gaming": ["medieval market food", "dragon runes stone", "mountain peak snow", "gaming keyboard neon"], "islam": ["sunrise valley", "warm tea mug", "cozy living room", "sunset lake"],
          "football": ["referee angry players", "thick fog stadium", "corner flag impact", "subscribe soccer ball"], "ia": ["ocean cleaning robot", "mushroom packaging bio", "underwater drone reef", "phone subscribe hand"]}
for n, l in essais.items():
    deja, fs = set(), []
    for k, q in enumerate(l):
        f, g = C.media("", q, "/tmp/x", k, 50 + k * 7, 5, deja, n)
        o = f"/tmp/x/{n}-{k}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", *(["-ss", "1"] if g == "video" else []), "-i", f, "-vf", "scale=-1:300,crop=170:300", "-frames:v", "1", o]); fs.append(o)
    ent = sum((["-i", x] for x in fs), [])
    subprocess.run(["ffmpeg", "-v", "error", "-y", *ent, "-filter_complex", f"hstack=inputs={len(fs)}", f"/tmp/x/plans-{n}.jpg"])
subprocess.run("gh release upload essai-presse /tmp/x/plans-*.jpg --clobber", shell=True)
