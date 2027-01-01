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
 for(int a:n.tracks)if(thick[i]?occupied2[a]:board[a].occupied){
  score++;
  if(punish){
   for(int z:puff)if(a+z>=0&&a+z<NN&&guardStamp[a+z]!=tag){
    guardStamp[a+z]=tag;addCost(a+z,board[a].core?65:12);
   }
   int u=NN+pos(a);
   for(int z:wide)if(u+z<3*N&&guardStamp[u+z]!=tag){
    guardStamp[u+z]=tag;addCost(u+z,20);
   }
  }
 }
 for(int a:n.holes)if(board[NN+a].occupied){
  score+=10;
  if(punish)for(int z:wide){
   addCost(NN+a+z,78);addCost(a+z,14);addCost(a+N+z,14);
  }
 }
 update(n,1);return score;
}
