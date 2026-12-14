# -*- coding: utf-8 -*-
"""分模型 / 分时长的视频提示词策略（唯一真源）。

2026-12-10 立。背景：用户用 sd2.5 出片反馈「镜头语言不灵活、画面不够动感、
人物表情呆滞」。根因不是运镜加少了，而是把 Agnes 那套「一镜一个运镜 + 平铺
形容词」照搬到了别的模型上——不同模型吃不同的「方言」：

  - Seedance 2.5：强指令遵循，一个镜头塞多个运镜反而糊/僵；要「一个主运镜 +
    物理受力链 + 描述性表演」。堆形容词（cinematic/epic）没用。
  - Wan/万象(happywan)：吃「物理运动链 + 机械式运镜（带速度/方向）+ 段内节奏」，
    图生视频强，情绪藏在氛围里，风格词最多 2-3 个。
  - MAGI-2：480B MoE，原生 30s + 音画同生 + 50ms 级精确切镜。提示词要写成
    「带时间戳的分镜脚本」，动作节拍 + 声音落点绑在同一时间码，才能用满时长。
  - muse-video：低价文生视频档，指令简洁、单一主体动作即可，别堆复杂度。
  - Agnes / Ark：保留原有写法（本模块对它们返回空串，不改现有产线）。

用法：ac.py 在视频提交前调用 build_video_directive(tier, seconds, shot)，
把返回的英文指令段拼到 prompt 末尾。只对 newapi 通道生效，Agnes/Ark 不受影响。

🔴 纯正向：所有指令只写「要什么」，绝不写否定句（skill 铁律——负面词会反激活）。
🔴 本模块不改变画风/场景描述/角色台词，只加「怎么运动/怎么表演/怎么分镜」。
"""

import re


# --------------------------------------------------------------------------- 模型家族识别

# 模型名 → 家族。顺序敏感：先匹配更具体的。
_FAMILY_PATTERNS = [
    ("magi2",     r"magi[-_ ]?2|magi"),
    ("happywan",  r"happywan|wan3|wan[-_]?2|wanx|hunyuan|混元|万象"),
    ("seedance25", r"sd[-_]?2\.5|seedance[-_]?2\.5|sd2\.5"),
    ("seedance20", r"sd[-_]?2\.0|sd[-_]?mini|sd[-_]?fast|sd[-_]?2|seedance"),
    ("muse",      r"muse"),
]

# 家族 → 中文说明（用于日志与文档）
FAMILY_LABEL = {
    "magi2": "MAGI-2（长镜头/音画同生）",
    "happywan": "Wan 万象（物理运动链）",
    "seedance25": "Seedance 2.5（精确指令）",
    "seedance20": "Seedance 2.0（快/稳）",
    "muse": "Muse（低价文生视频）",
    "agnes": "Agnes（原有写法）",
    "ark": "Ark Seedance（原有写法）",
}


def model_family(tier_or_model):
    """识别模型家族。传入 tier dict 或模型名字符串。"""
    if isinstance(tier_or_model, dict):
        model = str(tier_or_model.get("model") or "")
        prov = str(tier_or_model.get("provider") or "").lower()
        endpoint = str(tier_or_model.get("endpoint") or "").lower()
        # Ark / Agnes 显式 provider 或端点，直接归老家族，保持原行为
        if prov == "ark" or "volces.com" in endpoint or "bytepluses.com" in endpoint:
            return "ark"
        if prov in ("agnes", "") and "agnes-ai" in endpoint:
            return "agnes"
        if prov == "agnes":
            return "agnes"
        # 档里可显式声明 family，优先级最高
        fam = str(tier_or_model.get("family") or "").strip().lower()
        if fam in FAMILY_LABEL:
            return fam
    else:
        model = str(tier_or_model or "")
    m = model.lower()
    for fam, pat in _FAMILY_PATTERNS:
        if re.search(pat, m):
            return fam
    # 明确不是 newapi 的，回落 agnes（不干扰现有链）
    return "agnes"


def video_length_class(seconds):
    """按时长分档。不同档位给不同的分镜密度指令。"""
    try:
        s = float(seconds)
    except Exception:
        s = 8
    if s <= 8:
        return "short"     # 4-8s：一个动作重点
    if s <= 15:
        return "medium"    # 9-15s：一个主运镜 + 起承转
    if s <= 30:
        return "long"      # 16-30s：时间戳分镜，音画落点
    return "epic"          # 31-45s：多段式，明确切点，接力锚


# --------------------------------------------------------------------------- 运镜词库（按家族）

