// Partitioned exterior with unknown mutual conflicts. A sample of row choices
// is extended by only the two necessary cliques of known compatibility.
struct DP {
 int budget=32768,peak=0;
 int run(const Profile& a,const Profile& b,int outer){
  int best=-10000;
  const auto& empty=b.rows.front();
  assert(empty.r==0);int m=b.rows.size();
  for(const auto &t:a.rows){
   int ub=t.r+t.u-b.q;
   if(ub<=best)continue;
   if(b.q==b.p){best=max(best,ub);continue;}
   int alive=0;
   vector<vector<string>> blocks;
   for(int j=1;j<=M;j++){
    Bits rem=t.av[j];if(!rem||(rem&~empty.av[j]))continue;
    alive++;vector<string> columns;
    for(;rem;rem&=rem-1){
     Bits x=one(lowIndex(rem));string v(m,0);
     for(int k=1;k<m;k++)v[k]=!(x&b.rows[k].av[j]);
     if(find(columns.begin(),columns.end(),v)==columns.end())columns.push_back(v);
    }
    if(columns.size()>1||columns[0]!=string(m,0))blocks.push_back(std::move(columns));
   }
   sort(blocks.begin(),blocks.end(),[](const auto& a,const auto& b){return a.size()<b.size();});
   vector<string> state(1,string(m,0));
   for(const auto& group:blocks){
    vector<string> next;
    if(1LL*state.size()*group.size()>budget){budget=-1;return outer;}
    budget-=state.size()*group.size();
    for(auto &cnt:state)for(auto &col:group){
     auto q=cnt;
     for(int k=1;k<m;k++)if(col[k]&&q[k]<b.rows[k].r)q[k]++;
     next.push_back(std::move(q));
    }
    sort(next.begin(),next.end());next.erase(unique(next.begin(),next.end()),next.end());
    peak=max(peak,int(next.size()));state.swap(next);
   }
   int val=10000;
   for(const auto &cnt:state){
    int h=0;for(int k=1;k<m;k++)h=max(h,b.rows[k].r-cnt[k]);
    val=min(val,h);
   }
   best=max(best,t.r+t.u-max(b.q,alive+val));
   if(best==outer)return best;
  }
  return best;
 }
};
