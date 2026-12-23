# Feasibility test. Run: python feasibility.py <threads> <free|nofree> <limit s> <seed> <step 1 budget s>
# Example: uv run --with ortools python feasibility.py 1 free 55 1 50
import sys, collections
from ortools.sat.python import cp_model
workers=int(sys.argv[1]); free=sys.argv[2]=="free"; limit=float(sys.argv[3]); seed=int(sys.argv[4])
Q=lambda h:int(round((h-8)*4))   # 15-minute cells from 8:00
SPEC={"sport","fr","en"}
def subjects(y):
    if y==0: return []   # preschool: a room and a teacher, no timetable
    if y<=2: return [("ar",4,8 if y==1 else 7),("ar",2,6 if y==1 else 8),("math",4,3),("math",2,4),("isl",2,3),("art",2,3),("sport",4,2)]
    if y==3: return [("ar",4,6),("ar",2,3),("math",4,3),("math",2,4),("isl",2,3),("sci",2,2),("hist",2,1),("art",2,3),("en",4,2),("sport",4,2)]
    b=[("ar",4,4),("ar",2,5),("math",4,3),("math",2,3)]
    if y==4: return b+[("isl",2,4),("sci",2,2),("civ",2,2),("hist",2,2),("art",2,2),("fr",4,2),("en",4,2),("sport",6,1)]
    return b+[("isl",2,3),("sci",3,2),("civ",3,1),("hist",3,2),("art",3,1),("fr",4,3),("en",3,2),("sport",4,1)]
def periods(y,shift,d):  # list of periods, each a list of blocks
    low=y<=3
    if shift=="S":
        m=[(8,9.5),(9.75,11.25)]
        if d==2 or (d==4 and low): return [m]
        return [m,[(13,14.5 if d==4 else 15)]]
    if shift=="A":
        if d==2: return [[(8,12.5)]]
        if d==4 and low: return [[(8,11)]]
        return [[(8,10.5)],[(13,15)]]
    if d==2: return [[(12.5,17)]]
    if d==4 and low: return [[(11,14)]]
    return [[(10.5,13)],[(15,17)]]
groups={}
for y in range(6):
    for k in range(4):
        single = y==0 or (k==0 and y in(1,3,4,5))
        groups[(y,k)]="S" if single else None
rooms={};r=0
for g,s in groups.items():
    if s=="S": rooms[g]=r; r+=1
for cat in (lambda y:y<=3, lambda y:y>3):
    D=[g for g,s in groups.items() if s is None and cat(g[0])]
    assert len(D)%2==0
    for a,b in zip(D[::2],D[1::2]):
        groups[a],groups[b]="A","B"; rooms[a]=rooms[b]=r; r+=1
print("rooms used",r)
def hrs(y,s): return sum(l*n for t,l,n in subjects(y) if t==s)/4
teach={};load={}
for s,n in (("sport",2),("fr",3),("en",2)):
    L=[0]*n
    for g in sorted(groups,key=lambda g:-hrs(g[0],s)):
        h=hrs(g[0],s)
        if h: i=L.index(min(L)); L[i]+=h; teach[g,s]=(s,i)
    for i in range(n): load[s,i]=L[i]
print("teacher hours",load)

import time
T0=time.time()
def solver():
    s=cp_model.CpSolver(); s.parameters.num_workers=workers; s.parameters.random_seed=seed
    s.parameters.max_time_in_seconds=max(1,limit-(time.time()-T0)); return s
def place(m,g,subs,fixed=()):
    y,sh=g[0],groups[g]; X={}; cover=collections.defaultdict(list); byday=collections.defaultdict(list); cells=set()
    for s,l,n in subs:
        allv=[]
        for d in range(5):
            for p in periods(y,sh,d):
                ps,pe=Q(p[0][0]),Q(p[-1][1])
                for a,b in p:
                    cells|={(d,c) for c in range(Q(a),Q(b))}
                    for st in range(Q(a),Q(b)-l+1):
                        if s=="sport" and st!=ps and st+l!=pe: continue
                        if any((d,c) in fixed for c in range(st,st+l)): continue
                        v=m.NewBoolVar(""); X[g,s,l,d,st]=v; allv.append(v); byday[s,d].append(v)
                        for c in range(st,st+l): cover[d,c].append(v)
        m.Add(sum(allv)==n)
    for (s,d),vs in byday.items(): m.Add(sum(vs)<=(99 if s=="fill" else 4 if s=="ar" else 2 if s=="math" else 1))
    return X,cover,byday,cells