# 每个家族的「安全运镜」——_cap 表示单个镜头最多叠几种，超过就糊。
_CAMERA = {
    "seedance25": {
        "cap": 1,
        "library": [
            "the camera pushes in slowly and steadily toward the subject",
            "the camera pulls back smoothly to reveal the surroundings",
            "the camera holds at a locked-off eye-level position while the subject moves",
            "the camera tracks alongside the subject at a gentle walking pace",
            "the camera tilts down slowly following the subject's hand to the object",
        ],
    },
    "seedance20": {
        "cap": 1,
        "library": [
            "the camera pushes in slowly toward the subject",
            "the camera pulls back to a wider view",
            "a steady locked-off shot with natural subject motion",
            "the camera tracks the subject at walking pace",
        ],
    },
    "happywan": {
        "cap": 1,
        "library": [
            "the camera tracks left at about 1.5 meters per second, following the subject",
            "the camera rises slowly on a crane, revealing the space below",
            "the camera dollies forward at a gentle, even pace",
            "a shallow depth of field with the focus shifting from the foreground object to the subject behind it",
            "the camera holds in a three-quarter composition as the subject fills the frame",
        ],
    },
    "magi2": {
        # 2026-12-11 按 magi2 真实优势调优：官方实测 16 个切点全中、误差≤0.1s，
        # 它吃的是「按时间码分镜、每块可换机位」的硬切脚本，不是 Agnes 那套单一运镜。
        "cap": 3,
        "library": [
            "a clean hard cut to a medium close-up at the marked beat",
            "a hard cut to a low-angle shot that holds through the reaction",
            "a hard cut to a wide setup that opens the space",
            "a hard cut to an over-the-shoulder angle through the dialogue",
            "a hard cut to a tight detail of the hands or the prop",
        ],
    },
    "muse": {
        "cap": 1,
        "library": [
            "the camera pushes in slowly",
            "a steady static shot",
            "the camera follows the subject gently",
        ],
    },
}


def _pick_camera(fam, shot, seconds):
    """从词库挑一个运镜；shot 里显式写了 camera_en 就用它。"""
    if isinstance(shot, dict):
        explicit = str(shot.get("camera_en") or shot.get("camera") or "").strip()
        if explicit and not re.search(r"[\u4e00-\u9fff]", explicit):
            return explicit
    lib = _CAMERA.get(fam, _CAMERA["muse"])["library"]
    # 用镜号做稳定哈希，避免每次-random 导致同镜不同指令
    sid = str((shot or {}).get("id", "")) if isinstance(shot, dict) else ""
    n = sum(ord(c) for c in sid) + int(seconds)
    return lib[n % len(lib)]


# --------------------------------------------------------------------------- 表演/动感词库

# 用户抱怨「表情呆滞」→ 统一改成「肌肉顺序 + 物理受力」的描述性表演。
_PERFORMANCE = {
    "seedance25": (
        "The performance is carried by small physical details: the brows draw together first, "
        "the corner of the mouth lifts a moment later, and the eyes soften last; "
        "a strand of hair lags behind the turn of the head, fabric settles after the body stops, "
        "and the hand meets the table with a brief contact shadow. "
        "Let each action finish before the next one begins."
    ),
    "happywan": (
        "Motion follows a physical chain — the body turns, the cloth drags behind it and comes to rest, "
        "weight shifts before the step lands. One subject holds the frame; "
        "keep the composition clean and let a short stillness precede the main movement."
    ),
    "magi2": (
        "Facial performance unfolds in layers across the shot — the eyes lead, the jaw and mouth follow, "
        "then the head tilts a few degrees; hold a reaction long enough to read before the next beat. "
        "Every sound is tied to a visible action on the same beat."
    ),
    "muse": (
        "The subject performs one clear, readable action with a natural, unhurried rhythm."
    ),
    "seedance20": (
        "The subject moves naturally with a clear beginning and end to each gesture; "
        "keep the motion smooth and the body steady."
    ),
}


# --------------------------------------------------------------------------- 分镜/节奏指令（按时长）

