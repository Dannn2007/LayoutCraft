"""Synthetic fixtures do not depend on the development board or a live model."""
import copy,unittest
from layoutcraft import objectives as obj,compact
from layoutcraft.project import MM

def synthetic():
    items={}
    nets={}
    def put(r,fp,pins):
        items[r]=dict(fp=fp,pins={k:v[0] for k,v in pins.items()},functions={k:v[1] for k,v in pins.items()})
        for pin,(net,f) in pins.items():nets.setdefault(net,[]).append([r,pin])
    put("CTRL","IC",{"1":("C","D+"),"2":("D","D-"),"3":("Q","XTAL2/PB7"),"4":("P","AOUT1"),
                     "5":("S","ISENB"),"6":("VCC","V3P3OUT")})
    put("PORT","Connector",{"1":("A","D+"),"2":("B","D-")})
    for r,a,b in (("RP","A","C"),("RN","B","D")):put(r,"Resistor_SMD:R",{"1":(a,""),"2":(b,"")})
    put("REG","IC",{"1":("VCC","VO"),"2":("GND","GND")})
    put("OTHER","Test",{"1":("Q",""),"2":("S",""),"3":("GND",""),"4":("P","")})
    return obj.identify(dict(items=items,nets=nets))

def rect(x,y,w,h):
    return [[[[x*MM,y*MM],[(x+w)*MM,y*MM],[(x+w)*MM,(y+h)*MM],[x*MM,(y+h)*MM]]]]

def board():
    def trace(n,x,y,width=.2):
        return dict(net=n,layer="F.Cu",arc=False,a=[0,y*MM],b=[x*MM,y*MM],length=x*MM,width=int(width*MM))
    return dict(layers=["F.Cu","B.Cu","In1.Cu","In2.Cu"],outline=rect(0,0,10,10),
                tracks=[trace("A",4,1),trace("C",6,1),trace("B",5,1.7),trace("D",6,1.7),trace("P",10,4,.5)],
                vias=[dict(net="P")],planes=[dict(net="GND",layer="In1.Cu",polygons=rect(0,0,3,10))])

class JointTests(unittest.TestCase):
    def test_pin_evidence_and_series_resistors(self):
        m=synthetic()
        self.assertEqual(m["pairs"],[{"+":["A","C"],"-":["B","D"]}])
        self.assertEqual(m["groups"]["sense"],["S"])
        self.assertEqual(m["groups"]["phase"],["P"])
        self.assertEqual(m["groups"]["clock"],["Q"])
        self.assertEqual(m["review"][0]["pads"],["CTRL.6","REG.1"])

    def test_stack_order_and_partial_reference(self):
        b=board()
        m=obj.measure(synthetic(),b)
        self.assertEqual(m["reference"]["diff"]["uncovered_mm"],9)
        self.assertEqual(m["pairs"][0]["skew_mm"],1)
        self.assertEqual(m["groups"]["phase"]["squares"],20)
        self.assertEqual(m["total"]["vias"],1)
        b["planes"][0]["layer"]="In2.Cu"
        self.assertEqual(obj.measure(synthetic(),b)["reference"]["diff"]["covered_pct"],0)
        b["planes"]=[]
        self.assertEqual(obj.measure(synthetic(),b)["reference"]["clock"]["covered_pct"],None)

    def test_clearance_and_no_shrink(self):
        pol=dict(track_edge=0,pad_gap=200000,track_gap=200000,pair_gaps={})
        d=dict(items={},joint=synthetic(),policy={"P":pol,"X":pol},c=dict(keepouts=[]))
        wire=dict(vias=[],routing={},tracks=[["P",0,[MM,MM],[5*MM,MM],200000],["X",0,[MM,1500000],[5*MM,1500000],200000]])
        obj.widen(d,dict(poses={},size=[10*MM,10*MM]),wire)
        self.assertTrue(200000<wire["tracks"][0][4]<400000)
        self.assertEqual(wire["tracks"][1][4],200000)

    def test_rejected_and_dominated_layouts_cannot_win(self):
        m=obj.measure(synthetic(),board())
        other=copy.deepcopy(m)
        other["total"]["vias"]+=4
        rows=[dict(id="unsafe",status="FAIL"),dict(id="long",status="PASS",metrics=other),
              dict(id="best",status="PASS",metrics=m)]
        self.assertIsNone(obj.rank(rows[:1]))
        self.assertEqual(obj.rank(rows)["id"],"best")
        self.assertFalse(rows[1]["pareto"])
        self.assertEqual(obj.rank(rows[::-1])["id"],"best")
        self.assertEqual(obj.rank(rows)["loss"],0)

    def test_clearance_rectangles(self):
        for a,b,x,y in compact.subtract([(0,0,20,20)],[6,6,14,14],1):
            self.assertTrue(a>=15 or b>=15 or x<=5 or y<=5)

    def test_feedback_tracks_actual_detours(self):
        m=obj.measure(synthetic(),board())
        est=dict(phase=10,clock=8,diff=12,analog=4,skew=1,supply=10,sense=5,total=50,area=100)
        a=dict(id="a",estimate=dict(est,clock=4),search=dict(style=0))
        b=dict(id="b",estimate=dict(est,diff=6),search=dict(style=1))
        best=dict(id="incumbent",metrics=m,estimate=est,attempt=2,status="PASS")
        self.assertEqual(obj.next_layout([a,b],best,best)[0]["id"],"b")
        m["groups"]["clock"]["mm"]=38
        self.assertEqual(obj.next_layout([a,b],best,best)[0]["id"],"a")

