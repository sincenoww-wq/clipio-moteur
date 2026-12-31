import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import clipio, presse
presse.C = clipio
Q = ["parliament building","storm clouds","prison","cargo port","bank notes","courthouse","hospital corridor","server room","computer keyboard","car factory","airport runway","oil refinery"]
for k in PAYS if (PAYS := presse.PAYS) else {}: Q += PAYS[k]["decor"]
for q in dict.fromkeys(Q + [x for l in presse.SECOURS.values() for x in l] + ["earth space night"]):
    l = presse._pixabay(q, "usa america washington capitol new york france paris algeria algiers")
    print(f"{len(l):3} {q:22}", " || ".join(x[5][:60] for x in l[:3]), flush=True)
