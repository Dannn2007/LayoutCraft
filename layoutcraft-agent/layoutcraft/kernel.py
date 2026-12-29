"""Domain boundary. No model, credential or transaction access."""
from time import monotonic
from .floorplan import solve,stamp
from .geometry import errors,check_before_route
from .placement import alternatives,compare,VARIANTS
from .views import spatial
from .verify import verify
from .rulebook import early, blocks

def ascii_diff(before,after):
    same=all(before[k]==after[k] for k in ("layer","origin_nm","cell_nm","window_cells"))
    delta={"from":before["map_hash"],"to":after["map_hash"]}
    if not same: return {**delta,"reframed":True,"new_frame":after}
    return {**delta,"reframed":False,"changed_rows":{
        str(i):b for i,(a,b) in enumerate(zip(before["ascii_map"].splitlines(),after["ascii_map"].splitlines())) if a!=b}}

class Kernel:
    solve=staticmethod(solve)
    verify=staticmethod(verify)
    ascii_diff=staticmethod(ascii_diff)
    def __init__(self,d,plan):
        self.d,self.plan=d,plan

    def ascii_map(self,layout,layer="top",scale=0,**scope):
        out=spatial(self.d,layout,layer={"top":0,"bottom":1,"plane":2}[layer],zoom=scale,**scope)
        return dict(out,text=out["ascii_map"],legend_table=out["legend"])

    def rule_check(self,layout,scope="global"):
        start=monotonic()
        issues=errors(self.d,layout)
        checked=early(self.d,layout) if not issues else []
        issues.extend(item["id"] for item in checked if blocks(item))
        if monotonic()-start>(.15 if scope=="local" else 1.5):
            raise TimeoutError("Rule check exceeded limit")
        return stamp({"violations":issues,"bound_checks":checked,"verdict":"fail" if issues else "pass"})

    def pre_route(self,layout,mode="strict",version=0):
        return check_before_route(self.d,layout,version,mode)

    def candidates(self,source="goal_driven",target=(),objective="weighted",preserve=(),limit=5,
                   base=None,variants=VARIANTS,region=False):
        if source not in ("goal_driven","optimization_driven","violation_driven"):
            raise ValueError("Unknown patch source")
        if not 1<=limit<=32 or set(target)-set(self.d["items"]) or set(preserve)-set(self.d["items"]):
            raise ValueError("Invalid candidate scope")
        if preserve and base is None: raise ValueError("Preserve requires a baseline")
        valid=[]
        for p in alternatives(self.d,self.plan,variants,target,base,region):
            if any(p["poses"][r]!=base["poses"][r] for r in preserve): continue
            check=self.rule_check(p)
            if check["verdict"]!="pass": continue
            p["bound_checks"]=check["bound_checks"]
            p["patch"]=stamp(dict(patch_id=p["id"],source=source,kind="placement",target=list(target),
                      args=dict(variant=p["variant"],objective=objective,preserve=list(preserve)),
                      expected=p["metrics"],cost=p["cost"]))
            valid.append(p)
        return sorted(valid,key=lambda p:(p["cost"],p["id"]))[:limit]

    def arrange(self,block,objective,base,variants=VARIANTS):
        refs=self.plan["blocks"][block]
        return self.candidates("optimization_driven",refs,objective,base=base,variants=variants,region=True)

    def observe(self,p,pool):
        view=self.ascii_map(p,scale=1)
        return stamp(dict(overview=view,placement_rules=p.get("bound_checks",[]),violations=self.rule_check(p)["violations"],
                          candidates=compare(pool),candidate_patches=[x["patch"] for x in pool]))
