"""Sprite colour error: median Lab colour of the photo inside each hold vs the median
colour of the rendered wall inside the same outline (deltaE76), plus the cast on
near-neutral holds and the chroma ratio on colourful ones.

    python3 -c "import cairosvg; cairosvg.svg2png(url='../app/walls/wall_lasso.svg', write_to='/tmp/w.png', output_width=3168)"
    python3 eval/colour_error.py /tmp/w.png [polys.json] [clean_hi.png]
"""
import json, sys
from pathlib import Path
import cv2, numpy as np
PIPE = Path(__file__).resolve().parents[1]
rend = cv2.imread(sys.argv[1])
polys = sys.argv[2] if len(sys.argv) > 2 else str(PIPE / "out/sam_polygons.json")
photo = cv2.imread(sys.argv[3] if len(sys.argv) > 3 else str(PIPE / "out/clean/clean_hi.png"))
P = {h['hold_id']: np.array(h['polygon']) for h in json.load(open(polys))['holds']}
L1=cv2.cvtColor(photo,cv2.COLOR_BGR2LAB).astype(float); L2=cv2.cvtColor(rend[...,:3],cv2.COLOR_BGR2LAB).astype(float)
rows=[]
for k,p in P.items():
    m=np.zeros(photo.shape[:2],np.uint8); cv2.fillPoly(m,[(p*2).astype(np.int32)],1); m=cv2.erode(m,np.ones((7,7),np.uint8)).astype(bool)
    if m.sum()<50: continue
    a=np.median(L1[m],0); b=np.median(L2[m],0)
    a[0]*=100/255; b[0]*=100/255; a[1:]-=128; b[1:]-=128
    rows.append((k,a,b))
A=np.array([r[1] for r in rows]); B=np.array([r[2] for r in rows]); d=B-A
dE=np.linalg.norm(d,axis=1)
print('n',len(rows),'dE mean %.1f p50 %.1f p90 %.1f'%(dE.mean(),np.median(dE),np.percentile(dE,90)))
print('mean dL %.1f da %.1f db %.1f'%tuple(d.mean(0)))
cA=np.hypot(A[:,1],A[:,2]); cB=np.hypot(B[:,1],B[:,2])
lo=cA<12; print('neutral holds (photo chroma<12):',lo.sum(),' mean da %.1f db %.1f, render chroma %.1f vs photo %.1f'%(d[lo,1].mean(),d[lo,2].mean(),cB[lo].mean(),cA[lo].mean()))
hi=cA>=25; print('colourful holds:',hi.sum(),' chroma render/photo %.2f'%(np.median(cB[hi]/cA[hi])))
