"""Local single-leg tuning with KiCad PCB Editor's own PNS tuning pattern generator.

The agent supplies the segment, window, target and tuning parameters. Python only
describes that straight baseline. KiCad alone produces the replacement copper.
"""
from __future__ import annotations
from collections import Counter
from decimal import Decimal
import json,math,re,shutil,subprocess,sys,uuid
from pathlib import Path
from shapely import LineString,union_all
from .review_session import load,sha,save,bridge,execute,CLI,MM,verify
from . import review_branch,review_paths

OBSERVE=("schematic","history","evidence","compare","review","inspect_layout","path_lengths","deliver")
TOOLS=OBSERVE+("tuning_view","tune_native")
OFFSET=90*MM
SEG=re.compile(r'(?ms)^\t\(segment\n.*?^\t\)')
GEN=re.compile(r'(?ms)^\t\(generated\n.*?^\t\)')
def field(s,k):
    m=re.search(r'\('+re.escape(k)+r'\s+("(?:[^"\\]|\\.)*"|[^()]+?)\)',s)
    if not m:raise ValueError("Missing field "+k)
    return m[1].strip()
def iu(v):return int(Decimal(v)*MM)
def mm(v):return f"{v/MM:.6f}"
def coord(q):return ' '.join(mm(k+OFFSET) for k in q)
def parse(s):
    def pt(k):return [iu(v)-OFFSET for v in field(s,k).split()]
    return [json.loads(field(s,'net')),{"F.Cu":0,"B.Cu":1}[json.loads(field(s,"layer"))],
            pt('start'),pt('end'),iu(field(s,'width'))]
def distance(tracks,net):
    return sum(math.dist(t[2],t[3]) for t in tracks if t[0]==net)/MM
