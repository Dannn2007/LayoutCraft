double pitch=.04;
#include "wave.hpp"
vector<Net>work;
#include "history.hpp"
void put(ostream&f,const Net&n){for(auto &p:n.paths){f<<n.id;for(int a:p)f<<" "<<a;f<<'\n';}}
int main(int argc,char**argv){
 pitch=stod(argv[1]);init();owner.resize(3*N);work=nets;gen.seed(stoi(argv[2]));
 ifstream f("tile");int xl,yl,xr,yr,head,ip;f>>xl>>yl>>xr>>yr>>head>>ip;int k,l;
 vector<int> ids;
 while(f>>k>>l){ids.push_back(k);if(l){work[k].pins.clear();for(int j=0;j<l;j++){int a;f>>a;work[k].pins.push_back(nets[k].pins[a]);}}}
 for(int i=0;i<N;i++){if(i%W<=xl||i%W>=xr||i/W<=yl||i/W>=yr)board[i].fixed=board[i+N].fixed=board[i+NN].fixed=-1;}
 vector<int> vias;
 for(int v=0;v<N;v++)if(allowed(head,v+NN))vias.push_back(v);
 auto st=nets[head].pins[ip];
 auto measure=[&](int v){return hypot(v%W-st.x,v/W-st.y);};
 sort(vias.begin(),vias.end(),[&](int a,int b){return measure(a)<measure(b);});
 double nx,ny,spacing,depth;
 ifstream aperture("port");
 if(!(aperture>>nx>>ny>>spacing>>depth))return 8;
 int best=INT_MAX,tries=0;
 vector<Net> initnet=work;
 shuffle(vias.begin(),vias.end(),gen);
 for(int phase=0;phase<2;phase++)for(int v:vias){
  if(measure(v)*pitch>depth+6*spacing)continue;
  double dx=(v%W-st.x)*pitch,dy=(v/W-st.y)*pitch;
  double along=nx*dx+ny*dy,side=ny*dx-nx*dy;
  bool preferred=along>=depth && along<=depth+3*spacing && abs(side)<1.5*spacing;
  if(phase==0 ? !preferred: preferred||along<0)continue;
  if(++tries>90)break;
  work=initnet;clearHistory();
  auto &net=work[head];net.pins={st,Pin{v%W,v/W,1}};net.front=1;
  Net barrier;barrier.holes.push_back(v);paint(barrier);update(barrier,-1);
  for(int u:barrier.shadow)owner[u]=Bits(1)<<head;
  vector<int> order=ids;order.push_back(head);
  for(int r=0;r<75;r++){
   shuffle(order.begin(),order.end(),gen);
   conflict=6+r*2;via_cost=26;turn_cost=(r%4==2);greed=1.05;
   bool impossible=false;
   for(int k:order){
    auto&n=work[k];if(r && r%8 && !numClashes(k,false))continue;
    auto prior=n;drop(k);released=Bits(1)<<k;
    if(!route(n,gen()%n.pins.size())){
     n=prior;paint(n);if(n.paths.empty()){impossible=true;break;}
    }else{
     if(k==head){n.paths.push_back({v,v+N});n.holes.push_back(v);n.tracks.push_back(v+N);}
     paint(n);
    }
   }
   if(impossible)break;
   int sum=0;for(int k:order)sum+=numClashes(k,true);
   if(sum<best){
    best=sum;cerr<<"best "<<tries<<" site "<<v%W<<" "<<v/W<<" iter "<<r<<" score "<<sum<<endl;
    ofstream out("local.txt");for(int k:order)put(out,work[k]);
   }
   if(!sum)return 0;
  }
  for(int k:order)update(work[k],-1);
  for(int u:barrier.shadow)owner[u]=0;
 }
 cerr<<"exhausted "<<tries<<"\n"; return 3;
}
