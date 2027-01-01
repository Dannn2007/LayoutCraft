"""macOS native editor bridge. Only address the PCB Editor instance launched for this scratch file."""
from pathlib import Path
import ctypes as C
import json,os,subprocess,time,sys
from ctypes import c_void_p as ptr,c_char_p as string,c_long as lng,c_int as integer
AX=C.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
CF=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
def api(lib,name,ret,*types):
    f=getattr(lib,name)
    f.argtypes=types
    f.restype=ret
    return f
app=api(AX,'AXUIElementCreateApplication',ptr,integer)
trusted=api(AX,'AXIsProcessTrusted',C.c_bool)
make=api(CF,'CFStringCreateWithCString',ptr,ptr,string,integer)
get=api(AX,'AXUIElementCopyAttributeValue',integer,ptr,ptr,C.POINTER(ptr))
cnt=api(CF,'CFArrayGetCount',lng,ptr)
at=api(CF,'CFArrayGetValueAtIndex',ptr,ptr,lng)
read=api(CF,'CFStringGetCString',C.c_bool,ptr,string,lng,integer)
action=api(AX,'AXUIElementPerformAction',integer,ptr,ptr)
typeid=api(CF,'CFGetTypeID',lng,ptr)
stringid=api(CF,'CFStringGetTypeID',lng)()
arrayid=api(CF,'CFArrayGetTypeID',lng)()
boolean=api(CF,'CFBooleanGetValue',C.c_bool,ptr)
def key(k):return make(None,k.encode(),0x08000100)
def attr(n,k):
    v=ptr()
    if n and get(n,key("AX"+k),C.byref(v))==0:return v.value
def title(n,k="Title"):
    x=attr(n,k)
    if not x or typeid(x)!=stringid:return ''
    s=C.create_string_buffer(4096)
    return s.value.decode() if read(x,s,len(s),0x08000100) else ''
def kids(n,k='Children'):
    a=attr(n,k)
    return [at(a,i) for i in range(cnt(a))] if a and typeid(a)==arrayid else []
def press(n):
    if not n or action(n,key('AXPress')):raise RuntimeError('Editor action unavailable')
def launch(file):
    exe=Path('/Applications/KiCad/KiCad.app/Contents/Applications/pcbnew.app/Contents/MacOS/pcbnew')
    profile=file.parent/'profile'
    v=profile/'10.0'
    v.mkdir(parents=True,exist_ok=True)
    for cfg,version in [('kicad_common',6),('kicad',0),('pcbnew',5)]:
        f=v/(cfg+'.json')
        if not f.exists():f.write_text(json.dumps({"meta":{"version":version},"do_not_show_again":{"update_check_prompt":True,"data_collection_prompt":True}}))
    (v/'design-block-lib-table').write_text('(design_block_lib_table (version 7))')
    (v/'sym-lib-table').write_text('(sym_lib_table (version 7))')
    (v/'fp-lib-table').write_text('(fp_lib_table (version 7))')
    env={k:os.environ[k] for k in ['PATH','USER','HOME','TMPDIR','LANG','LOGNAME'] if k in os.environ}
    env.update(KICAD_CONFIG_HOME=str(profile),KICAD_CACHE_HOME=str(profile/'cache'),KICAD_DOCUMENTS_HOME=str(profile/'docs'))
    return subprocess.Popen([str(exe),str(file)],cwd=file.parent,env=env,stdout=open(file.parent/'editor.log','wb'),stderr=subprocess.STDOUT)

def menu(appref,labels):
    for m in kids(attr(appref,'MenuBar')):
        if title(m) not in ('编辑','Edit','文件','File','编辑(&E)','文件(&F)'):continue
        for section in kids(m):
            for item in kids(section):
                if title(item) in labels:return item
    return None

def wait_for(proc,test,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if proc.poll() is not None:raise RuntimeError('Isolated editor exited '+str(proc.returncode))
        value=test()
        if value:return value
        time.sleep(.16)
    raise TimeoutError('No matching KiCad state in dedicated instance')

def update(file):
    from hashlib import sha256
    file=Path(file).resolve()
    if file.name!='lc_native.kicad_pcb' or file.is_symlink():raise ValueError('Only scratch input')
    if not trusted():raise RuntimeError('Native editor automation unavailable')
    original=file.read_bytes()
    proc=launch(file)
    h=app(proc.pid)
    log=dict(pid=proc.pid,input_sha256=sha256(original).hexdigest(),editor=proc.args[0])
    windows=lambda:kids(h,'Windows')
    def editor():
        return next((w for w in windows() if file.stem in title(w)),None)
    def run(labels):
        def enabled():
            item=menu(h,labels)
            value=attr(item,'Enabled')
            if value and boolean(value):return item
        x=wait_for(proc,enabled,6)
        log.setdefault('actions',[]).append(title(x))
        press(x)
    try:
        def ready():
            for win in windows():
                if title(win) in ("KiCad 配置","Configure KiCad","KiCad Setup") and not log.get('wizard_dismissed'):
                    button=next((q for q in kids(win) if title(q).startswith(('取消','Cancel'))),None)
                    if button:
                        log['wizard_dismissed']=True
                        action(button,key("AXPress"))
                    return None
            return editor()
        w=wait_for(proc,ready,18)
        log['window']=title(w)
        run(['更新所有调整规则','Update All Tuning Patterns','更新所有调长图案'])
        wait_for(proc,lambda:'*' in title(editor()),6)
        run(['保存','Save'])
        wait_for(proc,lambda:editor() and '*' not in title(editor()) and file.exists() and file.read_bytes()!=original,8)
        log['output_sha256']=sha256(file.read_bytes()).hexdigest()
        log['status']='saved'
        return log
    finally:
        if proc.poll() is None:
            log['window_titles']=[title(w) for w in windows()]
            if editor() and '*' not in title(editor()):
                action(attr(editor(),'CloseButton'),key("AXPress"))
            try:proc.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                # Only the child process on the disposable copy, never any existing document.
                proc.terminate()
                try:proc.wait(timeout=2)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
        (file.parent/'native-action.json').write_text(json.dumps(log,ensure_ascii=False,indent=2))

if __name__=="__main__":
    print(json.dumps(update(Path(sys.argv[1])),ensure_ascii=False))

