def combine(items):
    nets={}
    for r,it in items.items():
        for k,n in it["pins"].items():nets.setdefault(n,[]).append([r,k])
    return dict(items=items,nets=nets)
def parts(data):
    return combine({r:dict(pins={str(i+1):v[1] for i,v in enumerate(pairs)},
                   functions={str(i+1):v[0] for i,v in enumerate(pairs)},fp="lib:x",value=r)
                  for r,pairs in data.items()})
