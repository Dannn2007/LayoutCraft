"""Small read-only electrical prompts. Reference examples are relationships, never board data."""

def _ti(section, code):
    return f"https://www.ti.com/lit/{section}/{code}/{code}.pdf"


_ST = "https://www.st.com/resource/en/application_note/"
_ADI = "https://www.analog.com/media/en/training-seminars/tutorials/"
# type, applicable subject, manufacturer PDF. The part/package still needs verification.
REFERENCES = {
    "an2586": ("note", "STM32F10xxx", _ST+"an2586-stm32-hardware-design-guidelines-stmicroelectronics.pdf"),
    "an2867": ("note", "STM8 / STM32 oscillators", _ST+"an2867-oscillator-design-guide-for-stm8afals-and-stm32-microcontrollers-stmicroelectronics.pdf"),
    "mt101": ("note", "local decoupling", _ADI+"MT-101.pdf"),
    "mt031": ("note", "converter grounding", _ADI+"MT-031.pdf"),
    "slla414a": ("note", "signal conditioners / USB hubs", _ti("an","slla414a")),
    "snva886": ("note", "automotive buck EMI", _ti("an","snva886")),
    "snva731": ("note", "boost", _ti("an","snva731")),
    "slva959b": ("note", "motor drivers", _ti("an","slva959b")),
    "slvuao5a": ("evm", "TPS63070EVM-693", _ti("ug","slvuao5a")),
    "snvu547": ("evm", "LM5176", _ti("ug","snvu547")),
    "slvub79a": ("evm", "DRV8353Rx", _ti("ug","slvub79a")),
    "sbau203": ("evm", "ADS1x20", _ti("ug","sbau203")),
}
# Match a part stem only at the beginning of a manufacturer part or value token.
PARTS = {
    "tps63070": ("buck_boost","slvuao5a"),
    "lm5176": ("buck_boost","snvu547"),
    "tps54302": ("buck","snva886"),
    "lm2596": ("buck","snva886"),
    "lm5145": ("buck","snva886"),
    "drv8874": ("h_bridge","slva959b"),
    "drv8353": ("bldc","slvub79a"),
    "ads1220": ("analog","sbau203"),
    "ads1120": ("analog","sbau203"),
}
for _key in PARTS:
    REFERENCES[_key]=("datasheet",_key.upper(),f"https://www.ti.com/lit/ds/symlink/{_key}.pdf")


def _card(focus, pattern, tradeoff, verify, sources, terms):
    return dict(focus=focus, example=pattern, tradeoff=tradeoff, verify=verify,
                references=sources.split(), terms=terms.split("|"))


# Examples describe a question to check against the actual topology. No limits or poses.
CARDS = {
    "mcu": _card("按供电域找电源脚、地脚、复位和启动状态",
        "逐对看 VDD/VSS 的局部储能，再追 VDDA、复位与启动拉阻的参考地。",
        "缩短总供电路径仍可能让某一对供电脚共用狭窄回流。",
        "逐对查真实焊盘与地铜，结合上电、复位要求核对最差一支。",
        "an2586 mt101","power supply|reset|decoupling"),
    "crystal": _card("区分无源晶体、外部时钟和有源振荡器",
        "无源晶体沿 OSC_IN、OSC_OUT 和负载电容回地查完整路径。",
        "两脚靠近仍可能引入邻近开关节点耦合、杂散电容或跨层。",
        "核对同层约束、负载与起振裕量，缺晶体参数时保留未知。",
        "an2867","layout|load capacitance|gain margin"),
    "decoupling": _card("确认电容服务的具体引脚和瞬态负载",
        "电容正端 → 负载供电脚，负载回流脚 → 电容负端。共网不保证分工。",
        "只缩短去程可能让回程绕行。大容量储能和高频旁路职责可能不同。",
        "看供回两段铜、共用阻抗与同一负载阶跃的瞬态变化。",
        "mt101","decoupling|inductance|placement"),
    "analog": _card("定位传感器、高阻端、基准和实际采样窗口",
        "从输入滤波到采样脚，分别追踪信号源参考端、ADC 参考端与功率回流。",
        "低频测量仍可能受 PWM 共阻抗或采样瞬间串扰影响。",
        "用声明的误差预算比较地差，另查输入建立时间、带宽和参考噪声。",
        "mt031 sbau203","grounding|reference|layout"),
    "differential": _card("逐条有效连接路径核对差分端点和边沿",
        "连接器 → 保护器件 → 收发器。可翻转接口按两种插向分别检查。",
        "局部蛇形可改善偏差，也可能挤占间距、改变参考面或产生自耦。",
        "先看连续参考、支路和换层，再按协议评估时延偏差与阻抗证据。",
        "slla414a","differential|return path|skew"),
    "buck": _card("对比开通和续流状态，找变化最快的电流路径",
        "辨认输入陶瓷电容、上下管或续流二极管、功率地共同围出的回路。",
        "缩短电感引线仍可能拉长输入换流回路，扩大 SW 对反馈的耦合。",
        "复核输入供回两段、开关铜与反馈取样位置，区分压降和开关噪声。",
        "snva886","input capacitor|layout|switch node"),
    "boost": _card("找升压输出侧的换流路径",
        "核对主开关、整流支路和输出高频电容负端的闭合路径。",
        "为压缩输入路径移动输出电容，可能增加换流寄生。",
        "核对输出两端、反馈回流和输入峰值电流，端口仿真不证明环路稳定。",
        "snva731","output capacitor|layout|current loop"),
    "buck_boost": _card("识别具体拓扑，分降压、升压和过渡工况",
        "四开关例子同时追踪输入与输出局部回路、电感两端开关节点及反馈参考。",
        "只优化某一侧回路可能恶化另一模式，外置 MOS 与集成桥的约束不同。",
        "分别核查两侧供回铜和敏感线，按工作范围检查跨模式风险。",
        "slvuao5a snvu547","layout|input capacitor|output capacitor|ground"),
    "h_bridge": _card("区分正反驱动、制动和续流",
        "逐状态追踪 VM 储能、导通桥臂、负载、回流与电流检测参考端。",
        "电机端走线更短可能增加共享地差，制动还有母线回灌风险。",
        "核查两方向瓶颈、采样参考和储能，独立评估回灌与热。",
        "slva959b","layout|bulk capacitance|current sense"),
    "bldc": _card("按半桥还原换流、栅极驱动与相电流采样",
        "逐相看母线旁路与桥臂，分清栅极回流、分流器取样和功率铜。",
        "相间对称仍可能留下单相狭窄回路或采样地弹。",
        "比较最差相，核查开关边沿耦合、采样窗口、损耗和热验证缺口。",
        "slva959b slvub79a","gate drive|current sense|layout"),
    "power": _card("从电源入口追到负载再回到源端",
        "分别标出持续电流、脉冲电流、共用窄颈和参考地。",
        "低直流压降仍可能伴随瞬态跌落，几何最短也可能遇到并流瓶颈。",
        "按声明电流与容许压差查供回铜，瞬态另用匹配端口和负载阶跃。",
        "mt101 mt031","power supply|ground|impedance"),
}


