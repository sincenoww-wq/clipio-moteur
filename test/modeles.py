"""Quels modèles Gemini répondent avec la clé, et quelle limite bloque les autres."""
import json, os, re, time, urllib.error, urllib.request
K = os.environ["GEMINI_KEY"]
B = "https://generativelanguage.googleapis.com/v1beta/models"
def http(u, d=None):
    r = urllib.request.Request(u, data=json.dumps(d).encode() if d else None, headers={"x-goog-api-key": K, "content-type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=90).read())
noms = [m["name"].split("/")[-1] for m in http(B + "?pageSize=300")["models"] if "generateContent" in m.get("supportedGenerationMethods", [])]
noms = [n for n in noms if not re.search(r"image|tts|audio|live|robotics|computer|embedding|veo|imagen|lyria|nano|research|transcri", n)]
print(len(noms), noms, flush=True)
for n in noms * 2:
    if not re.search("gemini-4|helium", n): continue
    t = time.time()
    try:
        d = http(f"{B}/{n}:generateContent", {"contents": [{"parts": [{"text": "Réponds en JSON : {\"ok\": true}"}]}], "generationConfig": {"responseMimeType": "application/json"}})
        print("OK ", n, d.get("modelVersion"), round(time.time() - t, 1), "s", flush=True)
    except urllib.error.HTTPError as e:
        b = e.read().decode("utf8", "ignore").replace(K, "***")
        print(e.code, n, re.findall(r'"quotaId": "([^"]+)"', b), re.findall(r'"quotaValue": "([^"]+)"', b), re.findall(r'"retryDelay": "([^"]+)"', b), "" if e.code == 429 else b[:120].replace("\n", " "), flush=True)
    except Exception as e:
        print("ERR", n, str(e)[:80], flush=True)
    time.sleep(1.5)
