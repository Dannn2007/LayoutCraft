// No terminal IDs, board coordinates, net names or component labels are used as hints.
#include "slice.hpp"
#include "force.hpp"
#include "planes.hpp"
int maxnodes=31,maxdepth=9,visits=0,probes=0,parities=0,capfail=0,splits=0;
ostream* trace=&cerr;
string stopreason;
bool fail(string why){stopreason=why;*trace<<"exclude "<<why<<"\n";return true;}
void canonical(vector<Demand>& a){
 sort(a.begin(),a.end(),[](auto& x,auto& y){
  if(x.p.size()!=y.p.size())return x.p.size()<y.p.size();
  return tie(x.i,x.p)<tie(y.i,y.p);
 });
 a.erase(unique(a.begin(),a.end(),[](auto& x,auto& y){return x.i==y.i&&x.p==y.p;}),a.end());
}
// A necessary multilateral test: mutually compatible representatives of via cuts.
// Work limits may only weaken the test.
bool emptyJoin(const vector<Demand>& d){
 vector<pair<int,int>> chosen;int steps=0;
 auto solution=[&](auto&& self,int g)->bool{
  if(g==int(d.size())||g==14)return true;
  auto& z=d[g];
  for(int p:z.p){
   if(++steps>16000)return true;
   bool ok=true;
   for(auto [i,q]:chosen)if(!compatible(i,q,z.i,p)){ok=false;break;}
   if(!ok)continue;
   chosen.emplace_back(z.i,p);
   if(self(self,g+1))return true;
   chosen.pop_back();
  }
  return false;
 };
 return !solution(solution,0);
}
// Remove p if every possible representative of a mandatory group conflicts with p.
int shrink(Mask& ban,const VI& ids,const vector<Demand>& d){
 int change=0;
 for(auto& g:d){
  int i=g.i;assert(!g.p.empty());
  int x1=0,x2=W-1,y1=0,y2=H-1;
  for(int u:g.p){x1=max(x1,u%W-16);x2=min(x2,u%W+16);y1=max(y1,u/W-16);y2=min(y2,u/W+16);}
  for(int y=y1;y<=y2;y++)for(int x=x1;x<=x2;x++){
   int v=x+y*W,mx=0;
   for(int u:g.p){mx=max(mx,ds(v,u));if(mx>256)break;}
   if(mx>256)continue;
   for(int j:ids){
    auto block=[&](int a){if(!(ban[a]&bit(j))&&allowed(j,a)){ban[a]|=bit(j);change++;}};
    if(i==j){
     if(mx<256&&!binary_search(g.p.begin(),g.p.end(),v))block(NN+v);
    }else{
     block(NN+v);
     if(mx<=122){block(v);block(v+N);}
    }
   }
  }
 }
 return change;
}
bool valid(int i,int p,const Mask& b){
 for(int t:{p,p+N,p+NN})if((b[t]&bit(i))||!allowed(i,t))return false;
 return true;
}
int choose(const vector<Demand>& d){
 double best=0;int idx=-1;
 for(int i=0;i<int(d.size());i++){
  auto& a=d[i];if(a.p.size()<2)continue;
  bool redundant=false;
  for(int j=0;j<i;j++)if(d[j].i==a.i&&includes(a.p.begin(),a.p.end(),d[j].p.begin(),d[j].p.end())){redundant=true;break;}
  if(redundant)continue;
  for(auto& b:d)if(b.i!=a.i){
   int num=0;
   for(int u:a.p)for(int v:b.p)if(ds(u,v)<=256)num++;
   double score=double(num)/a.p.size()/b.p.size();
   if(score>best){best=score;idx=i;}
  }
 }
 return idx;
}
pair<Demand,Demand> bisect(Demand a){
 VI g=a.p;int mid=0;double best=-1;
 for(int axis:{0,1}){
  auto at=[&](int p){return axis==0?p%W:p/W;};
  auto t=a.p;
  sort(t.begin(),t.end(),[&](int x,int y){return make_pair(at(x),x)<make_pair(at(y),y);});
  for(int j=1;j<int(t.size());j++){
   double gap=at(t[j])-at(t[j-1]);
   double s=gap+double(min(j,int(t.size())-j))/t.size();
   if(s>best){best=s;g=t;mid=j;}
  }
 }
 assert(mid>0);Demand x{a.i,VI(g.begin(),g.begin()+mid)},y{a.i,VI(g.begin()+mid,g.end())};
 sort(x.p.begin(),x.p.end());sort(y.p.begin(),y.p.end());return {x,y};
}
bool solve(const VI& ids,Mask b,vector<Demand> need,int depth){
 if(visits>=maxnodes){stopreason="limit";return false;}
 visits++;*trace<<"node "<<visits<<" depth "<<depth<<"\n";
 Bits all=0;for(int i:ids)all|=bit(i);
 vector<Plane> plane;
 for(int r=0;;r++){
  // Rebuild domains even when a propagation limit was reached.
  plane.clear();
  for(int i:ids){
   plane.emplace_back(i,b);auto& p=plane.back();
   if(!p.ok)return fail(depth?"branch_disconnect":"gate_disconnect");
   p.demands(need);
  }
  for(auto& g:need){
   auto& x=g.p;x.erase(remove_if(x.begin(),x.end(),[&](int p){return !valid(g.i,p,b);}),x.end());
   if(x.empty())return fail("empty_gate");
  }
  canonical(need);
  if(emptyJoin(need)){capfail++;return fail("joint_capacity");}
  if(r>=10)break;
  int changed=shrink(b,ids,need);
  if(changed){*trace<<"gate_exclusions "<<changed<<"\n";continue;}
  if(depth==0&&r==0)break;
  for(int i:ids){
   Spatial s(b,i,all);if(!s.intact())return fail("conditional_disconnect");
   s.propagate();probes++;changed+=s.added;
  }
  if(!changed)break;
 }
 for(size_t i=0;i<plane.size();i++)for(size_t j=i+1;j<plane.size();j++)
  if(odd(plane[i],plane[j],need,*trace)){parities++;return fail("crossing");}
 int idx=choose(need);
 if(idx<0||depth>=maxdepth){stopreason=idx<0?"open":"depth";return false;}
 auto a=need[idx];auto [x,y]=bisect(a);splits++;
 *trace<<"split net "<<a.i<<" domain "<<a.p.size()<<" parts "<<x.p.size()<<" "<<y.p.size()<<"\n";
 need.push_back(x);
 if(!solve(ids,b,need,depth+1))return false;
 need.back()=y;
 if(!solve(ids,b,need,depth+1))return false;
 return fail("all_branches");
}
string detect(VI ids,Mask& b,bool quick=false){
 visits=probes=parities=capfail=splits=0;stopreason="open";
 Bits all=0;for(int i:ids)all|=bit(i);
 // Mandatory terminals on both sides of a plated pad are fixed by the input.
 for(int i:ids){
  if(balanced&&over())return "unknown";
  Spatial s(b,i,all);if(!s.intact()){slices::ending=i;stopreason="single";return "single";}
 }
 for(int r=0;r<12;r++){
  int add=0;
  for(int i:ids){
   Spatial s(b,i,all);if(!s.intact()){slices::ending=i;stopreason="point";return "point";}
   if(balanced&&over())return "unknown";
   slices::begin(i);s.propagate();slices::end();add+=s.added;probes++;
  }
  *trace<<"round "<<r<<" removed "<<add<<"\n";
  if(!add)break;
 }
 for(int i:ids){Spatial s(b,i,all);if(!s.intact()){slices::ending=i;stopreason="point";return "point";}}
 if(quick)return "unknown";
 if(solve(ids,b,{},0))return "joint";
 return "unknown";
}