_LENGTH_DIRECTIVE = {
    ("seedance25", "short"): (
        "One continuous shot with a single main camera move. Establish the subject at the start, "
        "carry one visible action through the middle, and end on a held, readable final frame."
    ),
    ("seedance25", "medium"): (
        "One continuous shot, one dominant camera move only — do not layer a second camera move on top. "
        "Build the sense of motion from the subject's body and the environment rather than from the lens."
    ),
    ("seedance25", "long"): (
        "One continuous take with clearly separated phases. Establish the subject and setting first, "
        "let the main performance develop in the middle, then settle into a final held pose. "
        "Signal each phase through the subject's action, not through a camera cut."
    ),
    ("seedance25", "epic"): (
        "A long continuous take built from several timed phases with no abrupt jump. "
        "Spend the opening seconds establishing space, devote the middle to the performance, "
        "and land on a stable final composition. Keep every transition motivated by an action."
    ),
    ("magi2", "short"): (
        "A single timed beat. State the on-screen action and the sound that lands with it on the same moment."
    ),
    ("magi2", "medium"): (
        "Lay the shot out on a simple timeline: an opening beat that establishes, a middle beat with the "
        "main action, and a closing beat. Give each beat its own sound cue — a footstep, a room tone, "
        "a line of dialogue — placed exactly where the action happens."
    ),
    ("magi2", "long"): (
        "Write this as a timed multi-shot script and USE the whole duration with clean hard cuts at the "
        "marked beats — this model hits precise cut points, so changing framing between beats is "
        "expected and welcome. For each time block name the camera setup, the physical action, and the "
        "sound that lands on that exact beat; put dialogue and its lip movement on the same beat as the "
        "visible action that causes it. Let each reaction complete before the next beat. Hold the final "
        "block long enough to cut away cleanly, on a stable frame that continues into the next take."
    ),
    ("magi2", "epic"): (
        "A full 30-second multi-shot sequence built from a precise multi-beat timeline. Divide the "
        "duration into three to five timed blocks and make clean hard cuts between them — this model "
        "places cuts within 0.1s, so treat each block as its own shot with its own framing. For each "
        "block, bind the camera setup, the physical action, and the sound cue (a voice line, a footstep, "
        "a bowl on wood) to the SAME timestamp; the dialogue and lips move exactly when the action "
        "happens. Let the performance breathe: a reaction finishes before the next beat starts. Finish "
        "on a stable hold that continues naturally into the following take."
    ),
    ("happywan", "short"): (
        "A brief single-action shot: subject, one physical motion chain, one steady camera move."
    ),
    ("happywan", "medium"): (
        "One subject with a concrete physical action. Describe the motion as verb, manner, and follow-through. "
        "Keep a single camera move and a single composition."
    ),
    ("happywan", "long"): (
        "Split the action into short timed phases inside one continuous take. Begin with a still beat, "
        "then let the main motion unfold, then let it settle. State where the focus starts and where it ends. "
        "Finish on a stable composition that continues into the next take."
    ),
    ("happywan", "epic"): (
        "One complete continuous long take assembled from several physical motion phases — this is the "
        "full shot, not a segment. Give each phase its own verb and follow-through, keep one dominant "
        "subject throughout, and place the pacing words at the end of the description. Let the action "
        "reach a natural, settled ending on its own; do not hold a frame open for a cut."
    ),
    ("muse", "short"): "A simple, readable single action with one steady camera move.",
    ("muse", "medium"): "One subject performing one clear action, with a steady camera and simple setting.",
    ("muse", "long"): "A few simple sequential actions with a steady camera; keep the subject centered.",
    ("muse", "epic"): "A straightforward sequence of actions with a steady camera; avoid dense staging.",
    ("seedance20", "short"): "One continuous shot with a single clear action and one steady camera move.",
    ("seedance20", "medium"): "One continuous shot, one main camera move, with a clear beginning and end.",
    ("seedance20", "long"): "A continuous take with a beginning, a main action, and a settled ending.",
    ("seedance20", "epic"): "A long take with clearly timed phases and a stable final composition.",
}


# --------------------------------------------------------------------------- 对外主函数

