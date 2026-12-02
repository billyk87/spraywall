"""Bolts for the SAM 2 wall.

Starts from the curated bolt set (out/bolts_curated.json), keeps a bolt only if its
centre lies inside the hold's new outline, and adds the bolts of the holds that had
none because they had no real outline: 117 (outlined on bare wall before) and the new
holds 448 and 449. Those five were placed by hand from the photo (a Hough-circle pass
found the obvious ones but also fired on moulded dimples). Washer colour is the median
of the photo under the bolt.

    python3 core/sam_bolts.py      # -> out/bolts_sam.json
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

PIPE = Path(__file__).resolve().parents[1]
photo = sys.argv[1] if len(sys.argv) > 1 else str(PIPE / "out/clean/clean_hi.png")
img = cv2.cvtColor(cv2.imread(photo), cv2.COLOR_BGR2RGB)
B = json.loads((PIPE / "out/bolts_curated.json").read_text())
P = {h["hold_id"]: np.array(h["polygon"], np.float32)
     for h in json.loads((PIPE / "out/sam_polygons.json").read_text())["holds"]}
dropped=[]; kept=0
for e in B['holds']:
    p=P.get(e['hold_id'])
    if p is None: continue
    ok=[]
    for b in e['bolts']:
        d=cv2.pointPolygonTest(p.reshape(-1,1,2),(b['x'],b['y']),True)
        if d>=0.0: ok.append(b)
        else: dropped.append((e['hold_id'],round(d,1)))
    kept+=len(ok); e['bolts']=ok
B['holds']=[e for e in B['holds'] if e['bolts']]
def colour(x,y,r):
    yy,xx=np.mgrid[-12:13,-12:13]; m=(xx**2+yy**2)<=(1.4*r*2)**2
    px=img[int(y*2)-12:int(y*2)+13,int(x*2)-12:int(x*2)+13][m]
    return '#%02x%02x%02x'%tuple(int(v) for v in np.median(px,0))
MAN={117:[(989.2,568.8,3.0),(1027.2,589.2,3.9),(1067.2,552.7,3.0)],448:[(898.0,1311.5,3.5)],449:[(1249.2,761.8,3.5)]}
B['holds']=[e for e in B['holds'] if e['hold_id'] not in MAN]
for hid,bs in MAN.items():
    B['holds'].append({'hold_id':hid,'bolts':[{'x':x,'y':y,'r':r,'colour':colour(x,y,r),'score':1.0,'evidence':{'source':'manual (SAM 2 pass)'}} for x,y,r in bs]})
B['holds'].sort(key=lambda e:e['hold_id'])
B['all_hold_ids']=sorted(P); B['n_polys']=len(P); B['n_holds_with_bolts']=len(B['holds'])
B['polys_path']='pipeline/out/sam_polygons.json'
B['note']+=(' | SAM 2 pass: bolts re-checked against the new outlines (centre inside the outline), '
            f'{len(dropped)} dropped; 117 (was outlined on bare wall), 448, 449 (new holds) placed by hand from the photo')
(PIPE / 'out/bolts_sam.json').write_text(json.dumps(B, indent=1))
print('kept',kept,'dropped',dropped,'holds with bolts',len(B['holds']))
