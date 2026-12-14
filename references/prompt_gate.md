# 出片前提示词门禁（prompt_gate）

> 2026-12-13 加。起因是 ep24《一百碗》出片事故：
> 检查全绿，但成片里 S09 冒出写实人类宴席街、猫嫂从银灰虎斑漂成棕虎斑、角色数量忽增忽减。
> 同日做了**四平台交叉核查**（Agnes / 火山 Ark / MAGI-2 / happywan），
> 又堵住两个同类隐患，详见第八节。

---

## 一、为什么以前的检查是走过场

以前 `check` 查的是 **JSON 字段在不在**：

| 查了什么 | 结果 |
|---|---|
| `because` 有没有 | ✓ 有 |
| `intensity` 有没有 | ✓ 有 |
| `scene.angles` 写没写 | ✓ 写了 |
| `characters` 有没有 | ✓ 有 |

**全绿。** 但这些字段有没有真的进到「提交给视频模型的提示词」里，**一个都没查**。

结果：
- 人数白名单只写进首帧提示词 → 视频提示词里没有 → 模型自己加角色
- 场景锚点只写进首帧提示词 → 视频提示词里没有 → 模型串场（写出人类宴席街）
- 角色锁只写在开头一次 → magi2 每块独立生成，约束不传递 → 第三个块开始变脸

**字段在 ≠ 约束生效。** 门禁必须查最终提示词。

---

## 二、门禁查什么

`ac.py::do_prompt_gate()` 拿**拼好的提示词字符串**逐镜核对五样：

| # | 检查项 | 缺了会怎样 |
|---|---|---|
| 1 | 人数白名单（`Headcount`） | 模型自由加角色，人数忽增忽减 |
| 2 | 每个出场角色的长相描述 | 角色长相漂移（银灰虎斑 → 棕虎斑） |
| 3 | 场景锚点（`Scene:`） | 串场（写实人类宴席街） |
| 4 | 多时间块时长相描述**逐块重复** | 第二个块起变脸 |
| 5 | staging **跨场景雷同**（相似度 ≥0.82） | 串场（staging 复用过度，画成别的场景） |

第 1–4 项判定用**相邻词组**（bigram），不用单个词 —— 单个词太松，
`seal-point` 在动作描述里到处都有，会误判通过。

第 5 项是**数据驱动**的：拿本镜的 `stage` 文本和所有**不同 scene.id** 的镜头 stage
比相似度（归一化后 `SequenceMatcher`）。整段复用必 >0.95；staging 模板开头天然相似
只有 0.70，所以阈值 0.82 留足余量。**不写死场景名**——早期版本列了 ep24 的 5 个
场景名（店堂/后厨/街口/评审/店堂相拥），换个剧完全失效，是披着门禁外衣的走过场。

实测：ep24 修复版 0 报；把 S09 的 staging 换回 S07 的事故版能抓到 3 镜串场。

---

## 三、怎么用

### 自动拦截（出片时）

`do_videos()` 提交前自动跑。**有问题直接 `die()` 阻断出片**，不浪费一分钱。

```
[ac] 出片前门禁发现 3 个问题（提示词约束没在位）：
[warn]   · S09 的视频提示词里没有人数白名单（Headcount）——模型会自己加角色……
[ac] 出片被门禁拦下：视频提示词缺关键约束，出片必然出角色变脸/串场。
```

### 单独跑（出片前自查）

```bash
python scripts/ac.py check <项目目录>
```

两类门禁（逻辑 + 提示词）都会跑完再一起报 —— 以前逻辑门禁 `sys.exit(1)` 提前退出，
后面的提示词门禁根本跑不到，等于检查只跑了一半。

### 临时跳过（老项目存量镜头会大量命中）

`project.json` 里设：

```json
{ "video": { "prompt_gate": false } }
```

**新项目别关。** 门禁误报比没有门禁更糟，所以规则写得很保守：
staging 串场用 0.82 高阈值，不会因为模板相似就误报（实测修复版 0 报）。

---

## 四、生成器要怎么配合

门禁是**检查**，生成器是**修复**。两者都要做，缺一不可。

参考实现：`projects/maoge-series/tools/make_ep24.py`

### 1. 把首帧提示词的约束也搬进视频提示词

```python
# ❌ 以前：hc/diff/场景/构图只进 frame_prompt
frame_prompt = (WORLD + human + head + hc + diff + ... + "Scene: " + anchor + ...)

# ✓ 现在：视频提示词也要有
vid = (... + _locks + " " + hc + diff +
       "Scene: " + scene["anchor"] +
       "Composition: " + comp + ". " +
       video + " " + lines_clause(lines))
```

### 2. 逐时间块重复角色长相

magi2 每块独立生成 → 约束不传递。参考 `timed_locked()`：

```python
"[%d-%ds] %s (%s — the same animal, the same face and colouring, unchanged in this beat.) Sound at this beat: %s"
```

