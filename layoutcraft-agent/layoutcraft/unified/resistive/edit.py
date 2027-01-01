import sys,shutil,json
from pathlib import Path
import pcbnew as k
dest=Path(sys.argv[1]);t=json.load(open(dest/'edit.json'));src=Path(t['source'])
shutil.copytree(src,dest,ignore=shutil.ignore_patterns('*.json','*.log','*.bin','*.txt','*.lck','*.kicad_prl'),dirs_exist_ok=True)
p=next(dest.glob('*.kicad_pcb')).resolve();b=k.LoadBoard(str(p));remove=set(t['remove'])
for a in list(b.GetTracks()):
 if a.m_Uuid.AsString() in remove:
  assert not a.IsLocked()
  remove.remove(a.m_Uuid.AsString());b.Remove(a)
assert not remove
for row in t['add']:
 a=k.PCB_TRACK(b)
 for setter,key in [(a.SetStart,'a'),(a.SetEnd,'b')]:setter(k.VECTOR2I(*row[key]))
 a.SetWidth(row['width']);a.SetLayer(k.F_Cu if row['layer']=='F.Cu' else k.B_Cu)
 a.SetNet(b.FindNet(row['net']));b.Add(a)
for item in t.get('vias',[]):
 a=k.PCB_VIA(b);a.SetPosition(k.VECTOR2I(*item['at']));a.SetDrill(item['drill']);a.SetWidth(item['width']);a.SetViaType(k.VIATYPE_THROUGH);a.SetLayerPair(k.F_Cu,k.B_Cu);a.SetNet(b.FindNet(item['net']));b.Add(a)
b.BuildConnectivity();k.ZONE_FILLER(b).Fill(b.Zones());b.BuildConnectivity()
assert k.SaveBoard(str(p),b)


shutil.copyfile(src/p.with_suffix('.kicad_pro').name,p.with_suffix('.kicad_pro'))
