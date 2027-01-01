// One immutable board per process. No saved solutions, net IDs or paths as hints.
#include "data.hpp"
#include "select.hpp"
#include "geography.hpp"
#include "detect.hpp"
#include "replay.hpp"
#include "memory.hpp"
#include "grow.hpp"
#include "anticipate.hpp"
#include "negotiate.hpp"
#include "refine.hpp"
#include "topology.hpp"
#include <filesystem>
#include <iomanip>
namespace fs=std::filesystem;

static void reservePassages(double budget){
 Bits all=0;
 for(int i=1;i<=M;i++)if(!(separated&bit(i)))all|=bit(i);
 Mask mask(3*N);slices::reset(false);
 for(int i:members(all)){
  if(elapsed()>=budget)break;
  Spatial s(mask,i,all);if(s.intact())s.propagate();
 }
 for(int i:members(all)){
  if(elapsed()>=budget)break;
  Spatial s(mask,i,all);
  if(!s.intact())for(auto& value:mask)value&=~bit(i);
 }
 if(elapsed()<budget)forbid.swap(mask);
}

void checkpoint(string label){
 ofstream f(folder+"/"+label+".txt");
 for(int j:members(active)){
  assert(!(blockers(nets[j])&~bit(j))&&!nets[j].paths.empty());
  for(auto& path:nets[j].paths){f<<j;for(int x:path)f<<" "<<x;f<<"\n";}
 }
}
array<vector<Path>,64> previousPaths;
ofstream journal,detail;
void event(string status,Bits mask,int number=-1){
 journal<<elapsed()<<","<<goal<<","<<mask<<","<<status<<","<<number<<","<<calls<<","<<commits<<"\n";
 journal.flush();
}
bool fixOne(int target,double budget,int pass){
 goal=target;secondsCap=budget;released=0;
 RegionGraph graph;
 if(exchangeMode)graph.frontier();else graph.classify();
 event(graph.complete?"domain":"incomplete_domain",0,graph.feasible.size());
 for(auto cut:graph.cuts)event("separator",cut);
 if(!graph.complete)return false;
 slices::Context ctx;
 int evaluations=0;
 if(exchangeMode)event("relaxed_min",0,graph.lower);
 for(Bits x:graph.feasible){
  if(over()||evaluations>=24)break;
  int prior=memoryIndex.lookup(goal,x);
  if(prior>=0){event("reuse",x,prior);continue;}
  released=x;
  VI ids=members(x|bit(goal));
  if(memoryIndex.replay(ids)){
   event("replay",x,int(memoryIndex.data.size())-1);continue;
  }
  ++evaluations;
  slices::reset(true);
  detail<<"goal "<<goal<<" release "<<x<<"\n";
  // Deeper gate proofs are bounded so that constructing copper gets a share.
  bool pointOnly=pop(x)>2 || budget-elapsed()<5.0 || evaluations>4;
  string v="unknown";
  Mask temp;
  if(exchangeMode ? ids.size()>1 : (!balanced||(ids.size()>1&&budget-elapsed()>.75&&evaluations>1))){
   temp.resize(3*N);
   v=detect(ids,temp,exchangeMode||pointOnly);
  }
  if(v=="single"||v=="point"){
   try{
    auto c=ctx.make(ids,v);
    memoryIndex.save(std::move(c));
    event(v,x,int(memoryIndex.data.size())-1);
    continue;
   }catch(const runtime_error&){event("proof_extraction_limit",x);}
  }
  if(v=="joint"){
   // Only a current-snapshot rejection. No transfer of unverified branch facts.
   event("joint",x);continue;
  }
  // Local point exclusions are conditional on the current owner mask.
  struct Reset {~Reset(){forbid.clear();}} reset;
  if(exchangeMode)forbid.swap(temp);
  event("try_route",x);
  for(int a=-1;a<3&&!over();a++){
   if(a==-1?fromBank():negotiate(a+pass,exchangeMode?10+4*pass:48+16*pass)){
    Bits changed=0;
    for(int i:members(x))if(nets[i].paths!=previousPaths[i])changed|=bit(i);
    event("commit",x,commits);
    event("changed",changed);
    checkpoint("step-"+to_string(commits));
    return true;
   }
   event(a==-1?"bank_miss":"rollback",x,a);
  }
  event("unknown",x);
 }
 event(over()?"timeout":evaluations>=24?"limit":"end_of_domain",0);
 return false;
}
int main(int argc,char**argv){
 const string mode=argc==6?argv[5]:"";
 assert(argc==5 || (argc==6 && (mode=="--anticipate" || mode=="--exchange" || mode=="--two-layer" || mode=="--topology" || mode=="--local-trees" || mode=="--guarded-trees")));
 balanced=argc==6;
 const bool anticipate=mode=="--anticipate";
 exchangeMode=anticipate||mode=="--exchange";
 folder=argv[1];assert(fs::is_directory(folder));
 gen.seed(stoul(argv[2]));int rounds=stoi(argv[3]);double budget=stod(argv[4]);
 int partial;Bits protect;
 ifstream policy("policy.txt");assert(policy>>partial>>protect);
 init();assert(partial>=0&&partial<=M);
 for(int u=0;u<N;u++)if(u%W<9||u%W>=W-9||u/W<9||u/W>=H-9)
   for(int l:{0,N,NN})assert(board[l+u].fixed<0);
 owner.resize(3*N);coords();start=Clock::now();work.resize(M+1);
 const double finalTime=budget;
 if(balanced){assert(partial==0&&!protect);budget*=.88;}
 if(anticipate){
  early::logbook.open(folder+"/anticipate.log");
  grow(partial,rounds,finalTime*.48,early::reserve,early::balance);
  early::logbook<<"ready "<<pop(active)<<" "<<elapsed()<<"\n";
  early::logbook.close();
  // Do not spend the remainder of the clock reproving the early obstruction.
  if(deferred)budget=min(budget,elapsed()+finalTime*.018);
 }else grow(partial,rounds,finalTime*.48,reservePassages);
 checkpoint("initial");
 journal.open(folder+"/events.csv");detail.open(folder+"/proof.log");
 journal<<"seconds,target,mask,action,detail,astar_calls,step\n";
 trace=&detail;maxnodes=3;maxdepth=2;
 for(int pass=0;pass<2&&elapsed()<budget;pass++){
  VI todo;
  for(int i=1;i<=M;i++)if(!((active|separated)&bit(i)))todo.push_back(i);
  if(todo.empty())break;
  stable_sort(todo.begin(),todo.end(),[&](int a,int b){return (bit(a)&protect)!=0&&!(bit(b)&protect);});
  for(int j=0;j<int(todo.size())&&elapsed()<budget;j++){
   locked=active&protect;mobile=active&~locked;
   double until=elapsed()+(budget-elapsed())*(pass?1.:.62)/(int(todo.size())-j);
   for(int i:members(active))previousPaths[i]=nets[i].paths;
   fixOne(todo[j],until,pass);
   for(auto& c:board)assert(!c.occupied);
  }
 }
 checkpoint("paths");
 if(balanced){
  ofstream split(folder+"/separated.txt");
  for(int i:members(separated))split<<i<<"\n";
  refine::polish(protect,finalTime*(pop(active)<M?.975:1.));
  checkpoint("polished");
  refine::extend(finalTime);
  if(pop(active)==M&&mode!="--two-layer"&&elapsed()+.25<finalTime){
   // This marker is only created once the fallback files have closed.
   ofstream(folder+"/topology-started.txt")<<elapsed()<<"\n";
   gen.seed(stoul(argv[2]));
   topology::run(finalTime-.15,mode!="--local-trees",mode=="--guarded-trees");
   checkpoint("topology");
  }
 }
 ofstream f(folder+"/engine.json");
 f<<"{\"seconds\":"<<elapsed()<<",\"active_trees\":"<<pop(active)
  <<",\"committed\":"<<commits<<",\"rolled_back\":"<<rollbacks<<",\"proofs\":"
  <<memoryIndex.data.size()<<",\"reuse\":"<<memoryIndex.hits<<",\"rechecked\":"<<memoryIndex.rechecks
  <<",\"changed_dependencies\":"<<memoryIndex.changes<<",\"local_astar\":"<<calls<<"}\n";
}
