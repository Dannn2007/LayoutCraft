"""Safety regressions for the opt-in two-layer kernel, no historical PCB required."""
import itertools
from pathlib import Path
import unittest
import tempfile
import subprocess
from layoutcraft.unified.acceptance import judge, complete, lost_pairs
from layoutcraft.unified.boundary import witnesses

ROOT=Path(__file__).resolve().parents[1]


def rect(x,y,w,h):
    return [[[[x,y],[x+w,y],[x+w,y+h],[x,y+h]]]]


def enclosure():
    pads=[("ground","chip.9",rect(-.5,-.5,1,1)), ("ground","outside",rect(8.,8.,1,1))]
    for k,(x,y,w,h) in enumerate([(-2,-2,4,.25),(-2,1.75,4,.25),(-2,-1.7,.25,3.4),(1.75,-1.7,.25,3.4)]):
        pads.append(("wire",str(k),rect(x,y,w,h)))
    return dict(body=dict(center=[0,0],angle=0,size=[6,6]),inner_pads=pads,
        items=[['pad',0,*row] for row in pads],
        groups={'ground': {'chip.9':[['chip.9']],'outside':[['outside']]},"wire":{}})


class Guard(unittest.TestCase):
    def test_isolated_and_open(self):
        g=enclosure()
        self.assertEqual([p['pad'] for p in witnesses(g,.13)],['chip.9'])
        g["inner_pads"].pop()
        self.assertEqual(witnesses(g,.13),[])

    def test_hole_or_external_via_opportunity(self):
        g=enclosure()
        g['items'].append(['hole',-1,'ground','',rect(1.,0,.2,.2)])
        self.assertFalse(witnesses(g,.13))
        g=enclosure();g['body']['size']=[2,2]
        self.assertFalse(witnesses(g,.13))

    def test_physical_checks(self):
        a={'G':{'1':['1','2'],'2':['1','2']}}
        b={'G':{'1':['1'],'2':['2']}}
        self.assertEqual(lost_pairs(a,b),1)
        self.assertEqual(lost_pairs(b,a),0)
        self.assertFalse(complete(dict(multi=48,connected=47,opens=1,missing={'GND':1})))
        self.assertFalse(complete(dict(multi=48,connected=48,opens=1,missing={})))

    def test_reject_violation_even_if_all_connected(self):
        s=dict(connected=5,missing={},opens=0,length_mm=25,vias=2,added_errors=0,
               added_warnings=0,lost_pairs=0,body_vias=[],top_only_breaks=0,same_fixed=True)
        phase={'A':{'R020':2,'R025':2}}
        def veto(**kwargs):
            return judge(dict(s,**kwargs),phase,phase,['OUTA'],0)[1]
        self.assertFalse(veto())
        for flag in ['added_errors','added_warnings','lost_pairs','body_vias','top_only_breaks']:
            self.assertIn(flag,veto(**{flag:1}))
        self.assertTrue(veto(same_fixed=False))
        self.assertTrue(veto(missing={'OUTA':1}))
        self.assertTrue(judge(s,phase,phase,['OUTA'],1)[1])

    def test_support_updates_and_backtrack(self):
        # Real compiled proof index, mock resources. Compare all budgeted masks
        # before and after changing the last blocker at a site and rolling back.
        src=r"""
#include "data.hpp"
#include "detect.hpp"
#include "replay.hpp"
#include "memory.hpp"
int main(){
 goal=1;released=bit(2);locked=bit(7);
 owner={bit(2)|bit(3)|bit(4),bit(4)|bit(5),bit(5)|bit(7)};
 slices::Certificate c;c.kind="slice";c.guard={0,1,2};
 folder=".";memoryIndex.save(c);
 auto check=[](){
  for(Bits x=0;x<128;x+=4)if(pop(x)<=3){
   bool expect=true;
   for(auto r:owner)if(!(r&~(bit(1)|bit(2)|x)))expect=false;
   assert((memoryIndex.lookup(1,x)==0)==expect);
   assert(memoryIndex.lookup(8,x)==-1);
  }
 };
 check();Bits old=owner[0];
 for(Bits after:{bit(2)|bit(4),bit(2),bit(2)|bit(6),old}){
  memoryIndex.changed(0,owner[0],after);owner[0]=after;check();
 }
}
"""
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["clang++","-std=c++17","-I",ROOT/"layoutcraft/unified/native",
                "-x","c++","-","-o","test"],input=src,text=True,check=True,cwd=d)
            subprocess.run(["./test"],cwd=d,check=True)


if __name__=='__main__':unittest.main()
