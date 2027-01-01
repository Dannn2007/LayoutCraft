// First prove that some demand in the tentative group has to give way.
// Its identity is a scheduling choice. Every old candidate stays eligible.
// On a smaller hypothesis discard *all* conditional bans and derive them again.
namespace early {
static ofstream logbook;
static void reserve(double limit){
 Bits group=0;
 for(int i=1;i<=M;i++)if(!(separated&bit(i)))group|=bit(i);
 if(pop(group)<2)return;
 Mask mask(3*N);
 int blocked=0;
 slices::reset(true);
 for(int pass=0;pass<4&&!blocked;pass++){
  int count=0;
  for(int i:members(group)){
   if(elapsed()>=limit){slices::reset(false);return;}
   Spatial s(mask,i,group);
   if(!s.intact()){blocked=i;break;}
   slices::begin(i);s.propagate();slices::end();count+=s.added;
  }
  logbook<<"sweep "<<pass<<" "<<count<<" "<<blocked<<" "<<elapsed()<<"\n";
  if(!count)break;
 }
 if(!blocked){
  slices::reset(false);
  forbid.swap(mask);
  return;
 }
 try{
  slices::ending=blocked;
  slices::Context ctx;
  auto cert=ctx.make(members(group),"point");
  if(cert.kind!="slice"||!cert.guard.empty()){slices::reset(false);return;}
  Bits used=bit(blocked);
  for(auto& b:cert.blocks)used|=bit(b.i);
  ofstream out(folder+"/early.cert");
  out<<cert.kind<<" "<<blocked<<" "<<used<<"\n\n";
  for(auto& b:cert.blocks){
   out<<b.step<<" "<<b.i;
   for(int v:b.sites)out<<" "<<v;
   out<<"\n";
  }
  logbook<<"obstruction "<<used<<" defer "<<blocked<<" "<<elapsed()<<"\n";
 }catch(const runtime_error&){slices::reset(false);return;}
 slices::reset(false);
 group&=~bit(blocked);
 fill(mask.begin(),mask.end(),0);
 for(int pass=0;pass<4;pass++){
  int count=0;
  for(int i:members(group)){
   if(elapsed()>=limit)return;
   Spatial s(mask,i,group);
   if(!s.intact())return;
   s.propagate();count+=s.added;
  }
  logbook<<"conditional "<<pass<<" "<<count<<" "<<elapsed()<<"\n";
  if(!count)break;
 }
 if(elapsed()>=limit)return;
 forbid.swap(mask);
 deferred=bit(blocked);
 auto& n=nets[blocked];
 update(n,-1);
 n.paths.clear();n.tracks.clear();n.holes.clear();n.shadow.clear();
}

// Arc inconsistency is a certificate only about the current option bank.
static bool support(const Bank& b, Bits ids, Domains& d){
 bool again=true;
 while(again){
  again=false;
  for(Bits u=ids;u;u&=u-1){
   int i=indexOf(u);Bits keep=d[i];if(!keep)return false;
   for(Bits v=ids&~bit(i);v;v&=v-1){
    int j=indexOf(v);
    for(Bits m=keep;m;m&=m-1){
      int p=indexOf(m);
      if(!(d[j]&~b.options[i][p].ban[j]))keep&=~bit(p);
    }
    if(!keep)return false;
   }
   if(d[i]!=keep){again=true;d[i]=keep;}
  }
 }
 return true;
}
static Bits shrinkCore(Bank& b,Bits live){
 auto d=b.root;
 if(support(b,live,d))return 0;
 for(int i:members(live)){
  auto r=b.root;
  if(!support(b,live&~bit(i),r))live&=~bit(i);
 }
 return live;
}
static bool completeBank(Bank& b,Domains d,Sol s,Bits live,int& budget){
 if(!live){if(s.better(b.best))b.best=s;return true;}
 if(--budget<0||!support(b,live,d))return false;
 int i=b.choose(d);
 for(int k:b.order(d,i)){
  Domains e=d;Sol t=s;b.apply(e,t,i,k);
  if(completeBank(b,e,t,live&~bit(i),budget))return true;
  if(budget<0)return false;
 }
 return false;
}
static bool cover(Bank& b,Bits live){
 int budget=1000;
 for(int i:members(live))if(!b.root[i])return false;
 Domains d=b.root;
 for(int i=1;i<=M;i++)if(!(live&bit(i)))d[i]=0;
 return completeBank(b,d,Sol(),live,budget);
}
// Make room before the 62-option limit. Retain every incumbent tree,
// remap both directions of every conflict, and invalidate stale last picks.
static void compress(Bank& b,Bits group){
 for(int i:members(group)){
  auto& options=b.options[i];int n=options.size();
  if(n<42)continue;
  auto a=b.best.pick[i];Bits keep=(a<0?0:bit(a));
  for(int j=0;j<n;j++)if(j%4==0||j>=n-6)keep|=bit(j);
  for(int j=1;j<=M;j++)if(j!=i)for(auto& p:b.options[j]){
   Bits z=0;int k=0;
   for(auto m=keep;m;m&=m-1,k++)if(p.ban[i]&(m&-m))z|=bit(k);
   p.ban[i]=z;
  }
  if(a>=0)b.best.pick[i]=pop(keep&(bit(a)-1));
  int k=0;
  for(int j:members(keep)){if(k!=j)options[k]=std::move(options[j]);k++;}
  options.resize(k);b.root[i]=bit(k)-1;b.last[i]=0;
 }
}
static void balance(Bank& b,double budget){
 if(!deferred||elapsed()>=budget)return;
 Bits all=0;
 for(int i=1;i<=M;i++)if(!((separated|deferred)&bit(i)))all|=bit(i);
 struct Clean {
  ~Clean(){
   fill(owner.begin(),owner.end(),0);
   for(auto& c:board)c.occupied=c.hist=c.self=0;
  }
 } clean;
 for(auto& c:board)c.occupied=c.hist=c.self=0;
 vector<Net> aux=nets;
 const int cap=pop(all);
 logbook<<"start balance "<<b.best.full<<" "<<elapsed()<<endl;
 for(int phase=0;phase<22&&elapsed()<budget;phase++){
  vector<Bits> cores;
  for(Bits group=all;group;){
   Bits core=shrinkCore(b,group);
   if(!core)break;
   group&=~core;cores.push_back(core);
  }
  if(cores.empty()&&cover(b,all))return;
  if(pop(all)==cap&&cores.size()<=1){
   for(int i:members(cores.empty()?all:cores[0])){
    if(cover(b,all&~bit(i)))return;
   }
  }
  // The bank cannot satisfy all independent unsupported groups. Let one
  // high-pressure member wait during generation, without removing its options.
  if(phase==6&&cores.size()>1){
   Bits hardest=*min_element(cores.begin(),cores.end(),[](Bits a,Bits b){return pop(a)<pop(b);});
   int skip=0;double top=-1;
   for(int i:members(hardest)){
    double score=0;
    for(int j:members(all&~hardest))for(auto& z:b.options[i])
     score+=double(pop(z.ban[j]))/(b.options[i].size()*max(1,int(b.options[j].size())));
    if(score>top){top=score;skip=i;}
   }
   logbook<<"defer "<<skip<<endl;
   all&=~bit(skip);
   continue;
  }
  // Alternate small core, expanded neighbourhood and unconstrained
  // candidate generation. Only complete, collision-free selections survive.
  int index=phase%max(1,int(cores.size()));
  Bits focus=cores.empty()?all:cores[index];
  if(phase%3!=0){
   for(int i:members(focus)){
    int k=b.best.pick[i];if(k>=0)continue;
    for(auto& p:b.options[i])for(int j:members(all))if(b.best.pick[j]>=0&&(p.ban[j]&bit(b.best.pick[j])))focus|=bit(j);
   }
  }
  logbook<<"focus "<<phase<<" "<<b.best.full<<" "<<elapsed()<<" ";for(int i:members(focus))logbook<<i<<",";logbook<<endl;
  fill(owner.begin(),owner.end(),0);
  for(auto& c:board)c.occupied=c.hist=0;
  for(int i:members(all)){
   auto&n=aux[i];n.paths.clear();n.shadow.clear();n.tracks.clear();n.holes.clear();
   if(b.best.pick[i]<0)continue;
   if(!(bit(i)&focus)&&phase%4!=0){
    n.paths=b.options[i][b.best.pick[i]].paths;occupy(n);paint(n);update(n,-1);
    for(int u:n.shadow)owner[u]|=bit(i);
   }
  }
  compress(b,focus);
  auto ids=members(focus);
  Mask localmask;
  if(phase%4!=0&&phase%3==0){
   localmask.resize(3*N);
   auto save=secondsCap;secondsCap=budget;
   string proof=detect(ids,localmask,true);secondsCap=save;
   logbook<<"local "<<proof<<" "<<elapsed()<<endl;
   if(proof!="unknown"){
    // A blocked focus under this exterior says nothing about the next exterior.
    continue;
   }
   // Keep the original tentative group mask as a search preference only.
   for(int i=0;i<3*N;i++)localmask[i]|=forbid[i];
   forbid.swap(localmask);
  }

  for(int r=0;r<24&&elapsed()<budget;r++){
   conflict=min(60,6+2*r);turn_cost=1+gen()%4;greed=1.05+gen()%18/100.;
   via_cost=26+gen()%60;
   shuffle(ids.begin(),ids.end(),gen);
   for(int i:ids){
    auto& n=aux[i];if(r&&!n.clash&&gen()%9!=0)continue;
    update(n,-1);auto old=n;
    if(route(n,gen()%n.pins.size())){paint(n);b.offer(n);}
    else{n=old;update(n,1);}
   }
   int clashes=0;
   for(int i:ids){
    auto&n=aux[i];update(n,-1);n.clash=n.paths.empty();++tag;
    for(int u:n.tracks)if(board[u].occupied){
     n.clash++;
     for(int z:puff)if(guardStamp[u+z]!=tag){guardStamp[u+z]=tag;board[u+z].hist+=35;}
     for(int z:wide)if(NN+pos(u)+z<3*N)board[NN+pos(u)+z].hist+=12;
    }
    for(int u:n.holes)if(board[NN+u].occupied){
     n.clash++;for(int z:wide){if(NN+u+z<3*N)board[NN+u+z].hist+=230;board[u+z].hist+=11;board[u+N+z].hist+=11;}
    }
    update(n,1);clashes+=n.clash;
   }
   if(!clashes)break;
  }
  if(!localmask.empty())forbid.swap(localmask);
  b.commit(b.solve());
 }
}

} // namespace early