**规则：这一镜里在场的角色，每一块都锁。**
角色只要还在画面里，模型就可能在后续块给他换一张脸 —— 漏一个就是一个变脸风险。

### 3. shots.json 要落两个字段

门禁要靠它们核对：

- `scene.anchor` —— 场景锚点（原来没落进 shots.json，门禁没法查串场）
- `stage` —— staging 文本（原来也没落，门禁没法查 staging 与场景是否一致）

### 4. staging 别乱复用

场景组共用 staging 容易串场。ep24 的 S09（散场后讨钱）原来复用了宴席的
`ST_JUDGE`（"at the banquet... long banquet table"），模型就画了条**写实人类宴席街**。

**修法**：给 S09 单独建场景（`SC_SETTLE`，锚点里明确写「街上空无一人」）+
单独的 staging（`ST_SETTLE`，明确「宴席已散、只剩这两人」）。

---

## 五、验收标准

重出后逐镜比对「首帧 vs 视频帧」：

1. 每镜角色毛色/脸型/眼睛颜色与首帧一致，**零变脸**
2. 每镜角色数量与首帧一致，**零增减**
3. 无写实人类出现在拟人动物世界
4. 场景与该镜剧情一致，无串场

抽帧脚本见 `ep24/tools/`（每镜 4 个时间点拼联络图）。

---

## 六、相关硬规则（一起记）

- **magi2 传首帧必须带 `ratio`** —— 否则出横屏。档位加 `first_frame_ratio: true`。
- **magi2 首帧与参考媒体二选一** —— 同时传 HTTP 400。
- **magi2 用首帧模式，不用参考图模式** —— 参考图模式背景会失控（中式面馆变便利店）。
- **档位白名单已改成通用透传** —— 以后加 `first_frame_*` / `*_refs` / `*_lock` /
  `*_switch` 开关不用再改 skill 代码（以前每加一个就漏一次，踩了两次）。

---

## 七、运行时门禁：方言拼接后的复核（2026-12-13 跨平台核查新增）

`do_prompt_gate` 查的是 `shots.json` 里的**原始** `video_prompt`，
但 newapi 通道提交前会再拼一段「提示词方言」（`model_prompts.build_video_directive`）。
**这段方言在 check 门禁之后才拼进去，是检查盲区。**

盲区里真出过事：happywan / muse 的方言模板写死了 `One subject holds the frame` /
`keep one dominant subject throughout`。镜头本身写着「Headcount exactly 3」时，
最终提交给模型的文本同时说了「3 个角色」和「只有 1 个主体」——模型压成单角色，
ep24 的「角色数量忽增忽减」会在 happywan 上原样重演。

两道补丁：

1. **源头**：`build_video_directive(..., headcount=N)` —— 多人镜把「单人主体」措辞
   中性化成 `The subjects ...`（只改主体数量词，不动画风/场景/运镜/台词）。
   `headcount` 从 `do_videos` 组任务时算好，沿
   `agnes_video_submit → _submit_on_tier → _newapi_submit` 一路透传。
2. **复核**：`_newapi_submit` 拼完方言后调用
   `model_prompts.directive_subject_conflict()`，多人镜里若还残留「单人主体」词，
   直接 `die()` 拦下，不提交。**headcount 为 None（老项目）时两道都不生效，行为完全不变。**

---

## 八、四平台交叉核查结论（2026-12-13）

ep24 事故后逐个平台查「同样的问题会不会在别的通道重犯」：

| 平台 | 提示词方言 | 首帧/参考图 | 四类问题风险 | 结论 |
|---|---|---|---|---|
| **Agnes 原生** | 无注入（`build_video_directive` 返回空串） | keyframe 首帧；协议不允许同时带 images | 提交的就是门禁查过的原文 | ✅ 安全 |
| **火山 Ark** | 无注入 | 首帧 + 参考图都进 `content[]` | 提交的就是门禁查过的原文 | ✅ 安全 |
| **MAGI-2** | 多镜头硬切脚本（无人数冲突词） | 首帧/参考图二选一，用首帧模式 | 逐块锁脸靠生成器 + 门禁第 4 项 | ✅ 已修 |
| **happywan / muse** | 物理运动链（🔴 原写死 `One subject`） | 参考图走 `referenceImages` | 🔴 人数对冲 → 已堵 | ✅ 本次修复 |

**检查机制本身的两处"走过场"也一并修了：**

- 门禁只查拼接前原文 → 加运行时门禁复核方言（第七节）
- 串场规则写死 5 个场景名 → 改成数据驱动的 stage 相似度（第二节第 5 项）

**验收**：跑 `python tools/check_prompt_gate.py`（不依赖具体剧集，25 项全绿）。
另在 ep24 上做过双向验证：修复版 0 问题；人数白名单缺失、锚点没进提示词、
staging 串场三类事故全被抓到；中性化 diff 只改主体措辞一处，
画风/运镜/场景零改动。发版前必跑 `tools/check_prompt_gate.py`。
