"""Official PDF retrieval, bounded page discovery and reproducible, reviewed TI extractions."""
from pathlib import Path
from hashlib import sha256
import json,re,time,urllib.request,subprocess,sys
from .project import digest

DS="https://www.ti.com/lit/ds/symlink/"
EVM="https://www.ti.com/lit/ug/slvuap9b/slvuap9b.pdf"
MAX_BYTES=16*1024*1024
CACHE=Path(__file__).resolve().parents[1]/"datasheets/extracted"
# Approval pins both the PDF and the extracted facts, not just fields asserted by a cache file.
CATALOG={
    "TPS54302DDCR":dict(family="TPS54302",package="DDC",footprint="TSOT-23-6",
        revision="SLVSDG6C",sha="d81679ba6ba0a366e372ff8184c4e4b6c20383bdad41c90d636b75d097ae51b8",
        reviewed="2a56083e6cf34355ccda98009bda00b52db24e402026b469219fc00590f06f3b"),
    "TLV75533PDBVR":dict(family="TLV755P",package="DBV",footprint="SOT-23-5",
        revision="SBVS320D",sha="1daed9bcd9d5cb772b2e808f2a824259de88ec115cd3d89a257e7ae853614474",
        reviewed="edff9f8bb36a15842e9fc05c42f018fc87f244bf27ec692dd75bfd7049bafe5a")}
EVM_SHA="6b899344dda01d5cc4ddc729b98d11525e66b849a8dd6a6c50e2544a547ce18e"
PART=re.compile(r"[A-Z][A-Z0-9-]{3,35}")
def official(url):
    return bool(re.fullmatch(r"https://www\.ti\.com/lit/(?:ds/symlink/[a-z0-9-]{3,36}|ug/[a-z0-9]{5,16}/[a-z0-9]{5,16})\.pdf",url))

def candidates(mpn,hint=""):
    if not PART.fullmatch(mpn):raise ValueError("Invalid MPN")
    if mpn in CATALOG:return [DS+CATALOG[mpn]["family"].lower()+".pdf"]
    targets=[hint] if official(hint) and hint.startswith(DS) else []
    family=re.sub(r"(?:DBV|DDC|DCK|DGK|DGN|DRL|DQC|RGT|RGW|RGE|DSG|DRC|PW|DRB|D)(?:R|T)?$","",mpn)
    targets.extend(DS+v.lower()+".pdf" for v in (family,mpn) if PART.fullmatch(v))
    return list(dict.fromkeys(targets))[:3]

def fetch(url,deadline):
    if not official(url):raise ValueError("Official PDF URL required")
    # No redirects, credentials, arbitrary source URLs, cookies or board content.
    class FixedOrigin(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args):raise ValueError("PDF redirect refused")
    op=urllib.request.build_opener(FixedOrigin)
    if deadline<=time.monotonic():raise TimeoutError
    if sys.platform=="darwin" and Path("/usr/bin/curl").is_file():
        # Use Apple's certificate store even if a standalone Python lacks CA roots.
        job=subprocess.run(["/usr/bin/curl","-q","--silent","--fail","--proto","=https",
            "--max-time",str(max(0.1,min(14,deadline-time.monotonic()))),"--max-filesize",str(MAX_BYTES),
            url],capture_output=True,timeout=max(0.5,deadline-time.monotonic()+0.5))
        if job.returncode or len(job.stdout)>MAX_BYTES or not job.stdout.startswith(b"%PDF-"):
            raise ValueError("Official PDF unavailable")
        return job.stdout
    req=urllib.request.Request(url,headers={"User-Agent":"LayoutCraft/0.6 PDF reader"})
    with op.open(req,timeout=min(8,deadline-time.monotonic())) as f:
        if f.geturl()!=url or int(f.headers.get("Content-Length","0"))>MAX_BYTES:
            raise ValueError("PDF size or origin")
        buf=bytearray()
        while len(buf)<=MAX_BYTES:
            if time.monotonic()>=deadline:raise TimeoutError
            block=f.read(65536)
            if not block:break
            buf.extend(block)
    if len(buf)>MAX_BYTES or not buf.startswith(b"%PDF-"):raise ValueError("Invalid PDF")
    return bytes(buf)

def normalized(page):
    return " ".join(page.get_text().split())

