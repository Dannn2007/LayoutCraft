import unittest
from layoutcraft import review_native_tools as t
from layoutcraft import terminal_access as terminal


class NativeToolTest(unittest.TestCase):
    def test_path_array_preserves_tools_and_modules(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from layoutcraft.project import save
        from layoutcraft.review_native_intent import read_intent
        with TemporaryDirectory() as work:
            p=Path(work)/"intent.json"
            plan=dict(parts={},pins={},modules={},checks={"profile":"motor"},
                      paths=[dict(name="power"),dict(name="power"),{}])
            save(p,plan)
            load=lambda:read_intent(p.parent,dict(status="EXPORTED",parts={}),{"status":"HYPOTHESES_ONLY"})
            v=load()
            self.assertEqual(list(v["plan"]["paths"]),["power","power_","P03"])
            self.assertIn("DUPLICATE_PATH power",v["gaps"])
            save(p,dict(plan,paths="bad"))
            v=load()
            self.assertIn("EXPECTED_OBJECT paths",v["gaps"])
            self.assertEqual(v["plan"]["checks"]["profile"],"motor")

    def test_no_target_or_no_copper(self):
        for values,status in [({"open":0},"NO_OPEN"),({"open":1,"tracks":0},"NO_FIRST_PASS"),
                              ({"open":1,"tracks":2,"layers":[1,2,3,4]},"UNSUPPORTED_STACK")]:
            self.assertEqual(t.repair(None,None,values,{},0)["status"],status)

    def test_match_open_and_branched(self):
        row=dict(pin_contacts={p:[dict(net=n)] for n,ends in zip("+-",["ab","cd"]) for p in ends},
                 tracks_by_net={"+":dict(mm=3),"-":dict(mm=1)},open_nets=[],simple_nets=["+","-"])
        case=dict(legs=[["a","b"],["c","d"]],limit_mm=.3,basis="endpoint spec")
        self.assertEqual(t.match(row,case)["status"],"ABOVE")
        for key,val in [("open_nets",["+"]),("simple_nets",["-"])]:
            self.assertEqual(t.attempt(t.match,dict(row,**{key:val}),case)["status"],"UNVERIFIED")

    def test_access(self):
        def box(x,y,a,b):return [[[[x,y],[x,b],[a,b],[a,y],[x,y]]]]
        fp=next(k for k in terminal.PROFILES if "Phoenix" in k)
        jack=dict(ref="J1",fp=fp,layer="F.Cu",at=[0,0],angle=0,polygons=box(-10,-10,10,10))
        blocker=dict(ref="U1",fp="QFN",layer="F.Cu",polygons=box(0,25,8,35))
        board=dict(outline=box(-50,-50,50,50),parts=[jack,blocker],
                   pads=[dict(ref="J1",pin=str(i+1),at=[i*5080000,0]) for i in range(2)])
        self.assertEqual(t.fabrication(board)["J1"]["blockers"],["U1"])
        blocker["layer"]="B.Cu"
        self.assertEqual(t.fabrication(board)["J1"]["blockers"],[])
        jack["fp"]="TerminalBlock:unknown"
        self.assertEqual(t.fabrication(board)["J1"]["status"],"UNVERIFIED")

    def test_basis_does_not_verify_itself(self):
        path=dict(poses={},forward=[dict(pins=["a","b"],mm_mohm={"a~b":[4.,.1]})],returns=[])
        doc=dict(plan=dict(paths=dict(loop=dict(basis="datasheet p.1",limits_mm=[3.]))))
        item=t.path_checks(doc,dict(paths=dict(loop=path)))["loop"]
        self.assertFalse(item["basis_verified"])
        self.assertEqual(item["checks"][0]["state"],"ABOVE")
