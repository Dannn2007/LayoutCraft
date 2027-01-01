import pcbnew as k,sys,json
from pathlib import Path
for name in sys.argv[1:]:
 d=Path(name)
 sys.path.insert(0,str(Path(__file__).resolve().parents[4]/'layoutcraft-rules'/'pcb_rules'))
 from extract import extract
 snap=extract(str(next(d.glob('*.kicad_pcb')).resolve()))
 (d/'board.json').write_text(json.dumps(snap))
 b=k.LoadBoard(str(next(d.glob('*.kicad_pcb')).resolve()))
 b.BuildConnectivity();k.ZONE_FILLER(b).Fill(b.Zones());b.BuildConnectivity()
 conn=b.GetConnectivity()
 pads=[p for fp in b.GetFootprints() for p in fp.Pads() if p.GetNumber() and p.GetNetname()]
 roots={}
 def ID(a):return a.m_Uuid.AsString()
 for p in pads+list(b.GetTracks()):
  n=p.GetNetname()
  if not n:continue
  if ID(p) in roots.get(n,{}):continue
  # get a component through copper, including refilled polygons
  block=set([ID(p)]+[ID(q) for q in conn.GetConnectedItems(p) if isinstance(q,(k.PAD,k.PCB_TRACK)) and q.GetNetname()==n])
  for t in block:roots.setdefault(n,{})[t]=min(block)
 (d/'islands.json').write_text(json.dumps(roots))
 print(name,[(n,len(set(c.values())))for n,c in roots.items() if len(set(c.values()))>1],flush=True)

