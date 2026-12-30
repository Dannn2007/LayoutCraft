from unittest import TestCase
from copy import deepcopy
from layoutcraft import causal,circuits
from tests.test_circuits import parts,combine

def board(table):
    d=parts(table)
    for it in d["items"].values():
        it["pads"]=[dict(pin=k,x=0,y=0,bbox=[-1,-1,1,1]) for k in it["pins"]]
    d.update(causal=True,c={"planes":[]})
    return d

def tags(d):
    return [q["kind"] for q in circuits.inspect(d)["intents"]]

def gain():
    return board(dict(U8=[("GAIN","N"),("GAIN","M")],C9=[("","M"),("","N")]))

class Causal(TestCase):
    def test_gain_needs_same_cap(self):
        self.assertIn("gain",tags(gain()))
        d=board(dict(U8=[("GAIN","N"),("GAIN","M")],C9=[("","M"),("","0")],C2=[("","N"),("","0")]))
        self.assertNotIn("gain",tags(d))

    def test_charge_path_needs_complete_input(self):
        table=dict(U8=[("THRESH","T"),("TRIGGER","T"),("DISCH","F"),("GND","Z"),("VDD","P")],
             C8=[("","Z"),("","T")],R1=[("","F"),("","T")],R5=[("","P"),("","F")])
        self.assertIn("timing",tags(board(table)))
        for n in ("Z","T","other"):
            table["R5"][0]=("",n)
            self.assertNotIn("timing",tags(board(table)))

    def test_reset_switch_duplicate_does_not_pick_physical_pad(self):
        d=board(dict(U2=[("RESET/IO","A"),("VCC","B"),("GND","G")],R8=[("","A"),("","B")],SW7=[("","A"),("","G")]))
        d["items"]["SW7"]["pads"]*=2
        self.assertIn("reset",tags(d))
        self.assertNotIn("SW7.1",circuits.inspect(d)["intents"][0]["evidence"])

    def test_bind_fails_closed(self):
        q=dict(pads=["U8.1","C9.2"],mechanism="loop",prediction="test")
        self.assertEqual(causal.bind(gain(),[q]),[q])
        for bad in ([q,q],[dict(q,pads=["U8.2","C9.2"])],[dict(q,pads=["U8.1","U8.1"])],
                    [dict(q,pads=["X.1","U8.1"])],[dict(q,approve=True)]):
            with self.assertRaises(ValueError):causal.bind(gain(),bad)
        d=gain()
        d["items"]["C9"]["pads"]*=2
        with self.assertRaises(ValueError):causal.bind(d,[q])

    def test_no_dependent_ranking_or_text(self):
        d=gain()
        p=dict(poses={"U8":[0,0,0],"C9":[1000000,0,0]})
        before=causal.evidence(d,p,None)
        d.update(circuit_policy={"links":[]},intent={"strategy":"fake"},history=["A"])
        p.update(cost=-999)
        self.assertEqual(causal.evidence(d,p,None),before)
        self.assertTrue(causal.accept({"picks":["E1"]},before))
        self.assertEqual(causal.accept({"picks":[]},before),[])
        for bad in ({"picks":["X"]},{"picks":["E1","E1"]},{"picks":["E1"],"op":"approve"},{"claim":"ok"}):
            with self.assertRaises(ValueError):causal.accept(bad,before)

    def test_branch_and_via_confounding(self):
        def effect(a,b,v=0,n=2):return dict(links=[dict(pads=["a","b"],net="N",span_mm=a)],
                              whole_nets={"N":dict(trace_mm=b,vias=v,terminals=n,plane=False)})
        for after,expect in ((effect(3,8),"counterexample"),(effect(3,4),"consistent"),(effect(3,4,1),"confounded")):
            self.assertEqual(causal.compare(effect(4,6),after)[0]["test"],expect)
        self.assertEqual(causal.compare(effect(4,6,n=3),effect(2,3,n=3))[0]["test"],"confounded")

    def test_polarity_is_a_review_only(self):
        d=board(dict(U8=[("VDD","+5V"),("VSS","G")],C7=[("","G"),("","+5V")]))
        self.assertFalse(causal.concerns(d))
        d["items"]["C7"]["fp"]="Capacitor_THT:CP_Radial"
        before=deepcopy(d)
        self.assertEqual(causal.concerns(d)[0]["kind"],"polarity")
        self.assertEqual(d,before)

    def test_slashes_keep_sheet_root_and_detect_collision(self):
        from layoutcraft.project import single_sheet_aliases as enc
        self.assertEqual(enc(["/GND","/in/out","Net-(U-X/Y)","unconnected-(U-X/Y)","A/B"]),
             {"/in/out":"/in{slash}out","Net-(U-X/Y)":"Net-(U-X{slash}Y)",
              "unconnected-(U-X/Y)":"unconnected-(U-X{slash}Y)","A/B":"A{slash}B"})
        with self.assertRaises(ValueError):enc(["A/B","A{slash}B"])

    def test_double_review_matches_facts_not_indices(self):
        from layoutcraft.review_stability import mirrored,consensus,replay
        packet={"stage":"delivery","evidence":{"menu":causal.evidence(gain(),dict(poses={"U8":[0,0,0],"C9":[2000000,0,0]}),None)}}
        other=mirrored(packet)
        def pick(d,k):return causal.accept({"picks":[k]},d["evidence"]["menu"])
        first=pick(packet,"E1")
        self.assertEqual(consensus(packet,first,other,pick(other,"E1")),[])
        self.assertEqual(consensus(packet,first,other,pick(other,"E2")),first)
        self.assertEqual(consensus(packet,first,other,[]),[])
        with self.assertRaises(ValueError):consensus(packet,first,packet,first)
        with self.assertRaises(ValueError):replay(None,[{}])