def require(value):
    if not value:raise ValueError("Document evidence missing or changed")
    return value

def figure(page,ldo):
    """Read label positions within ONE figure, never infer trace geometry from text."""
    n="7-7" if ldo else "7-16"
    cap=require(page.search_for("Figure "+n+"."))[0]
    top=require(page.search_for("Figure 7-6."))[0].y1 if ldo else cap.y0-260
    words=[(w[4],(w[0]+w[2])/2,(w[1]+w[3])/2) for w in page.get_text("words") if top<w[1]<cap.y0-2]
    def label(name,center=None):
        rows=[(x,y) for t,x,y in words if t==name and (center is None or abs(y-center)<25)]
        require(len(rows)==1)
        return rows[0]
    if ldo:
        require("7-7. Layout Example for the DBV Package" in normalized(page))
        a,b=label("1"),label("5")
        axes=["1","5"]
        groups={"cin":"CIN","cout":"COUT"}
    else:
        require("7-16. Board Layout" in normalized(page))
        b=label("VFB")
        a=label("SW",b[1]-26)
        axes=["2","5"]
        groups={"cin":"INPUT","inductor":"INDUCTOR","divider":"FEEDBACK"}
    require(b[0]>a[0])
    sign={role:("left" if label(t)[0]<(a[0]+b[0])/2 else "right") for role,t in groups.items()}
    def side(direction):return " ".join(k.upper() for k,v in sign.items() if v==direction)
    return dict(page=page.number+1,number=n,axis=axes,sides=sign,
                ascii=side("left")+"  | "+axes[0]+" [IC] "+axes[1]+" |  "+side("right"))

def extract(mpn,pdf,evm=None):
    import pymupdf
    c=CATALOG[mpn]
    require(sha256(pdf).hexdigest()==c["sha"])
    ldo=c["package"]=="DBV"
    with pymupdf.open(stream=pdf,filetype="pdf") as doc:
        pin,layout=normalized(doc[2]),normalized(doc[20])
        order=28 if ldo else 25
        table=require(normalized(doc[order-1]))
        require(c["revision"] in pin and "Table 4-1. Pin Functions" in pin and "7.4.1 Layout Guidelines" in layout)
        require(re.search(r"\b"+mpn+r" Active Production SOT-23(?:- THIN)? \("+c["package"]+r"\) \| "+("5" if ldo else "6"),table))
        table=pin.split("Table 4-1. Pin Functions")[1]
        if ldo:
            require("NAME DQN DBV DYD DRV" in table and "close as possible" in layout and "copper planes" in layout)
            pins={i:f for f,i in re.findall(r"\b(EN|IN|GND|NC|OUT) (?:\d|—) (\d) \d ",table)}
            require(pins==dict(zip("12345","IN GND EN NC OUT".split())))
            summary=["输入和输出旁路靠近器件。","考虑铜面散热与热过孔，DBV 不套用裸露散热焊盘的要求。"]
        else:
            pins={i:f for f,i in re.findall(r"\b(BOOT|EN|FB|GND|SW|VIN) (\d) ",table)}
            require(pins==dict(zip("123456","GND SW VIN FB EN BOOT".split())))
            require(all(t in layout for t in ("Kelvin","SW trace","separate VOUT path","feedback loop","close to the device")))
            summary=["输入、输出电容就近，缩短 SW 并核算宽度。","反馈远离开关铜，VOUT 独立取样，反馈地单点回到 GND，避免开关电流经过芯片下方。"]
        diagram=figure(doc[20 if ldo else 21],ldo)
    data=dict(mpn=mpn,manufacturer="Texas Instruments",family=c["family"],package=c["package"],
        footprint="Package_TO_SOT_SMD:"+c["footprint"],revision=c["revision"],url=candidates(mpn)[0],
        sha256=c["sha"],order_page=order,pins=pins,pin_page=3,pin_table="4-1",layout_page=21,
        section="7.4.1",guidance=summary,figure=diagram,conflicts=[])
    if not ldo:
        require(evm and sha256(evm).hexdigest()==EVM_SHA)
        with pymupdf.open(stream=evm,filetype="pdf") as guide:
            text=normalized(guide[12])
            require("TPS54302EVM-716" in text and "SLVUAP9B" in text and "bootstrap capacitor" in text)
            claim=require(re.search(r"trace for SW [^.]+?pin (\d+) connection",text)).group(1)
            data["guide"]=dict(url=EVM,revision="SLVUAP9B",sha256=EVM_SHA,page=13,section="3.1",
                guidance="输入去耦、自举电容及分压电阻贴近芯片。评估板叠层、走线和位号不直接移植。")
            if pins.get(claim)!="SW":
                sw=next(k for k,f in pins.items() if f=="SW")
                data["conflicts"].append(dict(signal="SW",guide_pin=claim,datasheet_pin=sw,
                    resolution="忽略评估板说明的引脚号与换层做法。以手册表 4-1 和原理图核对为准。"))
    return data

