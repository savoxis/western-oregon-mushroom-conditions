"""Side checks behind the 2026-12-21 section of VALIDATION.md: the 9 Nov change undone, morel elevation, forest fit.
usage: python holdout_extra.py <workdir>   (same workdir as holdout.py, plus habitat.json from site/data/c)"""
import json,os,sys,copy,urllib.request,collections
sys.argv = [sys.argv[0], sys.argv[1], 'test']
HERE = os.path.dirname(os.path.abspath(__file__))
exec(open(HERE + '/holdout.py').read().replace('os.path.abspath(__file__)', repr(HERE + '/holdout.py')).split('if __name__ == "__main__":')[0])
base={sp:score_variant(sp) for sp in SPECIES}
def show(label,sp,var):
    for n,ys in (("design",DESIGN),("2023-25",TEST),("2026",CONFIRM)):
        a,c=metrics(sp,base[sp],ys),metrics(sp,var,ys)
        print("%-28s %-8s season %+.1f %s weather %+.1f %s"%(label,n,c["season"]-a["season"],diff_ci(sp,base[sp],var,ys,False),c["weather"]-a["weather"],diff_ci(sp,base[sp],var,ys,True)))
print("-- audit: the 9 Nov chanterelle change, undone (negative = the change helps)")
def old(c): c["trigger"]["opener_rule"]["rolling_7d_precip_in"]=1.5; c["penalties"].pop("frost_28F_last14d")
show("before 9 Nov","chanterelle",score_variant("chanterelle",patch=old))
print("-- outside the pre-set rule (large design gain on season only)")
for n in ("bands 500 ft wider","bands 1500 ft wider"): show(n,"morel_natural",score_variant("morel_natural",**IDEAS["morel_natural"]["elevation"][n]))
print("-- morel find elevations")
si=sj["species"].index("morel_natural")
pts=[(r[3],r[4]) for r in sj["rows"] if r[1]==si]
el=[]
for i in range(0,len(pts),100):
    q=pts[i:i+100]
    u="https://api.open-meteo.com/v1/elevation?latitude=%s&longitude=%s"%(",".join(str(p[0]) for p in q),",".join(str(p[1]) for p in q))
    el+=json.load(urllib.request.urlopen(u,timeout=60))["elevation"]
print("mapped morel finds",len(el),"below 1000 ft: %.0f%%"%(100*sum(e*3.28084<1000 for e in el)/len(el)))
print("-- forest fit: finds per 100 effort days by zone rating")
h=json.load(open(W + '/habitat.json'));print(str(h)[:900])

print("-- forest fit")
T=h["zones"]
for sp in SPECIES:
    zs=[z for z in ZONES if sp in b.zone_species(REG,z)]
    f,e=obs(sp)
    for n,ys in (("design",DESIGN),("2023-25",TEST),("2026",CONFIRM)):
        out=[]
        for t in ("strong","average","weak"):
            ids={z["id"] for z in zs if T.get(z["id"],{}).get("tier")==t}
            nf=sum(1 for k in f if k[0] in ids and k[1] in ys); ne=sum(1 for k in e if k[0] in ids and k[1] in ys)
            out.append("%s %.1f (%d zones, %d finds)"%(t,100*nf/ne if ne else 0,len(ids),nf))
        print("%-14s %-8s "%(sp,n)+" | ".join(out))
print("-- morel wider bands, counting only finds at 1000 ft or more")
big={(round(p[0],3),round(p[1],3)) for p,m in zip(pts,el) if m*3.28084>=1000}
sj["rows"]=[r for r in sj["rows"] if r[1]!=si or (round(r[3],3),round(r[4],3)) in big]
OBS.clear()
for n in ("bands 500 ft wider","bands 1500 ft wider"): show(n,"morel_natural",score_variant("morel_natural",**IDEAS["morel_natural"]["elevation"][n]))
print("-- morel wider bands, only finds within 1000 ft of the matched zone's elevation")
elev={(round(p[0],3),round(p[1],3)):m*3.28084 for p,m in zip(pts,el)}
zs=[z for z in ZONES if "morel_natural" in b.zone_species(REG,z)]; ze={z["id"]:z["elev_ft"] for z in zs}
def same(r):
    k=near(r[3],r[4],zs); return bool(k) and abs(elev.get((round(r[3],3),round(r[4],3)),-9e9)-ze[k])<=1000
sj["rows"]=[r for r in sj["rows"] if r[1]!=si or same(r)]
OBS.clear()
print("find-days", [sum(1 for k in obs("morel_natural")[0] if k[1] in ys) for ys in (DESIGN,TEST,CONFIRM)])
for n in ("bands 500 ft wider","bands 1500 ft wider"): show(n,"morel_natural",score_variant("morel_natural",**IDEAS["morel_natural"]["elevation"][n]))