def point(a,b,t):
    dx,dy=b[0]-a[0],b[1]-a[1]
    g=math.gcd(dx,dy)
    if not g:raise ValueError("Empty segment")
    step=round(t*g)
    return [a[0]+dx//g*step,a[1]+dy//g*step]

def window(row,params):
    n,z,a,b,width=row
    for name in ("add_mm","start","end","min_amp_mm","max_amp_mm","spacing_mm"):
        value=params[name]
        if type(value) not in (int,float) or not math.isfinite(value):raise ValueError("Nonfinite setting")
    if not 0<=params["start"]<params["end"]<=1:raise ValueError("Specify fractional window in [0,1]")
    if not (0<params["add_mm"]<=100 and .01<=params["min_amp_mm"]<=params["max_amp_mm"]<=30
            and .02<=params["spacing_mm"]<=30 and params["side"] in ("left","right")
            and type(params["single_sided"]) is bool):
        raise ValueError("Invalid pattern settings")
    x,y=point(a,b,params["start"]),point(a,b,params["end"])
    if x==y:raise ValueError("Empty window on integer grid")
    return [n,z,x,y,width]

def prepare(text,row,params,target,uid):
    found=[m for m in SEG.finditer(text) if parse(m[0])==row]
    if len(found)!=1:raise ValueError("Need exactly one straight KiCad segment")
    m=found[0]
    original=m[0]
    owner=json.loads(field(original,'uuid'))
    if any(owner in part[0] for part in GEN.finditer(text)):
        raise ValueError("Existing pattern member. Return to its parent to change it.")
    n,z,x,y,width=window(row,params)
    layer=field(original,'layer')
    if '(locked yes)' in original:raise ValueError("Locked track")
    def stroke(a,b,ident):
        return ('\t(segment\n\t\t(start '+coord(a)+')\n\t\t(end '+coord(b)+')\n'
                +'\t\t(width '+mm(width)+')\n\t\t(layer '+layer+')\n\t\t(net '+json.dumps(n)+')\n'
                +'\t\t(uuid "'+ident+'")\n\t)')
    parts=[stroke(x,y,owner)]
    if row[2]!=x:parts.insert(0,stroke(row[2],x,str(uuid.uuid5(uid,'pre'))))
    if row[3]!=y:parts.append(stroke(y,row[3],str(uuid.uuid5(uid,'post'))))
    text=text[:m.start()]+'\n'.join(parts)+text[m.end():]
    block=f"""\t(generated
        (uuid "{uid}") (type tuning_pattern) (name "Tuning Pattern") (layer {layer})
        (base_line (pts (xy {coord(x)}) (xy {coord(y)})))
        (origin (xy {coord(x)})) (end (xy {coord(y)}))
        (corner_radius_percent 80) (initial_side "{params['side']}") (is_time_domain no)
        (last_status "too_short") (last_netname {json.dumps(n)}) (last_track_width {mm(width)})
        (last_diff_pair_gap 0) (last_tuning_length 0)
        (max_amplitude {params['max_amp_mm']:.6f}) (min_amplitude {params['min_amp_mm']:.6f})
        (min_spacing {params['spacing_mm']:.6f}) (single_sided {'yes' if params['single_sided'] else 'no'})
        (override_custom_rules yes) (rounded no) (target_delay 0) (target_skew 0)
        (target_length {target:.6f}) (target_length_min {target-.002:.6f}) (target_length_max {target+.002:.6f})
        (tuning_mode "single") (members "{owner}")
\t)"""
    return text.rstrip()[:-1]+block+'\n)\n'

def signed_paths(w,j):
    out={}
    for name,legs in w.manifest["tuning"]["paths"].items():
        paths={}
        for label,links in legs.items():
            lengths=[r['projected_mm'] for r in review_paths.measure(w,j,links)['rows']]
            if None in lengths:raise ValueError("Missing path on "+name+' '+label)
            paths[label]=round(sum(lengths),6)
        paths['absolute_mm']=round(abs(paths["minus"]-paths["plus"]),6)
        out[name]=paths
    return out

def view(w,job):
    review_branch.rooted(w,job)
    f,r,d,p=w.state(job)
    if r["status"]!="PASS":raise ValueError("Inspect a strict PASS checkpoint")
    nets=w.manifest["tuning"]["nets"]
    rows=load(f/"measured.json")["tracks"]
    segments=[[i,n,z,*[round(x/MM,6) for x in a+b],round(width/MM,6)] for i,(n,z,a,b,width) in enumerate(rows) if n in nets]
    return dict(job=job,paths=signed_paths(w,job),columns="segment,net,layer(0 front 1 back),x1,y1,x2,y2,width mm. IDs local to job.",
                segments=segments,seconds_left=w.remaining())

def scope(before,after,row,params,*,pending=False):
    for k in set(before)|set(after):
        if k=="zones" and pending and [q[:2] for q in before[k]]==[q[:2] for q in after[k]]:continue
        if k!="tracks" and before.get(k)!=after.get(k):raise ValueError("Non-local change to "+k)
    n,z,x,y,width=window(row,params)
    def other(q):
        return Counter((k,l,tuple(a),tuple(b),h) for k,l,a,b,h in q['tracks'] if (k,l,h)!=(n,z,width))
    if other(before)!=other(after):raise ValueError("Changed a different net, layer or conductor width")
    def trace(q):
        return union_all([LineString([a,b]) for k,l,a,b,h in q['tracks'] if (k,l,h)==(n,z,width)])
    old,new=trace(before),trace(after)
    allowed=LineString([x,y])
    # Maximum one nanometre rounding at a diagonal junction.
    if old.difference(new).difference(allowed.buffer(1)).length>1:raise ValueError("Removed copper outside requested span")
    if new.difference(old).difference(allowed.buffer(params["max_amp_mm"]*MM+2)).length>1:
        raise ValueError("Meander exceeds its window")
    delta=distance(after['tracks'],n)-distance(before['tracks'],n)
    return dict(net=n,layer=z,start_nm=x,end_nm=y,add_mm=round(delta,6),other_objects_equal=True)

def safe_detail(error):
    # Never return a Python traceback, argv or a local workspace path over MCP.
    if isinstance(error,subprocess.TimeoutExpired):return "Native editor process timed out"
    if isinstance(error,OSError) and not isinstance(error,TimeoutError):return "Local file or editor operation failed"
    lines=str(error).strip().splitlines()
    line=lines[-1] if lines else type(error).__name__
    if any(path in line for path in ("/Users/","/private/","/var/","/tmp/",str(Path(__file__).resolve().parents[1]))):
        return type(error).__name__+": local operation failed"
    return line[:180]

def native(src,folder,row,params,before):
    text=src.read_text()
    uid=uuid.uuid4()
    goal=params["add_mm"]
    target=distance(before["tracks"],row[0])+goal
    attempts=[]
    for i in range(2):
        temp=folder/("editor-"+str(i))
        temp.mkdir()
        scratch=temp/"lc_native.kicad_pcb"
        scratch.write_text(prepare(text,row,params,target,uid))
        shutil.copyfile(scratch,temp/'before.kicad_pcb')
        result=subprocess.run([sys.executable,'-B',str(Path(__file__).with_name("review_kicad_editor.py")),str(scratch)],
                capture_output=True,text=True,timeout=55)
        if result.returncode:raise RuntimeError("Native editor: "+safe_detail(RuntimeError(result.stderr)))
        if sha(scratch)!=load(temp/'native-action.json')['output_sha256']:raise ValueError("Editor output changed")
        gen=next((m[0] for m in GEN.finditer(scratch.read_text()) if str(uid) in m[0]),None)
        if not gen:raise ValueError("No editable KiCad tuning pattern generated")
        read=bridge('read',file=str(scratch))
        local=scope(before,read,row,params,pending=True)
        actual=float(field(gen,'last_tuning_length'))
        attempts.append(dict(**local,native_length=actual,native_target=target,status=field(gen,'last_status')))
        save(temp/"probe.json",attempts[-1])
        # KiCad references its own unbranched path. Infer its length offset from
        # the measured result, never alter the agent's chosen delta or window.
        adjusted=actual-local['add_mm']+goal
        if abs(local["add_mm"]-goal)<.01 or abs(target-adjusted)<.01 or adjusted<=0:break
        target=adjusted
    if local['add_mm']<=0:raise ValueError("No positive length added by KiCad in the selected window")
    return scratch,attempts


def tune(w,job,segment,add_mm,side,min_amp_mm,max_amp_mm,spacing_mm,expectation,start=0.,end=1.,single_sided=True):
    if not w.manifest.get("tuning") or w.manifest.get("allow_project_trial"):raise ValueError("Strict local tuning only")
    if not expectation.strip():raise ValueError("State predicted effects first")
    review_branch.rooted(w,job)
    src,r,d,p=w.state(job)
    if r["status"]!="PASS" or r.get("trial"):raise ValueError("Start from a strict PASS")
    source=src/r["variant"]/w.sch.with_suffix('.kicad_pcb').name
    if sha(source)!=r["board_sha256"]:raise ValueError("Changed source")
    before=load(src/r["variant"]/"readback.json")
    tracks=load(src/'measured.json')['tracks']
    if type(segment)!=int or not 0<=segment<len(tracks):raise ValueError("Bad segment ID")
    row=tracks[segment]
    if row[0] not in w.manifest["tuning"]["nets"]:raise ValueError("Net outside tuning scope")
    params=dict(segment=segment,add_mm=add_mm,side=side,min_amp_mm=min_amp_mm,max_amp_mm=max_amp_mm,
                spacing_mm=spacing_mm,expectation=expectation,start=start,end=end,single_sided=single_sided)
    window(row,params)
    _,folder=w.new("tune",job,params)
    common=dict(layout=r["layout"],parent=job,segment=segment,net=row[0])
    try:
        scratch,steps=native(source,folder,row,params,before)
        out=folder/"native"
        out.mkdir()
        file=out/source.name
        shutil.copyfile(scratch,file)
        shutil.copyfile(w.sch,out/w.sch.name)
        execute([CLI,"pcb","drc","--refill-zones","--save-board","--format","json","-o",str(out/"fill.json"),str(file)])
        after=bridge("read",file=str(file))
        receipt=scope(before,after,row,params)
        if receipt["add_mm"]<=0 or not GEN.search(file.read_text()):raise ValueError("Missing native edit after refill")
        wire=load(src/"raw.json")
        wire["tracks"]=after["tracks"]
        save(folder/"raw.json",wire)
        save(out/"snapshot.json",dict(candidate=p,copper=wire))
        save(folder/"measured.json",dict(tracks=wire["tracks"],vias=wire["vias"]))
        save(folder/"scope.json",dict(before=sha(source),after=sha(file),native=steps,receipt=receipt))
        v=verify.verify(out/w.sch.name,file,d,p,wire,out)
        if sha(source)!=r["board_sha256"] or sha(file)!=v["board_sha256"]:raise ValueError("Board changed")
        common.update(variant="native",native=steps,actual_add_mm=receipt["add_mm"],strict_mcu=v["rules"].get("mcu",{}),
                      issues=[q["id"] for q in v["rules"]["issues"] if q["blocking"]],
                      **{k:v[k] for k in ("status","board_sha256","failures","unconnected","drc_errors","warnings","parity","vias","copper_mm")})
    except Exception as exc:
        common.update(status="BLOCKED",detail=safe_detail(exc))
    result=w.commit(folder,common)
    if result["status"]=="PASS":
        result=dict(result,paths=signed_paths(w,result["job"]))
    return result