def scan(pdf,url,mpn):
    """Discovery for new devices/revisions. Only page references and bounded data, no instructions."""
    import pymupdf
    require(official(url))
    hits={"pins":[],"layout":[],"figures":[],"mpn":[]}
    leads=[]
    cues=[
        ("input_bypass",r"(?:input|bypass|decoupling) capacitor.{0,105}?(?:close|near|directly)|(?:close|near).{0,65}?input capacitor"),
        ("feedback_isolation",r"(?:feedback|\bFB\b).{0,115}?(?:away|noise|shield|separat)"),
        ("switch_area",r"(?:switch(?:ing)? node|\bSW\b).{0,100}?(?:small|short|minimi)"),
        ("return_path",r"(?:ground plane|return path|ground loop)")]
    with pymupdf.open(stream=pdf,filetype="pdf") as doc:
        require(0<len(doc)<=180 and not doc.needs_pass)
        for i,page in enumerate(doc):
            t=normalized(page)[:24000]
            if re.search(r"\b"+re.escape(mpn)+r"\b",t):hits["mpn"].append(i+1)
            if "Pin Functions" in t:hits["pins"].append(i+1)
            if re.search(r"Layout (Guidelines|Example|Recommendations)",t,re.I):
                hits["layout"].append(i+1)
                for topic,expression in cues:
                    if re.search(expression,t,re.I):leads.append(dict(page=i+1,review_topic=topic))
            for num in re.findall(r"Figure (\d+(?:-\d+)?)\.? [^\.]{0,44}?Layout\b",t,re.I):
                row=dict(page=i+1,number=num)
                if row not in hits["figures"]:hits["figures"].append(row)
    return dict(url=url,sha256=sha256(pdf).hexdigest(),topics=leads[:8],pages={k:v[:8] for k,v in hits.items()})

def confirm(data,mpn):
    require(digest(data)==CATALOG[mpn]["reviewed"] and data["mpn"]==mpn)
    return data

def research(mpn,mode="auto",hint="",deadline=None,cache=CACHE):
    urls=candidates(mpn,hint)
    if mode=="off":return dict(status="OFF")
    deadline=deadline if deadline is not None else time.monotonic()+22
    if mode!="online" and mpn in CATALOG:
        path=cache/(mpn+".json")
        if path.is_file():
            try:return dict(status="REVIEWED",source="cache",document=confirm(json.loads(path.read_text()),mpn))
            except (ValueError,KeyError,OSError,TypeError):return dict(status="CACHE_INVALID")
    if mode=="offline":return dict(status="UNAVAILABLE")
    failures=[]
    for url in urls:
        try:
            pdf=fetch(url,deadline)
            if mpn in CATALOG and sha256(pdf).hexdigest()==CATALOG[mpn]["sha"]:
                evm=fetch(EVM,deadline) if mpn=="TPS54302DDCR" else None
                if evm is not None and sha256(evm).hexdigest()!=EVM_SHA:
                    return dict(status="UNREVIEWED_GUIDE",sha256=sha256(evm).hexdigest(),url=EVM)
                return dict(status="REVIEWED",source="online",document=confirm(extract(mpn,pdf,evm),mpn))
            report=scan(pdf,url,mpn)
            return dict(status="UNREVIEWED" if report["pages"]["mpn"] else "FAMILY_ONLY",discovery=report)
        except (OSError,ValueError,ImportError,RuntimeError,subprocess.TimeoutExpired,OverflowError) as exc:
            failures.append(dict(url=url,error=type(exc).__name__))
    return dict(status="UNAVAILABLE",attempts=failures)