def _texts(values, count, size):
    return (isinstance(values,list) and len(values)<=count and
            all(isinstance(v,str) and 0<len(v.strip()) and len(v)<=size for v in values))


def _read_card(path):
    import json, re
    from .review_research import allowed
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}",path.stem) or path.stem in CARDS:
        raise ValueError("invalid or reserved name")
    if path.is_symlink() or not path.is_file() or path.stat().st_size>16384:
        raise ValueError("expected a regular JSON file up to 16 KiB")
    def unique(pairs):
        if len(dict(pairs))!=len(pairs):raise ValueError("duplicate key")
        return dict(pairs)
    data=json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=unique)
    json.dumps(data,ensure_ascii=False,allow_nan=False).encode("utf-8")
    main=("focus","example","tradeoff","verify")
    if (not isinstance(data,dict) or set(data)-set(main)-{"match","notes","terms","sources"}
            or not _texts([data.get(k) for k in main],4,320)):
        raise ValueError("expected focus, example, tradeoff, verify and documented optional keys")
    if not _texts(data.get("match",[]),12,64) or any(len(v.strip())<3 for v in data.get("match",[])):
        raise ValueError("use specific part names or phrases")
    if not _texts(data.get("notes",[]),6,420) or not _texts(data.get("terms",[]),6,75):
        raise ValueError("invalid notes or PDF search phrases")
    sources=data.pop("sources",[])
    if not isinstance(sources,list) or len(sources)>4:raise ValueError("up to four sources")
    refs={}
    for i,source in enumerate(sources,1):
        if (not isinstance(source,dict) or set(source)!={"title","url"}
                or not _texts([source["title"]],1,170) or not isinstance(source["url"],str)
                or not allowed(source["url"])):
            raise ValueError("use a title and an allowed official PDF URL")
        refs[f"{path.stem}.{i}"]=["user_reference",source["title"],source["url"]]
    return dict(data,references=list(refs)),refs


def snapshot():
    """Load data once at session creation, never scan the board's input directory."""
    from pathlib import Path
    folder=Path(__file__).resolve().parent.parent/"module-guides"
    cards,refs,skipped={},{},[]
    if folder.is_symlink():return dict(cards={},references={},skipped=[["module-guides","symlink"]])
    for path in sorted(folder.glob("*.json")):
        try:
            card,documents=_read_card(path)
        except (OSError,ValueError,RecursionError) as exc:
            reason=str(exc) if type(exc) is ValueError else type(exc).__name__
            skipped.append([path.name[:64],reason[:96]])
            continue
        cards[path.stem]=card
        refs.update(documents)
    return dict(cards=cards,references=refs,skipped=skipped)


def library(w):
    extra=getattr(w,"manifest",{}).get("module_guides",{})
    return CARDS|extra.get("cards",{}),REFERENCES|extra.get("references",{})
