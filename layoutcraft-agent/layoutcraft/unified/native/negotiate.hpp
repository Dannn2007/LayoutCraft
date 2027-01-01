vector<int> touched;
void clearHistory(){
 for(int v:touched)board[v].hist=0;
 touched.clear();
}
void addCost(int v,int price){
 if(v<0||v>=3*N)return;
 if(!board[v].hist)touched.push_back(v);
 if(board[v].hist<2000)board[v].hist+=price;
}
void drop(int i){
 auto& n=work[i];update(n,-1);n.shadow.clear();
}
int numClashes(int i,bool punish){
 auto& n=work[i];update(n,-1);int score=0;
 ++tag;
 for(int a:n.tracks)if(board[a].occupied){
  score++;
  if(punish){
   for(int z:puff)if(a+z>=0&&a+z<NN&&guardStamp[a+z]!=tag){
    guardStamp[a+z]=tag;addCost(a+z,46);
   }
   int u=NN+pos(a);
   for(int z:wide)if(u+z<3*N&&guardStamp[u+z]!=tag){
    guardStamp[u+z]=tag;addCost(u+z,44);
   }
  }
 }
 for(int a:n.holes)if(board[NN+a].occupied){
  score+=10;
  if(punish)for(int z:wide){
   addCost(NN+a+z,270);addCost(a+z,14);addCost(a+N+z,14);
  }
 }
 update(n,1);return score;
}
// The installed solution lives only in nets and owner. During a transaction the
// temporary occupancy counters contain ONLY the trees taking part in this move.
int calls=0,rollbacks=0,commits=0;
void install(const VI& ids){
 unordered_map<int,Bits> delta;
 for(int i:ids){
  for(int v:nets[i].shadow){delta.emplace(v,owner[v]);owner[v]&=~bit(i);}
 }
 for(int i:ids){
  assert(!work[i].paths.empty()&&!blockers(work[i]));
  for(int v:work[i].shadow){delta.emplace(v,owner[v]);owner[v]|=bit(i);}
  nets[i]=work[i];active|=bit(i);
 }
 for(auto [p,before]:delta)if(before!=owner[p])memoryIndex.changed(p,before,owner[p]);
 ++commits;
}
bool negotiate(int attempt,int rounds){
 auto ids=members(released);
 clearHistory();
 for(int i:ids){work[i]=nets[i];update(work[i],1);}
 ids.insert(ids.begin(),goal);
 work[goal]=nets[goal];
 greed=attempt%2==0?1.05:1.18;
 assert(work[goal].shadow.empty());
 bool ok=false;
 for(int r=0;r<rounds&&!over();r++){
  if(r)shuffle(ids.begin(),ids.end(),gen);
  conflict=attempt%3==0?min(40,3+r):attempt%3==1?min(50,7+r):min(24,2+r/3);
  via_cost=attempt%3==0?47:attempt%3==1?42:24;
  turn_cost=attempt%3==2?1:3;
  for(int i:ids){
   if((r||i!=goal)&&!numClashes(i,false)){
    if(!exchangeMode||forbid.empty())continue;
    bool blocks=false;
    for(int t:work[i].tracks)if(!allowed(i,t))blocks=true;
    for(int h:work[i].holes)if(!allowed(i,h+NN))blocks=true;
    if(!blocks)continue;
   }
   Net prior=work[i];drop(i);
   ++calls;
   if(route(work[i],attempt==0&&!r?0:gen()%work[i].pins.size()))paint(work[i]);
   else {work[i]=std::move(prior);update(work[i],1);}
   if(over())break;
  }
  if(over()||work[goal].paths.empty())break;
  int errors=0;for(int i:ids)errors+=numClashes(i,true);
  if(errors)continue;
  // Where an original still fits exactly, restore it instead of changing it.
  for(int i:ids)if(i!=goal){
   update(work[i],-1);
   bool fits=true;
   for(int x:nets[i].tracks)if(board[x].occupied)fits=false;
   for(int x:nets[i].holes)if(board[x+NN].occupied)fits=false;
   if(fits)work[i]=nets[i];
   update(work[i],1);
  }
  for(int i:ids)assert(!numClashes(i,false)&&!(blockers(work[i])&~released));
  install(ids);ok=true;break;
 }
 for(int i:ids)drop(i);
 clearHistory();
 if(!ok)++rollbacks;
 return ok;
}

// Re-test a few trees generated during this run, always against actual live
// owners. The original snapshot is untouched until every displaced net fits.
bool fromBank(){
 vector<pair<int,int>> order;
 for(int k=0;k<int(hints[goal].size());k++){
  auto& p=hints[goal][k];Bits mask=0;
  for(int v:p.occupied)mask|=owner[v];
  if(mask==released)order.emplace_back(p.cost,k);
 }
 sort(order.begin(),order.end());
 if(order.size()>6)order.resize(6);
 for(auto [cost,k]:order){
  if(over())break;
  VI ids=members(released);ids.push_back(goal);
  for(int i:ids){work[i]=nets[i];work[i].shadow.clear();}
  auto& n=work[goal];n.paths=hints[goal][k].paths;occupy(n);paint(n);
  bool ok=true;conflict=-1;greed=1.05;turn_cost=3;via_cost=47;
  for(int i:ids)if(i!=goal){
   ++calls;
   if(!route(work[i],0)){ok=false;break;}
   paint(work[i]);
  }
  if(over())ok=false;
  if(ok){
   for(int i:ids)assert(!numClashes(i,false)&&!(blockers(work[i])&~released));
   install(ids);
  }
  for(int i:ids)drop(i);
  if(ok)return true;
  ++rollbacks;
 }
 return false;
}
