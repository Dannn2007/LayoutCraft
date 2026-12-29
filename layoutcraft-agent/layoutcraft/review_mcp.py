"""Read/write only a single isolated run. No user-specified filesystem paths."""
import sys
import time
import traceback
from functools import wraps
from .review_session import Workspace, index_source, load, save, canonical
from . import review_branch


def build(w):
    from mcp.server.fastmcp import FastMCP
    m=FastMCP("LayoutCraft",log_level="ERROR")

    from . import review_tuning
    tuning=bool(w is not None and w.manifest.get("tuning"))
    def tool(fn):
        if tuning and fn.__name__ not in review_tuning.TOOLS:return fn
        if not tuning and fn.__name__ in ("tuning_view","tune_native"):return fn
        if fn.__name__=="route" and w is not None and w.manifest.get("repair_anchor"):
            return fn
        @wraps(fn)
        def call(*args,**kwargs):
            w.event(fn.__name__,dict(args=list(args),kwargs=kwargs))
            try:
                result=fn(*args,**kwargs)
                reply=canonical(result)
            except Exception as exc:
                with (w.root/"evidence"/"local-errors.txt").open("a") as stream:
                    traceback.print_exc(file=stream)
                result=dict(error=type(exc).__name__,detail=str(exc).replace(str(w.root),"<workspace>")[:600])
                reply=canonical(result)
            w.event(fn.__name__+"_result",result)
            return reply
        return m.tool(structured_output=False)(call)

    @tool
    def tuning_view(job:int) -> str:
        """Show local segment IDs, actual copper geometry and signed-leg path lengths for both orientations. Use IDs from this job only."""
        return review_tuning.view(w,job)

    @tool
    def tune_native(job:int,segment:int,add_mm:float,side:str,min_amp_mm:float,max_amp_mm:float,
                    spacing_mm:float,expectation:str,start:float=0.,end:float=1.,single_sided:bool=True) -> str:
        """Run native KiCad tuning patterns on one leg of an authorized differential pair. Source must be PASS. segment from tuning_view. add_mm requested extra length. side left/right is native initial side. min_amp_mm/max_amp_mm, spacing_mm and start/end fractions along the segment are up to you. Uses chamfered (straight) pattern with full readback, actual lengths may differ. Each attempt independent and reversible. Inspect paths before selecting."""
        return review_tuning.tune(w,job,segment,add_mm,side,min_amp_mm,max_amp_mm,spacing_mm,expectation,start,end,single_sided)

    @tool
    def schematic() -> str:
        """Read only this schematic. Text netlist and package geometry in mm, top left origin, +y down."""
        return index_source(w.source)

    @tool
    def place(proposal:dict,base:int=0,adjust_mm:float=0) -> str:
        """First proposal requires intent (your mechanical and electrical plan), size_mm:[w,h], layers:2 or 4, planes:[] or two inner net names, centers:{ref:[bbox_center_x_mm,y,CCW_degrees]} for ALL parts. Optional priority:[net],width_mm:0.20,clearance_mm:0.20,widths:{net:mm},via_mm:0.60,edge_side:{ref:left|right|top|bottom}. Min width/gap 0.20, via OD 0.50..1.20 drill 0.30, all parts top, rectangular outline, signal F/B, body envelope gap 0.35, edge 0.50, lateral ports face edge gap 0.50..1.50. 0/90/180/270. For a branch give base=ANY previous layout or route job and only changed fields, centers merges, other fields replace. adjust_mm (0..10) authorizes minimal collision corrections only for submitted centers, preserving angles. Read returned shifts. READY is geometry only. Inspect blocked_entries for pads with no legal start even on a bare layout."""
        if not base and not str(proposal.get("intent","")).strip():
            raise ValueError("First submit your own mechanical/electrical intent")
        return w.place(proposal,base,adjust_mm)

    @tool
    def route(layout:int,expectation:str,promote:list[str]|None=None,seconds:int=90,
              launch:int=-1,order:int=0,share:bool=True,attempt:int=0,trial:dict|None=None) -> str:
        """Real search from READY layout. promote is a priority set. seconds 5..200. launch -1 adaptive or single 0..10; order 0..3, share plane access, attempt 0..2. Strict default. ONLY with explicit run authorization, optional trial={reason:string,body_inset_mm:number,clock_vias_per_net:integer}. Inset shrinks the via exclusion rectangle inward on all sides (zero size removes it). Positive clock limit allows signal on both outer layers. Unspecified limits stay strict. Per-call only, independent strict readback always recorded."""
        return w.route(layout,expectation,promote,seconds,launch,order,share,attempt,trial)

    @tool
    def move_group(base:int,refs:list[str],pivot:str,expectation:str,dx_mm:float=0,dy_mm:float=0,
                   turn:int=0,tweaks:dict|None=None) -> str:
        """Branch from any job. Rotate refs about pivot member bbox center by CCW turn (0/90/180/270), translate (+Y down), then apply member tweaks {ref:[dx_mm,dy_mm,extra_CCW]} in board axes. Other parts fixed. Returns a layout for resume or route."""
        return w.move_group(base,refs,pivot,expectation,dx_mm,dy_mm,turn,tweaks)

    @tool
    def path_lengths(job:int,links:list[list[str]]) -> str:
        """Read physical routes. Each link is [from_ref.pin, to_ref.pin] on a single net. Add sections across components yourself. No stub, barrel or package delay. 1..32 links."""
        from .review_paths import measure
        return measure(w,job,links)

    @tool
    def retrospective(job:int) -> str:
        """Inspect a partial job, repeated open nets, traded failures, measured obstacle incidence, affected pins and positions across branches. Counts are observations, not prescriptions."""
        return review_branch.retrospective(w,job)

    @tool
    def rearrange(job:int,experiments:list[dict]) -> str:
        """Test 1..6 independent placement alternatives from the SAME copper job. Each is {expectation:string,groups:[{refs:[ref,...],pivot:member,dx_mm:0,dy_mm:0,turn:0,tweaks:{ref:[dx,dy,extra_CCW]}}]}. Disjoint groups move simultaneously; optional offsets in mm, +Y down, CCW 0/90/180/270, tweaks after rotation. Returns layout IDs, geometric errors, copper impact and nearest supply capacitor pad distances by marked value. Distances are not electrical signoff. YOU choose which to actually test with resume(job,layout=...). No automatic routing."""
        return review_branch.batch(w,job,experiments)

    @tool
    def plane_access(job:int,net:str) -> str:
        """Test direct escape independently on each non-plated pad of an open inner-plane net. Compare current vs bare placement for failed pads. Does not add copper. Timeout is unknown; shared access and mutual competition are not modeled."""
        return review_branch.plane_access(w,job,net)

    @tool
    def resume(job:int,expectation:str,release:list[str]|None=None,layout:int=0,promote:list[str]|None=None,
               seconds:int=90,attempt:int=0,trial:dict|None=None,preview:bool=False,negotiate:bool=False,reuse_planes:list[str]|None=None) -> str:
        """Continue partial_map or verified copper. release lists completed nets to rip up. layout is an optional READY layout for changed poses only. preview=true shows affected nets without routing. Moved pads, clearance hits, differential channels and local pour nets can widen release. Other traces/vias frozen. promote=[nets in desired priority order within search set], coupled pairs still atomic first. negotiate=true allows bounded exchanges only among unfrozen nets on dense boards, reverting failed trials, and bounded same-net paths to existing plane contacts. seconds 5..200, attempt 0..2. reuse_planes optionally lists plane nets in the search set for reusing intact pad-to-via branches from the nearest sealed direct ancestor with the same contract (starting with job). No plane net counts as complete until all pads succeed. If no usable branches, normal plane search applies. Repeat any authorized trial explicitly. Compare gains and losses."""
        return w.resume(job,expectation,release,layout,promote,seconds,attempt,trial,preview,negotiate,reuse_planes)

    @tool
    def inspect_layout(job:int,net:str="",refs:list[str]|None=None,pad:str="",zoom:int=1,layer:int=0) -> str:
        """ASCII geometry for your job, zoom 0 board..4 single pad. Focus refs or pad REF.PIN or net. 0 top, 1 bottom, 2 planned plane. Net includes exact copper coordinates. 1 mm=1e6 nm."""
        return w.observe(job,net,refs,pad,zoom,layer)

    @tool
    def evidence(job:int,topic:str,page:int=0) -> str:
        """Inspect 'failure' (blockers, chains), 'repair' (retained nets and release causes), 'pad_entry' (bare vs current copper, grid start faces and straight exit directions for the failed net), 'result', 'requests', 'layout', 'preflight', 'topology' (estimates), 'drc', 'metrics' (list available measurements), or any listed metric. JSON pages start at 0."""
        raw=canonical(w.evidence(job,topic))
        if len(raw)<9500:
            return w.evidence(job,topic)
        return dict(page=page,pages=(len(raw)+9499)//9500,fragment=raw[page*9500:(page+1)*9500])

    @tool
    def compare(first:int,second:int) -> str:
        """Compare two of your jobs. Actual placement, constraints, failures, and when available measured net changes."""
        return w.compare(first,second)

    @tool
    def review(job:int,observation:str,decision:str,other:int=0) -> str:
        """Record a concise finding citing physical evidence, prediction or outcome and your keep/revise/restore decision. other optional comparison job. To restore, use the old job as base or deliver its PASS route."""
        w.checked(job)
        return dict(recorded=job,other=other,changes=w.compare(other,job) if other else None,seconds_left=w.remaining())

    @tool
    def history() -> str:
        """Only your jobs. IDs are permanent. Branch from any job and choose any reviewed PASS route."""
        rows=[]
        for path in sorted(w.jobs.glob("*/result.json")):
            r=load(path)
            rows.append([r["job"],load(path.parent/"request.json")["parent"],r["layout"],r["status"],r.get("diagnostic",{}).get("net")])
        return dict(columns="job,parent,layout,status,failed_net",rows=rows,seconds_left=w.remaining())

    @tool
    def deliver(job:int,review:str) -> str:
        """Seal your chosen PASS or authorized CONDITIONAL route after actual copper inspection and review. State deviations, why it was kept and remaining uncertainties. This is final."""
        return w.deliver(job,review)

    return m


if __name__=="__main__":
    w=Workspace(sys.argv[1])
    if not (w.root/"start.json").exists():
        save(w.root/"start.json",{"time":time.time()})
    build(w).run(transport="stdio")
