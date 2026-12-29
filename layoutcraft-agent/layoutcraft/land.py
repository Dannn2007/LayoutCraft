"""Narrow alternate land-pattern check. No part substitutions or height claims."""
from pathlib import Path
import re,subprocess
from .project import digest,bridge,sha

FAMILY="Package_TO_SOT_SMD:"
PAIR=(FAMILY+"SOT-23-6",FAMILY+"TSOT-23-6")
APPROVED="e683706d363476007c795942ba52ae980607b1d3fbb4962e7e9129f316bbf4c2"

def drawing(text):
    # Compare the complete manufacturing drawing including pads, mask, paste,
    # silk, courtyard and local overrides. Only top-level annotations may differ.
    stack=[]
    roots=[]
    for t in re.findall(r'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+',text):
        if t=='(':
            node=[]
            (stack[-1] if stack else roots).append(node)
            stack.append(node)
        elif t==')':
            if not stack:raise ValueError("unbalanced")
            stack.pop()
        elif stack:stack[-1].append(t)
        else:raise ValueError("extra atom")
    if stack or len(roots)!=1 or roots[0][0]!='footprint':raise ValueError("bad footprint")
    def clean(node):
        if not isinstance(node,list):return node
        return [clean(x) for x in node if not (isinstance(x,list) and x[0]=='uuid')]
    rows=[clean(x) for x in roots[0][2:] if x[0] not in ('model','descr','tags','property','generator','version')]
    if sum(x[0]=='pad' for x in rows)!=6:raise ValueError("unexpected pad count")
    return digest(rows)

def geometry(item):
    return digest(dict(bbox=item['bbox'],pads=sorted(item['pads'],key=lambda p:p['pin'])))

def evidence(it,doc,root):
    if (it['fp'],doc['footprint'])!=PAIR or doc.get('mpn')!='TPS54302DDCR' or not root:return None
    try:
        paths=[Path(root)/(key.split(':')[0]+'.pretty')/(key.split(':')[1]+'.kicad_mod') for key in PAIR]
        hashes=list(map(sha,paths))
        if any(drawing(p.read_text())!=APPROVED for p in paths):return None
        both=bridge('describe',items={key:dict(fp=key) for key in PAIR},libroot=str(root))
        shape=geometry(it)
        if any(geometry(both[key])!=shape for key in PAIR) or hashes!=list(map(sha,paths)):return None
        return dict(scope='2D land pattern only',source=PAIR[0],target=PAIR[1],files=hashes,
                    drawing=APPROVED,geometry=shape,height_verified=False)
    except (RuntimeError,OSError,KeyError,TypeError,ValueError,IndexError,subprocess.TimeoutExpired):
        return None