def stage2(g,fixed):
    m=cp_model.CpModel(); X,cover,_,cells=place(m,g,[x for x in subjects(g[0]) if x[0] not in SPEC],fixed)
    for c in cells-fixed:
        if not cover[c]: return None
        m.AddExactlyOne(cover[c])
    s=solver(); r=s.Solve(m)
    return [k for k,v in X.items() if s.Value(v)] if r in(2,4) else None
plan=[g for g in groups if g[0]>0]
m=cp_model.CpModel(); X={}; pen=[]; tcell=collections.defaultdict(list); tday=collections.defaultdict(list); byg=collections.defaultdict(list)
for g in plan:
    fl=collections.Counter()
    for a_,l_,n_ in subjects(g[0]):
        if a_ not in SPEC: fl[l_]+=n_
    x,cover,byday,cells=place(m,g,[s for s in subjects(g[0]) if s[0] in SPEC]+[("fill",l_,n_) for l_,n_ in fl.items()]); 
    for c in cells: m.AddExactlyOne(cover[c])
    x={k:v for k,v in x.items() if k[1]!="fill"}; X.update(x)
    for (gg,s,l,d,st),v in x.items():
        byg[g].append(((gg,s,l,d,st),v)); tday[teach[g,s],d].append(v)
        for c in range(st,st+l): tcell[teach[g,s],d,c].append(v)
    if g[0]>=4:
        for d in range(5): m.Add(sum(byday["fr",d])+sum(byday["en",d])<=1)
        for s in("fr","en"):
            for d in range(4):
                q=m.NewBoolVar(""); m.Add(q>=sum(byday[s,d])+sum(byday[s,d+1])-1); pen.append(q)
for vs in tcell.values(): m.AddAtMostOne(vs)
if free:
    for t in load:
        off=[m.NewBoolVar("") for _ in range(5)]; m.AddExactlyOne(off)
        for d in range(5):
            for v in tday[t,d]: m.AddImplication(off[d],v.Not())
m.Minimize(sum(pen)); full=None
budget=float(sys.argv[5])
for rnd in range(1,200):
    s=solver(); s.parameters.max_time_in_seconds=min(budget,s.parameters.max_time_in_seconds); r=s.Solve(m)
    if r not in(2,4): print("seed",seed,"round",rnd,s.StatusName(r)); break
    t1=time.time()-T0; full=[]; bad=0
    for g in plan:
        on=[(k,v) for k,v in byg[g] if s.Value(v)]
        fixed={(k[3],c) for k,_ in on for c in range(k[4],k[4]+k[2])}
        res=stage2(g,fixed)
        if res is None: bad+=1; m.AddBoolOr([v.Not() for _,v in on])
        else: full+=[k for k,_ in on]+res
    if time.time()-T0>limit: print("seed",seed,"time limit, unfilled",bad); break
    if not bad:
        busy=collections.Counter((teach[g,x],d,c) for g,x,l,d,st in full if x in SPEC for c in range(st,st+l))
        occ=collections.Counter((rooms[g],d,c) for g,x,l,d,st in full for c in range(st,st+l))
        assert max(busy.values())==1 and max(occ.values())==1
        for g in plan:
            assert sum(l for gg,_,l,_,_ in full if gg==g)==sum(l*n for _,l,n in subjects(g[0]))
        print("seed",seed,"OK rounds",rnd,"repeated-language days",s.ObjectiveValue(),f"total {time.time()-T0:.1f}s"); break
    print("seed",seed,"round",rnd,"unfilled groups",bad,f"{t1:.1f}s",flush=True)
