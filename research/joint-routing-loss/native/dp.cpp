#include "base.hpp"
// Coupled relaxation for an uncertified parent. Does not use solved cardinalities.
struct Row {int r,u; Domains av;};
struct Profile {
 vector<Row> rows;int q=0,p=0;
 void add(const Domains &d,Bits in,Bits out,int r,Case& c){
  if(in){
   int i=lowIndex(in);in&=in-1;
   add(d,in,out,r,c);
   for(Bits f=d[i];f;f&=f-1){
    Domains e=d;auto&ban=c.b.options[i][lowIndex(f)].ban;
    for(int j=1;j<=M;j++)e[j]&=~ban[j];
    add(e,in,out,r+1,c);
   }
   return;
  }
  int u=0,a=0;Domains live{};
  for(Bits h=out;h;h&=h-1){
   int j=lowIndex(h);u+=d[j]!=0;a+=bool(c.a[j]&d[j]);live[j]=d[j];
  }
  q=max(q,r+max(a,int(u>0)));p=max(p,r+u);rows.push_back({r,u,live});
 }
};
int directed(const Profile& left,const Profile& right){
 int best=-10000;
 for(auto &x:left.rows){
  int v=x.r+x.u-right.q;
  if(v<=best)continue;
  for(auto& y:right.rows){
   int val=x.r-y.r;
   for(int j=1;j<=M;j++)val+=bool(x.av[j]&~y.av[j]);
   v=min(v,val);if(v<=best)break;
  }
  best=max(best,v);
 }
 return best;
}
#include "coupled_dp.hpp"
int main(int argc,char**argv){
 ofstream f("dp.csv");
 f<<"id,q,changed,local,p0,q0,p1,q1,Lold,Uold,L,U,r0,r1,dpL,dpU,exactL,exactU,peak\n";
 for(int k=1;k<argc;k++){
  Case c(argv[k]); if(!c.miss)continue;
  int idx=0;double started=tick();
  for(Q q:c.jobs){
   Domains b=c.domain(q,false),d=c.domain(q);
   Bits mask=c.groups(q),inside=0;
   int z=0,product=1;vector<pair<pair<int,int>,int>>order;
   for(int j=1;j<=M;j++)if(d[j]!=b[j]){
    ++z;order.push_back({{d[j]==0?0:bool(c.a[j]&d[j])+1,pop(b[j])},j});
   }
   sort(order.begin(),order.end());
   for(auto w:order){
    int j=w.second,r=pop(b[j])+1;
    if(product*r<=128){product*=r;inside|=one(j);}
   }
   Profile a,h;
   a.add(b,inside,mask^inside,0,c);h.add(d,inside,mask^inside,0,c);
   int oldL=max(0,a.q-h.p),oldU=min(z,a.p-h.q);
   int L=max(0,-directed(h,a)),U=min(z,directed(a,h));
   DP lo,hi;
   int aL=max(0,-lo.run(h,a,directed(h,a))),aU=min(z,hi.run(a,h,directed(a,h)));
   assert(L<=aL&&aL<=aU&&aU<=U);
   assert(oldL<=L&&U<=oldU&&L<=U);
   f<<argv[k]<<','<<idx++<<','<<z<<','<<pop(inside)<<','<<a.p<<','<<a.q<<','<<h.p<<','<<h.q<<','<<oldL<<','<<oldU<<','<<L<<','<<U<<','<<a.rows.size()<<','<<h.rows.size()<<','<<aL<<','<<aU<<','<<(lo.budget>=0)<<','<<(hi.budget>=0)<<','<<max(lo.peak,hi.peak)<<'\n';
  }
  cout<<argv[k]<<' '<<idx<<" wall "<<tick()-started<<endl;
 }
}