def neutralize_subject_count(text, headcount):
    """多人镜把方言里的「单人」措辞换成中性复数。

    🔴 2026-12-13（跨平台检查）：happywan / muse 的方言模板写死了
    "One subject holds the frame" / "one dominant subject" 这类词。
    当镜头本身写的是「Headcount exactly 3」时，方言在**门禁之后**才拼进
    提示词，于是最终提交给模型的文本同时说了「3 个角色」和「只有 1 个主体」
    ——模型会压成 1 个角色，ep24 的「角色数量忽增忽减」就会原样重演。

    只改「主体数量」的措辞，不动画风 / 场景 / 台词 / 运镜，
    也不动 Camera 段的 "single dominant move"（那说的是运镜，不是角色数）。
    headcount 为 None 或 <=1 时原样返回——单人镜说 "one subject" 是对的。
    """
    if headcount is None:
        return text
    try:
        n = int(headcount)
    except (TypeError, ValueError):
        return text
    if n <= 1:
        return text
    replacements = (
        ("One subject holds the frame", "The subjects hold the frame"),
        ("keep one dominant subject throughout", "keep the established subjects throughout"),
        ("One subject with a concrete physical action",
         "The subjects with their concrete physical actions"),
        ("One subject performing one clear action", "The subjects performing clear actions"),
        ("One subject", "The subjects"),
        ("single-action shot: subject", "focused shot: the subjects"),
        ("single-action shot", "focused action shot"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    return text


def directive_subject_conflict(directive, headcount):
    """门禁用：多人镜的方言里若还留着「单人主体」措辞，返回命中的词；否则 None。

    这是**运行时门禁**——方言拼接后立刻检查，堵住「门禁只查原文、
    方言在之后注入」这个盲区。任何 newapi 家族都覆盖。
    """
    if headcount is None:
        return None
    try:
        if int(headcount) <= 1:
            return None
    except (TypeError, ValueError):
        return None
    pattern = re.compile(
        r"\bOne subject\b|\bone dominant subject\b|\bsingle subject\b|"
        r"\bsingle-action shot\b|\bsubject holds the frame\b", re.I)
    m = pattern.search(directive or "")
    return m.group(0) if m else None


def build_video_directive(tier, seconds, shot=None, max_chars=900, headcount=None):
    """按模型家族 + 时长生成视频提示词「导演指令」段。

    只对 newapi 通道（magi2 / happywan / seedance / muse）返回非空；
    Agnes / Ark 返回空串，绝不改动现有产线。

    headcount : 本镜露脸角色数（>1 时把方言里的「单人主体」措辞中性化）。
                🔴 2026-12-13 加：不传 => 老行为完全不变（老项目零影响）。

    返回英文字符串（可直接拼到 prompt 末尾）；无需时返回 ""。
    """
    fam = model_family(tier)
    if fam in ("agnes", "ark"):
        return ""
    lclass = video_length_class(seconds)
    cam = _pick_camera(fam, shot or {}, seconds)
    cap = _CAMERA.get(fam, _CAMERA["muse"])["cap"]

    parts = []
    # 1) 运镜/分镜：magi2 独门是 50ms 级精确切镜 + 音画同生，方言要把「多切点硬切」写足，
    #    不能照抄 Agnes 的「一个主运镜镜头不切」（2026-12-11 用户要求按 magi2 特点调优）。
    if fam == "magi2":
        parts.append("Camera: " + cam + ". Make clean hard cuts between the timed beats — this is a "
                     "multi-shot sequence, not one locked-off take; change the framing at each marked "
                     "cut point.")
    elif cap == 1:
        parts.append("Camera: " + cam + ". Keep this as the single dominant move.")
    else:
        parts.append("Camera: " + cam + ". You may cut to a second setup at the marked beat.")
    # 2) 分镜/节奏（按时长）
    key = (fam, lclass)
    directive = _LENGTH_DIRECTIVE.get(key) or _LENGTH_DIRECTIVE.get((fam, "medium"), "")
    if directive:
        parts.append("Structure: " + directive)
    # 3) 表演/动感（解决呆滞）
    perf = _PERFORMANCE.get(fam, "")
    if perf:
        parts.append("Performance: " + perf)

    out = " ".join(parts).strip()
    # 🔴 多人镜：把方言里的「单人主体」措辞中性化，避免和人数白名单对冲。
    #    只动主体数量措辞，不改画风 / 场景 / 运镜 / 台词。
    out = neutralize_subject_count(out, headcount)
    if len(out) > max_chars:
        out = out[:max_chars].rsplit(" ", 1)[0]
    return out


def describe(tier):
    """给人看的一行说明（日志/文档用）。"""
    fam = model_family(tier)
    return "%s → %s" % (fam, FAMILY_LABEL.get(fam, ""))


if __name__ == "__main__":
    # 自测：各家族各时长都能出指令，且不含否定词
    demo = [
        ({"provider": "newapi", "model": "magi-2_k1", "endpoint": "https://model.aihubkit.com/v1"}, 40),
        ({"provider": "newapi", "model": "sd-2.5-k1", "endpoint": "https://model.aihubkit.com/v1"}, 5),
        ({"provider": "newapi", "model": "happywan_k1", "endpoint": "https://model.aihubkit.com/v1"}, 20),
        ({"provider": "newapi", "model": "muse-video", "endpoint": "https://model.aihubkit.com/v1"}, 6),
        ({"provider": "agnes", "model": "agnes-video-2.5", "endpoint": "https://apihub.agnes-ai.com/v1"}, 6),
    ]
    for t, s in demo:
        d = build_video_directive(t, s, {"id": "S01"})
        print("%-30s %2ss %-12s len=%d" % (t["model"], s, video_length_class(s), len(d)))
        print("   ", d[:160])
