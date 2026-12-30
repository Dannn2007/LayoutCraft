from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import json
import subprocess
import tempfile

from layoutcraft import review_blind as blind,review_intent as intent,review_circuit as circuit
from layoutcraft import review_terminals as terminals,review_change as change,review_run
from layoutcraft import spice_copper as copper
from layoutcraft.review_session import Workspace,load



def fixture():
    data=dict(items={},nets={})
    for ref,rows in [("A", [("Vin","V"),("PGND","G"),("GND","G"),("FB2","G"),("SW","S")]),
                     ("C8",[("","V"),("","G")]),("L9",[("","S"),("","N")])]:
        it=dict(functions={},pins={},pads=[],value="1u")
        for i,(name,n) in enumerate(rows,1):
            k=str(i)
            it["functions"][k]=name+"_"+k
            it["pins"][k]=n
            it["pads"].append(dict(pin=k))
            data["nets"].setdefault(n,[]).append([ref,k])
        data["items"][ref]=it
    data["items"]["A"]["pads"].extend([dict(pin="2"),dict(pin="2",paste_only=True)])
    return data


class Contacts(TestCase):
    def test_contacts(self):
        d=fixture()
        self.assertEqual(intent.pin(d,"A.2"),"G")
        self.assertEqual(terminals.topology(d)["A.2"]["contacts"],2)
        self.assertEqual(list(terminals.associations(d)),[[["A.1","C8.1"],["A.2","C8.2"]],[["A.5","L9.1"]]])
        self.assertEqual(terminals.pad_lengths({"a":[(0,0),(0,3000000)],"b":[(0,1000000)]},"a","b"),[1.,2.])

    def test_port(self):
        d=fixture()
        cfg=dict(supply="A.1",return_pin="A.2",capacitor="C8",voltage_v=3,step_ma=10,rise_ns=5)
        cases=copper.normalize(d,[cfg],physical=True)
        self.assertEqual([c["contacts"] for c in cases],[{"A.2":[0,2]},{"A.2":[1,2]}])
        for k in ["A.3","A.4"]:
            with self.assertRaises(ValueError):
                copper.normalize(d,[dict(cfg,return_pin=k)],physical=True)
            with self.assertRaises(ValueError):
                terminals.check_links(d,[["A.1","C8.1"],["C8.2",k]])
        terminals.check_links(d,[["A.4","C8.2"]])

    def test_split_across_caps_is_not_a_closed_loop(self):
        d=fixture()
        d["items"]["C9"]=d["items"]["C8"]
        d["nets"]["V"].append(["C9","1"])
        d["nets"]["G"].append(["C9","2"])
        relations={"f":{"links":[["A.1","C8.1"]]},"r":{"links":[["C9.2","A.2"]]}}
        rows=terminals.loop_coverage(d,relations)
        self.assertEqual([r["coverage"] for r in rows],["RETURN_NOT_DECLARED","SUPPLY_NOT_DECLARED"])
        relations["r"]["links"][0][0]="C8.2"
        self.assertEqual(terminals.loop_coverage(d,relations)[0]["coverage"],"BOTH_DECLARED")

    def test_worst_contact(self):
        old=dict(links=[["a","b"]],copper_mm=2,copper_legs=[2],copper_worst_mm=3)
        new=dict(old,copper_mm=1,copper_legs=[1],copper_worst_mm=4)
        diff=circuit.compare_rows({"q":old},{"q":new},"copper_mm")["q"]
        self.assertIn("worst_contact",diff["longer_legs"])

    def test_budget(self):
        w=SimpleNamespace(manifest={"phase6":{"model":"fake","host":"claude"}},remaining=lambda:900)
        with patch.object(review_run,"provider",return_value=("url","fake","dummy")),patch.object(
                    subprocess,"run",side_effect=subprocess.TimeoutExpired("dummy",42)) as call:
            with self.assertRaises(TimeoutError):
                blind.independent_call(w,{})
            self.assertLessEqual(call.call_args.kwargs["timeout"],42)
            self.assertEqual(json.loads(call.call_args.kwargs["env"]["CLAUDE_CODE_EXTRA_BODY"])["thinking"]["type"],"disabled")

    def test_no_failure_as_approval_or_repeating(self):
        history=[]
        w=SimpleNamespace(root=Path("."),event=lambda a,r:history.append(dict(action=a,record=r)))
        with patch.object(intent,"events",return_value=history),patch.object(intent,"assessed",return_value={"job":1}),patch.object(
                blind,"packet",return_value={"parts":{}}),patch.object(blind,"independent_call",side_effect=TimeoutError) as call:
            for i in range(2):
                with self.assertRaises(TimeoutError):
                    blind.blind(w,1)
            with self.assertRaisesRegex(ValueError,"retry limit"):
                blind.blind(w,1)
            self.assertEqual(call.call_count,2)
            with self.assertRaises(ValueError):
                blind.verify(w,1)

    def test_real_change(self):
        a=dict(attempt=0,seconds=30,expectation="foo")
        sig=lambda x:change.experiment("resume",5,x)
        self.assertEqual(sig(a),sig(dict(a,seconds=60,expectation="bar")))
        self.assertNotEqual(sig(a),sig(dict(a,attempt=1)))
