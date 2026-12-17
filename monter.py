"""Montage Clipio dans le cloud (GitHub Actions).
1. récupère la vidéo envoyée depuis le tableau de bord
2. écrit une légende adaptée à chaque réseau (Gemini)
3. produit une version 9:16 1080x1920 propre, prête pour tous les réseaux
4. renvoie le tout au tableau de bord : la vidéo part ensuite partout
"""
import json, os, re, subprocess, sys, urllib.request, urllib.error

W = os.environ["WORKER_URL"].rstrip("/")
TOK = os.environ["SYNC_TOKEN"]
GEM = os.environ.get("GEMINI_KEY", "")
JID = os.environ["JOB_ID"]
RESEAUX = {
    "youtube": "YouTube Shorts : titre accrocheur de 70 caractères max avec #Shorts, puis une description SEO de 3 phrases et 5 hashtags.",
    "tiktok": "TikTok : une phrase d'accroche courte et punchy, 3 à 5 hashtags tendance.",
    "instagram": "Instagram Reels : légende de 2 à 3 lignes avec un appel à commenter, 8 hashtags pertinents.",
    "facebook": "Facebook Reels : 1 à 2 phrases conversationnelles, 2 hashtags maximum.",
    "threads": "Threads : une phrase naturelle façon conversation, pas plus d'un hashtag.",
    "x": "X : 200 caractères max, percutant, 1 à 2 hashtags.",
}


def req(chemin, data=None, methode=None, entetes=None, brut=False):
    r = urllib.request.Request(W + chemin, data=data, method=methode,
                               headers={"Authorization": f"Bearer {TOK}", "User-Agent": "clipio-moteur", **(entetes or {})})
    with urllib.request.urlopen(r, timeout=300) as rep:
        return rep.read() if brut else json.loads(rep.read() or b"{}")


def fin(**d):
    req(f"/api/runner/fin?id={JID}", json.dumps(d).encode(), "POST", {"content-type": "application/json"})


def ffmpeg(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)


def duree(f):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def transcrire_extrait(src):
    """Quelques secondes d'image pour aider l'IA : on lui envoie 3 images de la vidéo."""
    imgs = []
    d = max(duree(src), 1)
    for i, t in enumerate((d * .15, d * .5, d * .85)):
        f = f"img{i}.jpg"
        ffmpeg("-ss", f"{t:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=512:-2", f)
        imgs.append(f)
    return imgs


def legendes(job, imgs):
    if not GEM:
        return {k: job.get("contexte") or job["nom"] for k in RESEAUX}
    import base64
    consigne = ("Tu es un expert des réseaux sociaux francophones. Voici 3 images d'une vidéo courte"
                + (f" et le contexte donné par l'auteur : « {job['contexte']} »" if job.get("contexte") else "")
                + ". Écris en français une légende différente et optimisée pour chaque réseau :\n"
                + "\n".join(f"- {k} : {v}" for k, v in RESEAUX.items())
                + "\nRéponds uniquement en JSON : un objet avec exactement les clés "
                + ", ".join(RESEAUX) + ", chaque valeur étant le texte complet à publier."
                + " Pour youtube, la valeur est un objet {\"titre\": ..., \"description\": ...}.")
    parts = [{"text": consigne}] + [{"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(open(f, "rb").read()).decode()}} for f in imgs]
    corps = json.dumps({"contents": [{"parts": parts}], "generationConfig": {"responseMimeType": "application/json", "temperature": .8}}).encode()
    import time
    modeles = ["gemini-flash-latest", "gemini-flash-lite-latest"]
    try:  # modèles réellement disponibles pour cette clé
        r = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers={"x-goog-api-key": GEM})
        with urllib.request.urlopen(r, timeout=30) as rep:
            for m in json.loads(rep.read()).get("models", []):
                n = m["name"].split("/")[-1]
                if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n and not re.search(r"image|tts|audio|live", n) and n not in modeles:
                    modeles.append(n)
    except Exception as e:
        print("Liste des modèles :", e, file=sys.stderr)
    for essai in range(4):  # Google est parfois surchargé (503) : on réessaie en patientant
        for modele in modeles[:5]:
            try:
                r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{modele}:generateContent",
                                           data=corps, headers={"content-type": "application/json", "x-goog-api-key": GEM})
                with urllib.request.urlopen(r, timeout=90) as rep:
                    txt = json.loads(rep.read())["candidates"][0]["content"]["parts"][0]["text"]
                d = json.loads(re.sub(r"^```(json)?|```$", "", txt.strip()))
                if all(k in d for k in RESEAUX):
                    print("Légendes écrites par", modele)
                    return d
            except Exception as e:
                print("Gemini", modele, e, file=sys.stderr)
        time.sleep(10 * (essai + 1))
    return {k: job.get("contexte") or job["nom"] for k in RESEAUX}


def main():
    job = req(f"/api/runner/job?id={JID}")["job"]
    subprocess.run(["gh", "release", "download", f"job-{JID}", "-p", "src.mp4", "--clobber"], check=True)
    d = duree("src.mp4")
    if d <= 0:
        return fin(erreur="Vidéo illisible")
    imgs = transcrire_extrait("src.mp4")
    leg = legendes(job, imgs)
    # Une seule version verticale 1080x1920 (fond flou si la vidéo n'est pas verticale), 3 min max
    vf = ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=24:2,eq=brightness=-0.08[f];"
          "[b]scale=1080:1920:force_original_aspect_ratio=decrease[v];[f][v]overlay=(W-w)/2:(H-h)/2,fps=30,format=yuv420p")
    ffmpeg("-i", "src.mp4", "-t", "180", "-filter_complex", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", "out.mp4")
    ffmpeg("-ss", f"{min(d * .3, 5):.2f}", "-i", "out.mp4", "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", "mini.jpg")
    subprocess.run(["gh", "release", "upload", f"job-{JID}", "out.mp4", "mini.jpg", "--clobber"], check=True)
    base = f"https://github.com/{os.environ['GH_REPO']}/releases/download/job-{JID}"
    fin(legendes=leg, sorties={"video": f"{base}/out.mp4", "miniature": f"{base}/mini.jpg", "duree": round(min(d, 180), 1)})
    print("Prêt :", JID)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Erreur :", e, file=sys.stderr)
        try:
            fin(erreur=str(e)[:300])
        except Exception:
            pass
        sys.exit(1)
