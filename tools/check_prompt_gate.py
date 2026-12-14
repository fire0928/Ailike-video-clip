# -*- coding: utf-8 -*-
"""门禁自检：验证「出片前提示词门禁」+「方言运行时门禁」都在正常工作。

不依赖任何具体剧集，全部用内存里造的假数据。发版前跑一次：

    python tools/check_prompt_gate.py

查三件事：
  1. 四平台方言模板：多人镜不得残留「One subject」这类对冲词；
     单人镜不得被误改（老行为保持）。
  2. 中性化只动主体数量措辞，不动画风/运镜/场景（diff 只能落在主体词上）。
  3. 提交链签名：headcount 从 agnes_video_submit 一路透传到 build_video_directive。

2026-12-13 立。起因：ep24 事故 + 跨平台核查发现 happywan/muse 方言的人数对冲。
"""
import os
import sys
import inspect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import model_prompts as mp

TIERS = {
    "happywan": {"provider": "newapi", "model": "happywan_k1",
                 "endpoint": "https://model.aihubkit.com/v1"},
    "muse": {"provider": "newapi", "model": "muse-video",
             "endpoint": "https://model.aihubkit.com/v1"},
    "magi2": {"provider": "newapi", "model": "magi-2_k1",
              "endpoint": "https://model.aihubkit.com/v1"},
    "seedance": {"provider": "newapi", "model": "sd-2.5-k1",
                 "endpoint": "https://model.aihubkit.com/v1"},
    "agnes": {"provider": "agnes", "model": "agnes-video-2.5",
              "endpoint": "https://apihub.agnes-ai.com/v1"},
    "ark": {"provider": "ark", "model": "ep-test",
            "endpoint": "https://ark.cn-beijing.volces.com/api/v3"},
}

ok = True

def report(cond, label, detail=""):
    global ok
    print("[%s] %s%s" % ("PASS" if cond else "FAIL", label,
                          ("  — " + detail) if detail else ""))
    if not cond:
        ok = False

# ---- 1. 四平台方言：多人镜无对冲词；Agnes/Ark 无方言 ----
for name, tier in TIERS.items():
    d3 = mp.build_video_directive(tier, 20, {"id": "S01"}, headcount=3)
    d1 = mp.build_video_directive(tier, 20, {"id": "S01"}, headcount=1)
    if name in ("agnes", "ark"):
        report(d3 == "" and d1 == "", "%s 无方言注入（保持原产线）" % name)
        continue
    conflict = mp.directive_subject_conflict(d3, 3)
    report(not conflict, "%s 多人镜无「单人主体」对冲词" % name,
           conflict or "")
    report(bool(d1), "%s 单人镜方言保留（老行为）" % name)
    # 运行时门禁：单人 / 老项目 None 不能误报
    report(mp.directive_subject_conflict(d1, 1) is None,
           "%s 单人镜不误报" % name)
    report(mp.directive_subject_conflict("One subject holds the frame", None) is None,
           "%s 老项目 headcount=None 不误报" % name)

# ---- 2. 中性化只改主体措辞 ----
a = mp.build_video_directive(TIERS["happywan"], 20, {"id": "S01"}, headcount=1)
b = mp.build_video_directive(TIERS["happywan"], 20, {"id": "S01"}, headcount=3)
import difflib
changed = [ln for ln in difflib.ndiff(a.split(". "), b.split(". "))
           if ln.startswith(("+ ", "- "))]
# 变化只允许落在含 subject 的那句
only_subject = all("subject" in ln.lower() for ln in changed)
report(only_subject, "中性化只改主体措辞（不动画风/场景/运镜）",
       "%d 处变化" % len(changed))
for ln in changed:
    print("       ", ln[:130])

# ---- 3. 提交链签名：headcount 全程透传 ----
sys.argv = ["ac.py"]
import ac
for fn in ("agnes_video_submit", "_submit_on_tier", "_newapi_submit"):
    params = inspect.signature(getattr(ac, fn)).parameters
    report("headcount" in params, "%s 带 headcount 参数" % fn)
params = inspect.signature(mp.build_video_directive).parameters
report("headcount" in params, "build_video_directive 带 headcount 参数")

print("\n" + ("=" * 50))
print("门禁自检：" + ("全部通过" if ok else "有失败项，禁止发版"))
sys.exit(0 if ok else 1)
