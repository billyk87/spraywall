"""Locator file for eval/measure.py, derived from the ring guides (the original
locators_all.json is not in the repo): centre = guide centroid, r = equal-area radius.

    python3 eval/locators_from_guides.py out/guides.json eval/locators.json
"""
import json, math, sys, numpy as np
g=json.load(open(sys.argv[1])); out=[]
for h in g["holds"]:
    p=np.array(h["guide_canon"],float); x,y=p[:,0],p[:,1]
    a=0.5*abs(np.dot(x,np.roll(y,1))-np.dot(y,np.roll(x,1)))
    cx,cy=p.mean(0); r=math.sqrt(a/math.pi)
    out.append(dict(hold_id=int(h["hold_id"]),locator_canon=[cx,cy,r],locator=[2*cx,2*cy,2*r],locator_source=h.get("locator_source","ring")))
json.dump({"holds":out},open(sys.argv[2],"w"))
print(len(out))
