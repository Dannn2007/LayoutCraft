// Negotiated congestion generates whole trees. The bank preserves alternatives
// across rounds and maximizes compatible coverage, prioritizing stranded rails.
array<vector<Plan>,64> hints;
// This necessary condition is computed only on a failed first attempt,
// using the immutable grid. It ignores all other routes, history and self
// collisions and permits every plated terminal to join the two sides.
// A failure excludes a full tree on this grid, never on arbitrary geometry.
Bits separated=0;
// A deferred net is retried in repair. It is never reported as unreachable.
Bits deferred=0;
bool splitOnFixedGrid(const Net& net){
 vector<unsigned char> seen(NN),plated(N);
 for(auto p:net.pins)if(p.mask==3)plated[p.x+W*p.y]=1;
 auto node=[](Pin p){return p.x+W*p.y+(p.mask&1?0:N);};
 auto open=[&](int v){return !board[v].fixed||board[v].fixed==net.id;};
 vector<int> q;
 auto visit=[&](int v){
  if(!seen[v]&&open(v)){seen[v]=1;q.push_back(v);}
 };
 visit(node(net.pins.front()));
 for(size_t j=0;j<q.size();++j){
  int v=q[j],u=pos(v);
  for(int d:moves)visit(v+d); // init checked an impassable margin
  if(plated[u]||(!net.front&&open(NN+u)))visit(v<N?v+N:u);
 }
 for(auto p:net.pins)if(!seen[node(p)])return true;
 return false;
}
void grow(int partial,int rounds,double budget,void (*reserve)(double)=nullptr,
          void (*rebalance)(Bank&,double)=nullptr){
 vector<int> order;
 for(int i=1;i<=M;i++)if(nets[i].front)order.insert(order.begin(),i);else order.push_back(i);
 Bank bank(2,partial);
 int calls=0,failures=0,lastGain=0;
 for(roundno=0;roundno<rounds;roundno++){
  if(roundno)shuffle(order.begin(),order.end(),gen);
  conflict=min(80,7+roundno);
  // Lower the drill penalty and diversify after prolonged congestion.
  if(balanced&&(!separated||exchangeMode)&&roundno>=22){
   via_cost=roundno%8<4?38:57;
   greed=roundno%2?1.17:1.09;
   turn_cost=roundno%3?3:1;
  }
  for(int k:order){
   auto& n=nets[k];
   if((separated|deferred)&bit(k))continue;
   if(roundno && !n.clash && (roundno>60 || gen()%(balanced&&roundno>=22&&!separated&&roundno%6==0?7:25)))continue;
   update(n,-1);
   auto old=n;
   calls++;
   if(!route(n,roundno>1?gen()%n.pins.size():0)){
    n=std::move(old);update(n,1);failures++;
    if(balanced&&!roundno&&splitOnFixedGrid(n)){
     separated|=bit(k);
     // On a fragmented board, retain room for local forest connections.
     via_cost=85;
    }
   }
   else {paint(n);bank.offer(n);}
   if(elapsed()>budget)break;
  }
  int score=0;
  vector<int> bad;
  for(int k=1;k<=M;k++){
   auto& n=nets[k];
   update(n,-1);
   n.clash=n.paths.empty()?1:0;
   ++tag;
   for(int a:n.tracks)if(board[a].occupied){
    n.clash++;
    for(int z:puff)if(guardStamp[a+z]!=tag){
     guardStamp[a+z]=tag;
     board[a+z].hist+=35;
    }
    int u=NN+pos(a);
    for(int z:wide)if(u+z<3*N&&guardStamp[u+z]!=tag){
     guardStamp[u+z]=tag;board[u+z].hist+=32;
    }
   }
   for(int p:n.holes)if(board[NN+p].occupied){
    n.clash+=10;
    for(int z:wide){
     if(NN+p+z<3*N)board[NN+p+z].hist+=240;
     board[p+z].hist+=9;board[p+z+N].hist+=9;
    }
   }
   if(n.clash)bad.push_back(k);
   score+=n.clash;
   update(n,1);
  }
  if(elapsed()>=budget)break;
  auto t=elapsed();
  auto result=bank.solve();
  auto now=elapsed();
  if(now>budget)break;
  if(result.full>bank.best.full)lastGain=roundno+1;
  bank.commit(result);
  printf("%d,%.6f,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%.6f\n",roundno,now,calls,failures,score,bank.volume(),bank.best.full,bank.best.ground,bank.best.cost,bank.upper,bank.visits,bank.hit,now-t);
  fflush(stdout);
  // A single sweep prices a lost last passage as forbidden during generation.
  // Partial coverage is allowed: mutually incompatible requests can make
  // reservations inconsistent. Drop a disconnected net's incoming bans.
  // These reservations NEVER prove infeasibility for the coverage objective.
  if(exchangeMode && !roundno && score && elapsed()<budget && 3LL*N*M<=40000000){
   if(reserve)reserve(budget);
  }
  // Check at the end of a complete via-penalty block. When half the
  // broad rounds have passed without a gain, move on to the joint cores.
  if(rebalance&&deferred&&(roundno+1)%4==0&&roundno+1-lastGain>=(rounds+1)/2)break;
  if(!score||(balanced&&bank.best.full+pop(separated)==M))break;
 }

 // Optional recombination uses only freshly generated trees from sibling
 // branches of this invocation, never a board or a hand-written seed path.
 if(rounds==0){
  ifstream branches(folder+"/inputs.txt");string sibling;
  while(branches>>sibling){
   ifstream pool(sibling+"/choices.txt");int i,num,count;
   while(pool>>i>>num){
    Net tree=nets.at(i);
    while(num--){pool>>count;Path path(count);for(int& a:path)pool>>a;tree.paths.push_back(std::move(path));}
    occupy(tree);paint(tree);bank.offer(tree);update(tree,-1);
   }
   bank.commit(bank.solve());
  }
 }
 if(rebalance)rebalance(bank,budget);
 if(exchangeMode)forbid.clear();
 bank.save();
 ofstream pool(folder+"/choices.txt");
 for(int i=1;i<=M;i++){
  auto emit=[&](int k){const auto& p=bank.options[i][k];pool<<i<<" "<<p.paths.size()<<" ";
   for(auto& path:p.paths){pool<<path.size()<<" ";for(int v:path)pool<<v<<" ";}pool<<"\n";};
  if(bank.best.pick[i]>=0)emit(bank.best.pick[i]);
  // Keep several early and several recent alternatives per tree.
  const int size=bank.options[i].size();
  for(int k=0;k<size;k++)if(k!=bank.best.pick[i]&&(k<4||k>=size-5))emit(k);
 }
 for(auto& c:board){c.occupied=0;c.hist=0;c.self=0;}
 for(int i=1;i<=M;i++){
  auto& n=nets[i];n.paths.clear();n.tracks.clear();n.holes.clear();n.shadow.clear();
  int k=bank.best.pick[i];if(k<0){hints[i]=std::move(bank.options[i]);continue;}
  n.paths=bank.options[i][k].paths;
  occupy(n);paint(n);update(n,-1);
  assert(!blockers(n));for(int x:n.shadow)owner[x]|=bit(i);
  active|=bit(i);
 }
}
