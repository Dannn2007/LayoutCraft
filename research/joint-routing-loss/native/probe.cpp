#include "base.hpp"
// interval for retained cardinality. Every feasible lower bound is obtained by an assignment.
struct Range{int lo,hi;};
struct Engine{
 Case& c;int visits,limit;bool live;
 Range rec(const Domains&d,Bits mask,Bits inner){
  int must=0,pick=0,size=999,ub=0; Bits free=0;
  for(Bits z=mask;z;z&=z-1){
   int j=lowIndex(z);if(!d[j])continue;
   free|=one(j);ub++;
   if(c.a[j]&d[j])must++;
   else if((live||(one(j)&inner))&&pop(d[j])<size){size=pop(d[j]);pick=j;}
  }
  int safe=max(must,int(ub!=0));
  if(ub==safe||!pick||visits>=limit)return {safe,ub};
  ++visits;
  int low=safe,high=safe;Bits rem=free&~one(pick);
  auto descend=[&](int k){
   Domains next=d;int add=(k>=0);
   if(add){
    auto& ban=c.b.options[pick][k].ban;
    for(int j=1;j<=M;j++)next[j]&=~ban[j];
   }
   auto a=rec(next,rem,inner);
   low=max(low,add+a.lo);high=max(high,add+a.hi);
  };
  for(Bits z=d[pick];z;z&=z-1){
   if(visits>=limit&&limit<100000000&&visits>1)return {low,ub};
   descend(lowIndex(z));if(low==ub)return {ub,ub};
  }
  if(high<ub-1||low<ub-1)descend(-1);
  else high=max(high,ub-1);
  return {low,high};
 }
 Range test(const Domains&d,Bits mask,int cap,bool dynamic){
  visits=0;limit=cap;live=dynamic; Bits inner=0;
  for(Bits z=mask;z;z&=z-1){int i=lowIndex(z);if(!(d[i]&c.a[i]))inner|=one(i);}
  return rec(d,mask,inner);
 }
 Range original(const Domains& d,Bits mask,int cap){
  auto& b=c.b;b.root=d;b.last.fill(0);b.best=Sol();b.limit=cap;
  for(int i=1;i<=M;i++)if(d[i]&c.a[i]){
    b.last[i]=c.a[i];b.best.pick[i]=lowIndex(c.a[i]);b.best.full++;
    b.best.cost+=b.options[i][b.best.pick[i]].cost;
  }
  auto ans=b.solve();visits=b.visits;
  return {ans.full,b.hit?b.upper/2:ans.full};
 }
 Range run(const Domains& d,Bits mask,int mode){
  if(mode==0)return test(d,mask,0,false);
  if(mode==1)return test(d,mask,1,false);
  if(mode==2)return test(d,mask,128,false);
  if(mode==3)return test(d,mask,128,true);
  if(mode==4)return original(d,mask,128);
  if(mode==5)return original(d,mask,24000);
  if(mode==6)return test(d,mask,4096,true);
  if(mode==7)return test(d,mask,128,false); // only used to time optional variants
  abort();
 }
};
volatile long scorecheck=0;
int main(int argc,char **argv){
 string phase=argv[1];
 for(int j=2;j<argc;j++){
  string name=argv[j];Case c(name);Engine e{c};
  vector<int> modes={0,1,2,3,4,6};if(!c.miss)modes.push_back(5);
  if(phase=="measure"){
   ofstream out("probes/"+name+".csv");
   out<<"q,n,anchor,nempty";for(int m:modes)out<<",v"<<m<<",u"<<m<<",n"<<m;out<<'\n';int id=0;
   for(Q q:c.jobs){
    auto d=c.domain(q);auto ms=c.groups(q);int empty=pop(ms);
    for(int i=1;i<=M;i++)if(d[i])--empty;
    out<<id++<<','<<pop(ms)<<','<<c.warm(d)<<','<<empty;
    for(int m:modes){
     auto p=e.run(d,ms,m);assert(p.lo<=p.hi&&p.hi<=pop(ms));out<<','<<p.lo<<','<<p.hi<<','<<e.visits;
    }out<<'\n';
   }
  }else if(phase=="time"){
   ofstream out("timing/"+name+".csv");out<<"mode,rep,n,micro,checksum\n";
   mt19937 rng(67201);
   if(c.miss)modes={0,1,2,3,4};
   for(int rep=-1;rep<7;rep++){
    shuffle(modes.begin(),modes.end(),rng);
    for(int m:modes){
     long check=0;double t=tick();int times=c.miss?1:((m<4||m==6)?12:1);
     for(int loop=0;loop<times;loop++)for(Q q:c.jobs){
      auto a=e.run(c.domain(q),c.groups(q),m);check+=63*a.lo+a.hi;
     }
     double us=(tick()-t)*1e6/times;scorecheck+=check;
     if(rep>=0)out<<m<<','<<rep<<','<<c.jobs.size()<<','<<setprecision(12)<<us<<','<<check/times<<'\n';
    }
   }
  }
  cout<<name<<" "<<phase<<" done"<<endl;
 }
 return 0;
}
