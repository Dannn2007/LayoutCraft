double pitch=.045;
#include "width.hpp"
vector<Net> work;
#include "hist2.hpp"
inline double nowtime(){return chrono::duration<double>(chrono::steady_clock::now().time_since_epoch()).count();}
int main(int argc,char**argv){
 pitch=stod(argv[1]);gen.seed(stoi(argv[2]));
 init();bandInit();owner.resize(3*N);work=nets;
 permanent=nets;
 ifstream f("local.txt");string line;
 while(getline(f,line)){
  istringstream in(line);int i,a;in>>i;auto&n=permanent[i];Path p;
  while(in>>a){
   if(p.size()&&abs(a-p.back())==N)n.holes.push_back(pos(a));
   p.push_back(a);n.tracks.push_back(a);
  }
  n.paths.push_back(p);
 }
 for(int i=1;i<=M;i++){
  auto&n=permanent[i];paint(n);update(n,-1);
  for(int u:n.rim)mask2[u]|=Bits(1)<<i;
  for(int u:n.shadow)owner[u]|=Bits(1)<<i;
  for(int a:n.holes)for(int d:vv)board[NN+a+d].self=1;
 }

 ifstream targets("branches");ofstream save("extra.txt");
 int id,k,l,axis,sign;
 ifstream ground("ground");ground>>reference;
 risk.resize(3*N);
 ifstream costs("risk.bin",ios::binary);costs.read((char*)risk.data(),risk.size()*2);if(!costs)return 12;
 int scale=stoi(argv[4]);
 while(targets>>id>>k>>l>>axis>>sign){
   released=Bits(1)<<id; auto& n=permanent[id];
   auto p=n.pins[l];
   Path t;
   if(k<0)t=n.tracks;
   else{
     auto u=n.pins[k];
     for(int h=0;h<=1;h++)if(u.mask&(1<<h))t.push_back(u.x+u.y*W+h*N);
   }
   Net leg=nets[id];greed=1.01;turn_cost=2;via_cost=18;conflict=-1;
   bool gate=k>=0 && argc>3;
   vector<int> reserve;
   if(gate){
    // free a terminal window, using a pad-relative bound on the return via
    int edge=lround(stod(argv[3])/pitch);
    for(int v=0;v<N;v++)if(sign*(axis ? v/W-p.y : v%W-p.x)>edge && !board[NN+v].self){board[NN+v].self=1;reserve.push_back(v);}
   }
   if(!connect(leg,t,p))return 9;
   for(int v:reserve)board[NN+v].self=0;
   if(leg.paths.empty())continue;
   int z=leg.paths.front().back();
   if(k>=0){
     auto u=n.pins[k]; int a=u.x+u.y*W;bool seen=false;
     for(int x:n.tracks)if(pos(x)==a)seen=true;
     if(!seen) return 11;
   }
   cerr<<"return "<<k<<" "<<l<<" "<<leg.tracks.size()*pitch<<" v"<<leg.holes.size()<<"\n";
   paint(leg);update(leg,-1);
   for(int u:leg.rim)mask2[u]|=released;
   for(int u:leg.shadow)owner[u]|=released;
   for(int a:leg.holes)for(int dx:vv)board[NN+a+dx].self=1;
   save<<id;
   for(int x:leg.paths.front()){save<<" "<<x;n.tracks.push_back(x);}
   save<<"\n";
 }
 save.close();
 double base=nowtime();
 vector<int> ids;
 for(int i=1;i<=M;i++)ids.push_back(i);
 int best=INT_MAX;
 int releaseAt=argc>7?stoi(argv[7]):INT_MAX;
 for(int round=0;round<stoi(argv[5]);round++){
  shuffle(ids.begin(),ids.end(),gen);
  planeFallback=round>=releaseAt;
  if(planeFallback){
   auto it=find(ids.begin(),ids.end(),reference);
   iter_swap(it,ids.end()-1);
   if(round==releaseAt)clearHistory();
  }
  penalty=scale;conflict=min(175,2+round/2);via_cost=15+(gen()%18);turn_cost=1;
  greed=round%7?1.12:1.01;
  for(int i:ids){
   Net &n=work[i];released=Bits(1)<<i;
   if(planeFallback && i==reference){conflict=-1;unreached=0;}
   else if(round%12 && !numClashes(i,false))continue;
   Net saved=n;drop(i);
   if(!route(n,gen()%n.pins.size())){
     if(!round){cerr<<"unsolved initial "<<i<<"\n";return 4;}n=saved;
   }
   paint(n);
  }
  int sum=0,nc=0,holes=0,len=0;
  string bad;
  for(int i:ids){
    int cost=numClashes(i,true);
    if(cost){bad+=" "+to_string(i)+"="+to_string(cost);sum+=cost;nc++;}
    holes+=work[i].holes.size();len+=work[i].tracks.size();
  }
  if(sum<best||round%10==0)cerr<<round<<" "<<nowtime()-base<<" "<<nc<<" #"<<sum<<" v"<<holes<<" mm"<<len*pitch<<" :"<<bad<<" unjoined "<<unreached<<"\n";
  if(sum<best){
    best=sum;
    ofstream out("paths.txt");for(auto name:{"local.txt","extra.txt"}){ifstream part(name);string row;while(getline(part,row))out<<row<<"\n";}
    for(int i:ids)for(const auto &p:work[i].paths){
      out<<i;for(int x:p)out<<" "<<x;out<<"\n";
    }
    if(!sum){cerr<<"ALL\n";return 0;}
  }
  if(nowtime()-base>stod(argv[6]))break;
 }
 return 3;
}
