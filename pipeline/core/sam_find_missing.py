"""Look for holds nobody outlined: run SAM 2's automatic mask generator over the
whole clean photo in overlapping tiles and list hold-sized objects that no current
outline covers, ranked by colour contrast with the wall around them. Most hits are
chalk marks, tick lists and shadows; the list is for a human to look through. On
2 Dec it found two real holds (now 448, 449).

    python3 core/sam_find_missing.py --ckpt sam2.1_hiera_large.pt   # -> out/missing_candidates.json
"""
import argparse, json
from pathlib import Path
import numpy as np, cv2, torch
from sam2.build_sam import build_sam2
from sam2.automatic_mask_generator import SAM2AutomaticMaskGenerator
PIPE = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--photo", default=str(PIPE / "out/clean/clean_hi.png"))
ap.add_argument("--polys", default=str(PIPE / "out/sam_polygons.json"))
ap.add_argument("--ckpt", required=True)
ap.add_argument("--out", default=str(PIPE / "out/missing_candidates.json"))
A = ap.parse_args()
img=cv2.cvtColor(cv2.imread(A.photo),cv2.COLOR_BGR2RGB); H,W=img.shape[:2]
polys=json.load(open(A.polys))['holds']
cover=np.zeros((H,W),np.uint8)
for h in polys:
    cv2.fillPoly(cover,[(np.array(h['polygon'])*2).astype(np.int32)],1)
cover_d=cv2.dilate(cover,np.ones((7,7),np.uint8))
model=build_sam2("configs/sam2.1/sam2.1_hiera_l.yaml",A.ckpt,device='cuda')
gen=SAM2AutomaticMaskGenerator(model,points_per_side=32,pred_iou_thresh=0.8,stability_score_thresh=0.9,min_mask_region_area=100)
T=900; O=150; found=[]
with torch.inference_mode(), torch.autocast("cuda",dtype=torch.bfloat16):
  for y in range(0,H-O,T-O):
    for x in range(0,W-O,T-O):
      tile=img[y:y+T,x:x+T]
      for m in gen.generate(tile):
        seg=m['segmentation']; a=seg.sum()
        if a<500 or a>60000: continue
        ys,xs=np.nonzero(seg)
        if xs.min()==0 or ys.min()==0 or xs.max()==tile.shape[1]-1 or ys.max()==tile.shape[0]-1: continue
        cov=cover_d[y:y+T,x:x+T][seg].mean()
        if cov>0.25: continue
        # hold-like: distinct from surrounding wall in colour
        ring=cv2.dilate(seg.astype(np.uint8),np.ones((15,15),np.uint8)).astype(bool)&~seg
        lab=cv2.cvtColor(tile,cv2.COLOR_RGB2LAB).astype(float)
        dE=np.linalg.norm(lab[seg].mean(0)-lab[ring].mean(0))
        found.append(dict(cx=round(float(xs.mean()+x)/2,1),cy=round(float(ys.mean()+y)/2,1),area=float(a)/4,dE=round(float(dE),1),iou=round(float(m['predicted_iou']),3),
             bbox=[float(xs.min()+x)/2,float(ys.min()+y)/2,float(xs.max()+x)/2,float(ys.max()+y)/2],cov=round(float(cov),2)))
# dedupe by centre
found.sort(key=lambda f:-f['dE']); keep=[]
for f in found:
    if all(abs(f['cx']-k['cx'])>8 or abs(f['cy']-k['cy'])>8 for k in keep): keep.append(f)
json.dump(keep,open(A.out,'w'),indent=0)
print(len(found),len(keep))
for k in keep[:30]: print(k)
