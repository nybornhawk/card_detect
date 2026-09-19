# card_detect 设计合理性、实现风险与业内最佳实践审查

> 文档目标：集中回答三个问题：
>
> 1. 当前项目哪些设计是合理且应该保留的；
> 2. 哪些设计或实现存在确定问题、潜在风险或扩展瓶颈；
> 3. 与常见业内规范相比缺少什么，应按什么顺序演进。
>
> 分析基线：`master`，提交 `9881959`。结论以当前源码为准。
>
> 配套总览文档：`docs/technical_architecture_and_interview.md`。

---

## 1. 总体评价

## 1.1 项目成熟度

该项目已经不是简单的图像识别脚本，而是一条完整的本地业务链路：

```text
截图/回放
-> 单帧视觉识别
-> 多帧事件稳定
-> JSONL
-> Python Bridge
-> SSE
-> 浏览器计牌与推断
```

按不同目标评价：

| 目标 | 当前评价 |
|---|---|
| 个人本机、固定腾讯皮肤、受控分辨率 | 基本合理，可作为高质量原型 |
| 用 replay 定位和修复具体问题 | 设计较好，可解释性很强 |
| 多分辨率、多皮肤、长期无人值守 | 不足，规则与运维风险较高 |
| 多人协作、可持续交付 | 不足，缺少测试、配置、依赖和发布治理 |
| 公网或局域网多用户服务 | 不符合安全和可靠性要求 |
| 可量化的生产级 CV 系统 | 尚未达到，缺少独立评测和模型/模板治理 |

综合判断：

> 当前属于“功能链完整、现场调试能力较强，但工程基线和可靠性尚未产品化”的本地 Beta/高级个人原型。

## 1.2 评分

| 维度 | 评分 | 说明 |
|---|---:|---|
| 业务问题拆解 | 8/10 | 单帧、事件、计牌分层正确 |
| 传统视觉选型 | 7/10 | 符合早期约束，但已接近维护拐点 |
| 可解释性与调试 | 9/10 | debug 图、问题复盘、阶段可视化突出 |
| 时序事件设计 | 6/10 | 简单有效，但只按帧数、无会话恢复 |
| Bridge 可靠性 | 4/10 | 有恢复思路，但存在确定丢事件窗口 |
| 前端领域实现 | 6/10 | 功能完整，规则与 UI 耦合过重 |
| 测试与质量保障 | 2/10 | 缺少自动测试、CI、golden 数据 |
| 配置与可复现性 | 3/10 | 依赖、profile、模板版本未治理 |
| 安全与隐私 | 4/10 | 默认回环合理，但远程模式和截图留存不足 |
| 生产可运维性 | 3/10 | 无指标、轮转、磁盘保护、重启恢复 |

---

## 2. 当前设计合理且值得保留的部分

“合理”必须结合约束判断。以下设计在当前固定 UI、本地运行、数据有限的背景下是正确或务实的。

## 2.1 单帧识别、事件稳定、业务计牌三层分离

### 当前设计

- `recognize_card_ranks.py` 负责单帧观察；
- `realtime_card_events.py` 负责跨帧状态和事件；
- `card_plugin/app.js` 负责计牌领域状态。

### 为什么合理

三层处理的是三种不同不确定性：

| 层 | 核心问题 |
|---|---|
| 视觉层 | 当前画面“看起来像什么” |
| 事件层 | 观察是否稳定、是否形成新动作 |
| 领域层 | 已知动作对剩余牌和推断意味着什么 |

如果把这些逻辑混在一个识别函数中：

- 单帧错误难以定位；
- 业务规则会污染图像算法；
- replay 无法独立验证；
- UI 修改可能影响识别。

### 建议

保留该分层，但进一步模块化。不要为了“减少文件”把事件状态重新塞回识别器。

---

## 2.2 在早期选择传统视觉而不是直接上深度学习

### 当前设计

主要使用：

- 固定/比例 ROI；
- RGB 颜色门控；
- morphology；
- connected components；
- 48×64 二值模板；
- IoU；
- 规则修补。

### 为什么合理

业务类别很少，字体和布局固定，且项目需要：

- CPU 本地执行；
- 极低训练成本；
- 快速迭代；
- 将错误解释到具体 mask、bbox 和阈值；
- 在缺少大规模标注数据时工作。

在这些约束下，模板方案比直接训练目标检测器更低风险。

### 合理边界

该判断只在“固定皮肤、固定纵横比”下成立。`detect_table_ranks()` 已出现大量救援分支，说明系统正在接近传统规则的维护拐点。

### 建议

保留传统候选生成作为基线；中期优先比较“传统候选 + 轻量分类器”，而不是立即端到端重写。

---

## 2.3 手牌和桌面牌采用不同检测路径

### 当前设计

- 手牌利用左边缘和叠牌顶部的强几何结构；
- 桌面牌使用白牌附近文字 mask、连通域和多种上下文检查。

### 为什么合理

两类画面的先验完全不同：

- 手牌规则叠放，几何结构强；
- 桌面有四个座位、按钮、动画、头像和遮挡。

强行共用一套候选算法会导致：

- 手牌失去高精度布局先验；
- 桌面被手牌规则限制；
- 阈值相互牵制。

### 建议

继续共享“特征提取和分类器”，但不要强制共享“候选生成器”。

---

## 2.4 “候选 -> 分类 -> 上下文 -> 负样本”的级联防线

### 当前设计

桌面牌不是只看模板分数，还经过：

1. 白牌附近文字候选；
2. 几何 shape gate；
3. 模板 IoU；
4. 白底上下文；
5. 近邻去重；
6. 负模板否决。

### 为什么合理

UI 中大量文本都可能像牌面字符。单一分类分数不能证明候选来自真实牌。

级联的工程意义是：

- 早期廉价过滤大量噪声；
- 后续昂贵分类只处理少量候选；
- 上下文和负样本降低稳定 UI 误报；
- 每一道门都可单独画图和解释。

### 建议

保留级联思想，但将每一级输出结构化，避免一个 792 行函数内部隐式跳转。

---

## 2.5 不再因中央按钮出现而跳过整帧

### 当前设计

`recognize_card_ranks.py` 在 text mask 阶段针对：

- 不出；
- 提示；
- 出牌；
- 加倍；
- 炸弹动画；

做局部抑制，而不是跳过整帧。

### 为什么合理

整帧跳过会丢失：

- 未被按钮遮挡的座位；
- 遮挡期间仍清晰可见的部分牌；
- 短动作。

局部抑制符合“最小影响范围”原则，是比全局暂停更成熟的设计。

### 建议

保留该方向，但按钮区域和颜色应进入版本化 profile，并有正负回归。

---

## 2.6 红配标记先于同列平滑

### 当前设计

实际入口顺序：

```text
detect_hand_ranks
-> mark_wildcards
-> smooth_column_predictions
```

### 为什么合理

同列平滑会把低分少数项改成众数。真实红配不能被普通同列规则覆盖，所以必须先标出 `is_wildcard`，并禁止平滑重写 wildcard。

这体现了一个正确原则：

> 信息越不可逆，越要在可能破坏它的启发式之前固定下来。

---

## 2.7 主牌使用左右两个独立观察

### 当前设计

自动主牌同时读取左右两个指示器：

- 相同则取平均分；
- 不同则只在一侧颜色 active 明显更强时接受。

### 为什么合理

双观察可以：

- 降低单边动画遮挡；
- 提供一致性校验；
- 在一侧高亮、一侧灰化时有受控 fallback。

它比只读一个固定小框更可靠。

### 当前不足

主牌模板缺 K/A；一旦首次稳定锁错，运行期不会重新确认。

---

## 2.8 多帧 `StableLatch` 作为第一版时序去抖

### 当前设计

同一 signature 连续出现 N 帧，且不同于已发 signature，才产生事件。

### 为什么合理

它具备：

- 状态少；
- 行为确定；
- 易写单元测试；
- 内存固定；
- replay 易复现。

对于 3 FPS 左右的低频本地工具，它是合理的第一版。

### 合理边界

它不能处理稳定误识别、变帧率和复杂遮挡，后续应升级为按时间的 FSM，而不是无限叠加 latch 特判。

---

## 2.9 `init_hand` 使用冻结快照并在主牌就绪后回填 wildcard

### 当前设计

手牌可能先稳定，主牌稍后稳定。项目保存：

- 冻结帧；
- 冻结时的基础检测；
- `hand_snapshot_frame_id`；

待主牌就绪后在冻结帧重新标红配。

### 为什么合理

如果只用当前帧回填：

- 当前手牌可能已被遮挡；
- 牌数可能短暂下降；
- wildcard 数量可能丢失。

冻结原始证据再重算，是比“只保存字符串”更可靠的设计。

---

## 2.10 replay、debug 图和问题复盘体系

### 当前设计

项目提供：

- 原始帧；
- bbox debug 图；
- white mask；
- text mask；
- button suppression delta；
- 连通域彩色图；
- shape gate drop reason；
- 正负候选回标；
- `docs/issues.md` 根因复盘。

### 为什么合理

传统视觉最重要的工程能力不是“调一个阈值”，而是确定问题发生在哪一层：

```text
候选生成
-> bbox
-> 前景
-> 分类
-> 上下文
-> 座位
-> 时序
```

当前项目在可观测和现场定位方面明显优于一般原型。

### 建议

把这些本地调试资产升级为自动 golden test，而不是只作为人工证据。

---

## 2.11 SSE 用于本地单向事件推送

### 当前设计

浏览器主要接收服务端事件，控制动作仍走普通 HTTP。

### 为什么合理

与 WebSocket 相比，SSE：

- 浏览器原生；
- 文本可读；
- 单向场景简单；
- 自带连接语义；
- 适合低频本地事件。

当前问题是 SSE 实现存在竞态，而不是 SSE 选型错误。

---

## 2.12 前端从事件重新归约状态

### 当前设计

每次根据初始手牌和事件 0..replayIndex 重建局面。

### 为什么合理

它接近 event sourcing/reducer 思路：

- 回放自然；
- 撤销简单；
- 状态可重建；
- 不需要复杂逆操作；
- 一局事件数量通常有限。

### 建议

保留“事件为事实源”，但把 reducer 抽成纯函数，并在大量事件时增加检查点或批处理。

---

## 2.13 默认回环地址和 UI-only 降级路径

### 当前设计

- Bridge 默认 `127.0.0.1`；
- 页面可以脱离识别器手工使用；
- 自动初始化失败后可由用户手动开始。

### 为什么合理

这体现了：

- 最小暴露面；
- 识别失败时业务仍可用；
- 自动化不是唯一入口；
- 本地工具不强依赖复杂部署。

---

## 3. 风险总表

严重度定义：

| 等级 | 含义 |
|---|---|
| P0 | 确定性核心正确性错误，应立即处理 |
| P1 | 发布/长期运行阻断项，可能丢数据、错误推断或造成严重运维风险 |
| P2 | 中期高价值问题，影响扩展、维护、性能或可复现性 |
| P3 | 规范和体验问题，短期不阻断核心使用 |

| ID | 严重度 | 问题 |
|---|---:|---|
| CV-01 | P0 | NumPy `uint8` 直接做颜色减法，发生下溢回绕 |
| QA-01 | P1 | 无自动测试、CI、golden replay 和独立评测集 |
| BR-01 | P1 | 浏览器初始化队列中间失败会丢弃后续事件 |
| BR-02 | P1 | SSE backlog 与 register 之间存在丢事件竞态 |
| IO-01 | P1 | raw/debug PNG 默认无限保存，带来磁盘、性能和隐私风险 |
| CV-02 | P1 | 主牌模板缺 K/A，但代码声明支持 |
| RULE-01 | P1 | Python 与 JS 顺子长度规则不一致 |
| EVT-01 | P1 | 事件无 session/schema，重启后 ID 冲突和去重不可靠 |
| PROC-01 | P1 | 识别子进程启动失败未捕获，Bridge 可永久空等 |
| SEC-01 | P1/P2 | 非回环监听时 API 无认证、无请求体上限、暴露原始事件 |
| CV-03 | P2 | 大量尺寸只按 width 缩放，非等比输入不可靠 |
| CV-04 | P2 | `detect_table_ranks()` 792 行，规则补丁森林 |
| CV-05 | P2 | 模板类别数量不均，max-IoU 分数有偏且未校准 |
| CV-06 | P2 | 运行入口可能自动修改模板目录，推理存在副作用 |
| CV-07 | P2 | 相对路径和 cwd 强耦合，运行可复现性弱 |
| CV-08 | P2 | 去重使用中心距离而非统一 NMS，可能删除近邻真牌 |
| CV-09 | P2 | 牌型修补可把低分牌改成视觉从未支持的任意 rank |
| EVT-02 | P2 | 按帧数去抖，实际延迟随处理速度变化 |
| EVT-03 | P2 | 实时循环处理后固定 sleep，实际 FPS 低于配置 |
| EVT-04 | P2 | 运行异常无坏帧隔离、retry、checkpoint |
| EVT-05 | P2 | `clear` 额外 grace 计数在非空但未稳定时不会立即清零 |
| EVT-06 | P2 | 离线文件按字典序，不是自然序或 manifest 顺序 |
| EVT-07 | P2 | JSONL append 无锁、无轮转、无 fsync、无会话边界 |
| BR-03 | P2 | `_seen_source_ids` 无界增长，且只按进程内 event_id 去重 |
| BR-04 | P2 | 客户端不检测 seq gap，队列溢出静默丢最旧事件 |
| BR-05 | P2 | 初始 `loadState()` 失败后没有自动重试 |
| BR-06 | P3 | manual watch interval 在成功后不清理 |
| UI-01 | P2 | `app.js` 2344 行，领域、存储、桥接契约和 DOM 耦合 |
| UI-02 | P2 | 每事件全量归约、全量序列化、全量渲染，累计趋近 O(E²) |
| UI-03 | P2 | `localStorage` 错误全部吞掉，持久化失败无提示 |
| UI-04 | P2 | `parseCards()` 忽略未知字符，输入不是严格全量解析 |
| UI-05 | P2 | 对手总出牌超过余牌时被 clamp 到 0，缺少明确总量错误告警 |
| UI-06 | P2 | 单点数区间不是全局联合可行解，但容易被误解为精确推断 |
| RULE-02 | P2 | “出即断”和过牌推断是策略启发式，不是规则必然性 |
| CFG-01 | P2 | 无 `pyproject.toml`、锁文件、Python 版本和依赖声明 |
| CFG-02 | P2 | 阈值、ROI、按钮槽和座位边界散落，无版本化 profile |
| DOC-01 | P3 | 文档默认值、ROI、主牌一致性描述与源码漂移 |
| GOV-01 | P3 | 模板无 manifest、来源、哈希、适用 profile 和指标 |
| GOV-02 | P3 | 根 README、LICENSE、release tag、变更治理不足 |

---

## 4. P0：颜色计算存在确定性 `uint8` 下溢

这是本次深度审查中最重要的新增发现。

## 4.1 问题位置

Pillow 图片转换成 NumPy 后，RGB 通道通常是 `np.uint8`：

```python
r = crop_rgb[:, :, 0]
g = crop_rgb[:, :, 1]
b = crop_rgb[:, :, 2]
```

源码多处直接计算：

```python
(r - g) > 36
(r - b) > 36
(b - r) > 12
```

典型位置：

- `recognize_card_ranks.py:141`；
- `recognize_card_ranks.py:219-220`；
- `recognize_card_ranks.py:441-442`；
- `recognize_card_ranks.py:523-545`；
- `recognize_card_ranks.py:832-833`；
- `recognize_card_ranks.py:856-857`；
- `recognize_card_ranks.py:894-897`；
- `recognize_card_ranks.py:931-932`；
- `recognize_card_ranks.py:998-999`；
- `recognize_card_ranks.py:1368-1369`；
- `recognize_card_ranks.py:2060-2061`。

## 4.2 为什么错误

`uint8` 的范围是 0~255。减法不会得到负数，而会模 256 回绕：

```text
130 - 150
预期：-20
uint8 实际：236
```

因此：

```python
(r - g) > 36
```

在 `r=130, g=150` 时竟然为真。

本次实际验证：

```text
130 - 150 -> uint8 236 -> >36 为 True
转换 int16 后 -> -20 -> >36 为 False
```

## 4.3 对当前系统的影响

### 红色前景误扩张

`extract_foreground_mask()` 希望只保留“R 明显高于 G/B”的深红色。但当 R 稍低于 G/B 时，下溢可能让差值看起来很大，误判成红色。

### 主牌颜色 active 误判

主牌 mismatch fallback 依赖 red/blue active fraction。下溢会影响“哪一侧颜色更活跃”，从而可能选择错误主牌。

### JOKER 大小王颜色区分

`refine_joker_rank()` 的红墨水比例可能被放大，导致 BLACK/RED_JOKER 混淆。

### 红配和按钮颜色门控

带上下界的差值条件会表现出非直观边界。例如 `> -10` 对 `uint8` 几乎恒真，而负差值回绕后又可能被 `<120` 排除，实际条件并非注释表达的区间。

### 动画抑制

炸弹、加倍和暖色白底逻辑也受影响，可能造成多删或漏删。

## 4.4 在真实 replay 上的证据

对前 5 帧比较普通红色 mask：

```text
frame_000000: unsafe=27640, safe=26096, 额外误入=1544
frame_000001: unsafe=37895, safe=36296, 额外误入=1599
frame_000002: unsafe=37874, safe=36267, 额外误入=1607
frame_000003: unsafe=37872, safe=36264, 额外误入=1608
frame_000004: unsafe=37868, safe=36261, 额外误入=1607
```

在加入 `card_zone` 的桌面 red mask 中，前 5 帧每帧仍约多出 564~595 个像素。

这证明问题不是理论风险，而是正在改变真实输入的 mask。

## 4.5 正确实现

在任何差值前转换为有符号类型：

```python
r8 = crop_rgb[:, :, 0]
g8 = crop_rgb[:, :, 1]
b8 = crop_rgb[:, :, 2]

r = r8.astype(np.int16)
g = g8.astype(np.int16)
b = b8.astype(np.int16)
```

或一次转换：

```python
rgb = crop_rgb.astype(np.int16, copy=False)
r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
```

所有颜色差值函数应统一使用一个 helper，避免有些函数修了、有些遗漏。

## 4.6 为什么不能直接修完就结束

该 bug 已经长期参与当前阈值和模板调试。修正 dtype 后：

- 红色 mask 会收缩；
- 连通域会变化；
- 某些历史“补丁”可能不再需要；
- 某些依赖误扩张的真牌可能暂时漏检。

因此正确处理顺序是：

1. 增加颜色单元测试；
2. 固化当前 golden replay；
3. 一次性修正所有差值；
4. 对全量 replay 比较候选、rank 和事件差异；
5. 重新标定阈值；
6. 删除因下溢产生的冗余 fallback。

---

## 5. 视觉设计和实现问题

## 5.1 主牌模板类别不完整

### 证据

- `TRUMP_RANKS` 声明支持 `2..10,J,Q,K,A`；
- `trump_rank_templates/` 当前只有 11 类，缺 K/A。

### 影响

K/A 主牌会：

- 被错误归为已有类别；
- 左右不一致后返回空；
- `init_hand` 等待主牌超时；
- 红配无法正确标记；
- Bridge 拒绝或错误初始化。

### 不符合的规范

模型/模板资产的类别集合必须在启动时与声明 schema 做一致性校验。缺类不能只依赖人工观察。

### 建议

- 启动时检查 `required_classes - loaded_classes`；
- 生产模式缺任何类直接失败；
- 调试模式可告警并允许 `--trump-rank` override；
- 模板 manifest 声明类别和版本。

---

## 5.2 推理入口会尝试修改模板目录

### 当前行为

`ensure_templates()` 在运行时尝试从 `card1.png/c3.png/c4.png/c5.png` 的硬编码 seed 补模板。

### 问题

推理流程不再是纯只读：

- 部署目录只读时可能失败；
- 不同 cwd 下参考图存在性不同；
- 同一代码在不同机器可能得到不同模板集合；
- 模板变化未产生明确版本；
- 测试和生产难以复现。

### 业内常见做法

训练/资产生成与推理分离：

```text
prepare-templates CLI
-> 校验
-> 生成 manifest/hash
-> 发布只读模板包
-> runtime 只加载
```

### 建议

- `ensure_templates()` 从运行入口移除；
- 增加独立 `build_templates.py`；
- runtime 只读并做完整性校验；
- 事件记录模板版本/hash。

---

## 5.3 只按 width 缩放大量纵向长度

### 当前行为

`scaled(value, width)` 被用于：

- 窗口宽高；
- y 方向 lookahead；
- 层距；
- morphology 尺寸；
- bbox padding。

### 影响

如果输入由 1125×699 变成：

- 非等比窗口；
- 有黑边的截图；
- DPI 缩放；
- 被裁掉顶部/底部；
- 不同纵横比；

则纵向长度与实际牌高不匹配。

### 建议

优先方案：

```text
定位游戏画布
-> letterbox/resize 到参考画布
-> 全部算法在统一坐标运行
-> bbox 映射回原图
```

次选方案：显式 `scale_x/scale_y`，禁止 y 长度调用 width scale。

---

## 5.4 模板归一化会改变宽高比

### 当前行为

紧裁后的 mask 直接拉伸为 48×64，没有保持 aspect，也没有 padding。

### 风险

- 同一字符只因 crop 边界变化就产生不同形变；
- 局部遮挡导致紧 bbox 变化后，整字被不同程度拉伸；
- 瘦高 JOKER 和普通 rank 的尺度语义不同；
- IoU 对小位移和粗细变化敏感。

### 更佳实现

```text
紧裁
-> 按比例缩放到目标内框
-> 居中 padding
-> 可选 distance transform / soft IoU
-> 在 ±1~2 像素平移范围取最佳分
```

这比继续增加大量单帧模板更具泛化性。

---

## 5.5 每类模板数量不均导致 max-score 偏置

### 当前分布

例如：

```text
J:2
10:3
8:12
JOKER:14
```

### 问题

每类取所有模板的最大 IoU。模板越多，偶然出现高分的机会越大。

因此：

- 各类 score 不可直接比较为同一尺度；
- J/10 等少模板类别处于劣势；
- 增加模板本身可能改变类别先验；
- mean confidence 更不具概率含义。

### 建议

可选改法：

1. 每类固定相近模板数量；
2. 模板按场景 profile 分组，只匹配当前座位/模式；
3. 使用 top-k 均值或原型中心，而不是单纯 max；
4. 在独立验证集上按类标定阈值；
5. 输出 top1-top2 margin；
6. 中期使用轻量分类器和校准。

---

## 5.6 `detect_table_ranks()` 过度集中

### 现状

函数约 792 行，包含：

- 基础 mask；
- 按钮和炸弹抑制；
- 连通域；
- side/top/center JOKER；
- oversized blob；
- wide split；
- rank+suit；
- 上下文；
- 去重；
- 负模板。

### 问题

- 修改一个分支难判断对其他分支的影响；
- synthetic component 和原 component 共享隐式状态；
- score、white threshold、bbox 定义不统一；
- 调试脚本容易复制而不是复用真实 pipeline；
- 单元测试只能从大入口切入；
- 注释中仍有 `Temporarily disable`，说明状态不稳定。

### 更合理的分层

```text
build_table_masks()
extract_components()
classify_normal_component()
recover_tall_rank()
recover_fragmented_joker()
recover_wide_blob()
validate_context()
apply_negative_gate()
nms()
```

统一返回：

```python
Candidate(
    source_stage,
    bbox,
    feature,
    rank_scores,
    positive_score,
    negative_score,
    context_score,
    reasons,
)
```

这样 debug 与生产使用同一数据结构，不再通过 bbox 反向猜测候选来自哪个分支。

---

## 5.7 中心距离去重不是稳定 NMS

### 当前行为

按 score 降序，只要两个候选中心 x/y 均接近约 10 像素，就删除后者。

### 风险

- 两张紧邻小牌可能中心接近；
- 一个高分错误大框可能压掉低分正确小框；
- 不考虑 bbox 面积和重叠比例；
- 不同 rescue stage 的 bbox 尺度不同，比较不公平。

### 建议

使用统一策略：

- bbox IoU NMS；
- 或中心距离 + 尺度归一化；
- 同 rank 和异 rank 分别设置规则；
- 对 source stage 设可解释优先级；
- 在 debug 输出 suppressed-by candidate ID。

---

## 5.8 负模板机制缺少正负 margin

### 当前行为

只要负模板分数 `>=0.86` 就拒绝，不关心正模板有多强。

### 风险

一个候选可能：

```text
positive=0.94
negative=0.87
```

当前仍被拒绝；另一个候选可能：

```text
positive=0.56
negative=0.85
```

却通过。

### 建议

使用组合判定：

```text
positive >= class_threshold
positive - negative >= margin
context >= threshold
```

JOKER 等高风险类别可以有专用阈值，但不应继续分散成多个 bypass。

---

## 5.9 红配使用固定像素数门限

### 当前行为

黄色像素要求 `count >= 80`，另有 fraction 门限。

### 风险

固定 count 对不同：

- 分辨率；
- crop 尺寸；
- DPI；
- 压缩；
- probe window 面积；

不等价。

### 建议

- 以 connected component 面积占比为主；
- count 按 scale² 归一化；
- 检查黄色区域形状和相对位置；
- 输出 wildcard evidence，而不是只输出 bool。

---

## 5.10 牌型修补缺少视觉备选证据

### 当前行为

`repair_low_confidence_by_pattern()` 对低分牌可枚举所有 rank，寻找合法牌型。

### 问题

它不知道分类器对备选 rank 的支持程度。例如原图 top-k 可能是：

```text
8: 0.55
3: 0.53
K: 0.12
```

当前修补仍可以把它改成 K，只要 K 能组成合法牌型。

### 风险

- 将视觉上不可能的牌改成“规则上合法”；
- 高优先级牌型吸引结果；
- 多个低分位置可能被过度修改；
- 输出 score 仍保留原 rank 的 score，语义错误。

### 业内更佳实现

分类器应输出每张牌 top-k：

```python
[(rank, score), ...]
```

牌型修补目标函数同时考虑：

- 视觉负对数似然；
- 修改张数；
- top1-top2 margin；
- 牌型先验；
- 时序一致性。

修补后 score 必须对应新 rank，并记录：

```text
original_rank
repaired_rank
repair_reason
visual_delta
pattern
```

---

## 6. 事件层设计和实现问题

## 6.1 配置的 FPS 不是实际 FPS

### 当前行为

处理完整帧后再 sleep `1/fps`。

### 实际周期

```text
process_time + 1/fps
```

不是目标周期 `1/fps`。

本次关闭 raw/debug 后，前 30 帧墙钟约：

```text
11.033 秒
0.368 秒/帧
2.72 FPS（离线）
```

若实时再 sleep 0.333 秒，类似负载下约为 1.43 FPS，未计截图和默认 PNG。

### 建议

使用 monotonic deadline：

```python
period = 1.0 / fps
next_deadline = time.monotonic()
while ...:
    next_deadline += period
    process()
    time.sleep(max(0, next_deadline - time.monotonic()))
```

并明确落后策略：

- 丢过期帧；
- 降低 debug；
- 降频手牌；
- 发出 `overrun` 指标。

---

## 6.2 按帧数而非按时间去抖

### 问题

`stable_frames=2` 在：

- 3 FPS 时约 667ms；
- 1.4 FPS 时约 1.4s；
- 离线快速处理时又没有真实时间意义。

### 建议

事件状态机使用：

```text
EMPTY
-> APPEARING
-> VISIBLE
-> DISAPPEARING
-> EMPTY
```

分别配置：

- appear_ms；
- disappear_ms；
- max_occlusion_ms；
- min_confidence；
- max_reorder_distance。

内部用 `monotonic`；协议另存 capture wall clock。

---

## 6.3 `clear` grace 计数存在不完全连续的边界

### 当前行为

同点数 4+ 组合需要额外 clear hit。`seat_pending_clear_hits` 只在进入非空稳定事件路径后清零。

### 潜在序列

```text
已发 4 张同点
-> 空达到 latch，pending_clear=1
-> 出现一帧非空，但未达到 latch，直接 continue
-> 再次空并达到 latch
-> pending_clear 继续从 1 计数
```

额外 grace 并不严格要求“连续 clear-ready”。

### 建议

只要当前原始/修补后 `seat_sig != ""`，就在 latch ready 判断前清零 pending clear；或者把 clear grace 纳入显式 FSM，不维护第二套旁路计数。

---

## 6.4 `init_hand` 前桌面事件全部丢弃

### 当前设计

这是为了保证计牌先有完整基线，逻辑上可理解。

### 风险

如果：

- 手牌迟迟不到 27；
- 主牌模板缺失；
- 开局出牌很快；

则真实桌面事件被直接忽略，之后无法补回。

### 更佳折中

- init 前缓存带 capture_ts 的桌面观察；
- init 完成后重放；
- 主牌就绪后再标 wildcard；
- 缓存有上限和过期时间；
- 若无法建立基线，明确提示“本局事件不完整”，而不是静默继续。

---

## 6.5 参数缺少系统性校验

示例：

```python
init_hand_target_count = max(
    args.min_init_hand,
    min(27, args.init_hand_target_count)
)
```

如果用户将 `min_init_hand` 设为 30，目标会变成 30，理论上永远无法达到。

### 建议

启动时统一校验：

```text
1 <= min_init_hand <= target_count <= 27
fps > 0
stable_frames >= 1
0 <= thresholds <= 1
bbox 在屏幕范围内
模板目录只读且完整
```

CLI 错误应立即失败并给出清晰消息。

---

## 6.6 离线 replay 缺少 manifest

### 当前行为

- 读取目录第一层；
- 文件路径字典序排序；
- frame_id 从 0 重新编号；
- `ts` 使用处理时墙钟；
- 默认还可能写回 `replay/raw/frame_%06d.png`。

### 风险

- `frame_10.png` 可能排在 `frame_2.png` 前；
- 原采集时间丢失；
- 输入与输出目录相同时可能覆盖/污染；
- 无法声明跳帧、预期事件和会话信息。

### 建议

使用 `replay.json`：

```json
{
  "session_id": "...",
  "profile": "...",
  "frames": [
    {"path": "frame_000001.png", "capture_ts": 1.23, "sha256": "..."}
  ],
  "expected_events": "events.golden.jsonl"
}
```

---

## 6.7 运行时错误会终止整条链路

当前没有系统性处理：

- 截图失败；
- 单张坏图；
- Pillow 解码失败；
- 磁盘满；
- debug 图写入失败；
- JSONL 写入失败；
- 模板损坏。

### 业内常见做法

按错误类型分级：

| 错误 | 处理 |
|---|---|
| 单帧解码失败 | 记录并跳过，增加 bad_frame 指标 |
| 截图暂时失败 | 有限 retry + backoff |
| 审计日志失败 | 告警，可按产品策略继续或安全停止 |
| 事件持久化失败 | 不应假装成功，必须显式降级 |
| 模板损坏/缺类 | 启动失败 |
| 磁盘低水位 | 自动停止 raw/debug，发 warning |

---

## 6.8 JSONL 事件缺少事务和会话语义

### 当前行为

- 每行重新 open/append/close；
- detail 与 jsonl 分别写；
- 无文件锁；
- 无 fsync；
- 无轮转；
- 无 schema/session；
- 多实例可能写同一文件。

### 风险

- 进程崩溃留下半行；
- 两个实例 event_id 冲突；
- 长期无限增长；
- Bridge 无法区分新局和重启；
- 一处写成功、另一处失败时状态不一致。

### 建议

本地可靠方案优先级：

1. stdout/Queue 做实时 IPC；
2. SQLite append-only 做持久事件；
3. JSONL 作为可选导出/审计；
4. 每个 session 独立文件；
5. 原子 checkpoint 和 schema version。

---

## 6.9 `--clear-replay` 是高风险运维操作

函数会递归清理 `replay/` 下内容，虽有“目标必须位于 cwd/replay”的路径保护，但仍存在：

- 误操作不可恢复；
- README 启动命令可能让用户形成日常清空习惯；
- cwd 改变时清理的是另一个 replay；
- 自动化脚本可能无确认执行。

### 建议

- 默认不清理；
- 提供 dry-run；
- 打印明确路径和文件数量；
- 交互确认或要求 `--yes-really-clear-replay`；
- 更推荐使用按 session 新目录和保留策略，而不是启动时全删。

---

## 7. Bridge 可靠性和安全问题

## 7.1 客户端队列中间失败会丢后续事件

`bridge_client.js:74-87` 的流程：

```javascript
const queued = bridge.queue.slice();
bridge.queue = [];
for (const payload of queued) {
  const ok = appendPlay(...);
  if (!ok) {
    bridge.queue.unshift(payload);
    break;
  }
}
```

如果 `[A,B,C]` 中 B 失败，C 不会放回。

### 修复原则

保留失败项及其之后的全部事件：

```javascript
for (let i = 0; i < queued.length; i += 1) {
  if (!appendPlay(...)) {
    bridge.queue.unshift(...queued.slice(i));
    break;
  }
}
```

还要考虑新事件在 flush 期间进入 `bridge.queue` 的顺序，最好构造单线程明确的 pending deque。

### 验收测试

- A 成功，B 失败，C 成功能力存在；
- flush 后队列必须是 `[B,C]`；
- 重试 B 成功后，C 必须随后执行；
- 不得重复 A。

---

## 7.2 SSE backlog/register 有竞态

`auto_bridge.py:310-314`：

```text
backlog = events_after(since)
发送 backlog
q = register()
```

两步间发布的事件会丢。

### 正确模型

EventHub 应提供原子接口：

```python
q, backlog, high_watermark = register_with_snapshot(since)
```

在同一锁内：

1. 注册 q；
2. 读取 backlog；
3. 记录高水位；
4. 释放锁。

客户端和服务端都按 seq 去重。

### 额外要求

- 浏览器检测 `seq != lastSeq+1`；
- 发现 gap 时重新拉 state；
- 服务端暴露 dropped count；
- 队列满不能静默丢失计牌事件。

---

## 7.3 子进程启动失败没有正确传播

`start_recognizer()` 在线程内调用 `subprocess.Popen()`，没有包裹异常。

如果：

- Python 路径错误；
- 脚本不存在；
- 权限不足；
- cwd 不可访问；

线程会直接失败：

- `recognizer_process` 仍为 None；
- `stop_flag` 不一定设置；
- tail 线程继续等待文件；
- 页面只看到没有事件；
- 无可靠 warning。

### 建议

- 主线程同步完成 Popen，成功后再启动 HTTP；
- 或线程捕获异常并 `note_warning`、设置 stop_flag；
- health 返回 `starting/running/exited/failed` 和错误摘要；
- 启动增加 deadline。

---

## 7.4 去重集合无界且缺 session

`BridgeState._seen_source_ids` 永不清理。内存事件只保留 5000 条，但 seen set 会持续增长。

更严重的是 key 只有 `event_id` 字符串。进程重启后新事件又从 1 开始，未来如果支持自动重启，就会把新事件当旧事件。

### 建议

```text
key = (session_id, event_id)
```

并使用与事件保留窗口一致的有界 LRU，或者由持久 event store 保证唯一性。

---

## 7.5 客户端不检测丢事件

当前：

- 服务端 queue 满时丢最旧；
- 客户端队列超 3000 时删最旧；
- 浏览器只更新 `lastSeq=max(...)`；
- 不检查连续性。

结果是页面可能在“看起来已连接”的情况下少记牌。

### 业内规范

可靠消费至少需要：

- monotonic sequence；
- gap detection；
- resync endpoint；
- dropped metric；
- 会话边界；
- 幂等 apply。

---

## 7.6 初次 state 加载失败后不重试

`startBridgeClient()` 捕获错误后只将 `started=false`，没有定时重试。

虽然页面和 API 来自同一服务器，失败概率不高，但网络瞬断、服务重启或启动竞争仍会让页面永久处于手工模式，除非刷新。

### 建议

- 指数退避；
- 最大退避上限；
- 页面显示离线状态；
- 恢复后自动 state resync；
- 避免多个 retry timer。

---

## 7.7 manual watch timer 未清理

一旦创建 `setInterval(800ms)`，即使 `initDone=true`，回调只 return，timer 仍长期存在。

影响较小，但属于生命周期管理不完整。初始化成功或 Bridge 停止时应 `clearInterval`。

---

## 7.8 非回环监听不符合服务端安全基线

默认 `127.0.0.1` 合理，但允许任意 host，同时：

- 无鉴权；
- 无 token；
- 无 Origin/Host 校验；
- `/api/control/recognizer` 可停止子进程；
- `/api/state` 返回 recognizer_cmd 和 raw；
- 请求体按任意 Content-Length 读取；
- 无连接/速率限制；
- 无 TLS。

### 建议

- 非回环默认拒绝；
- `--allow-remote` 显式开启；
- 启动生成随机 token；
- 请求体限制，例如 16KB；
- 校验 Host/Origin；
- 状态接口最小化；
- 远程必须反向代理 + TLS + 鉴权。

---

## 8. 前端领域和实现问题

## 8.1 Python 与 JS 规则漂移

### 证据

- Python 只生成恰好 5 张的顺子目标；
- JS `getStraightRankKeys()` 接受 5~13 张连续单牌。

### 影响

- 手工录入可通过，自动识别事件却被 Python 丢弃；
- 同一局在不同入口得到不同结果；
- 测试无法定义唯一预期。

### 最佳实践

规则规范与实现分离。建立共享 JSON 测试向量：

```json
{
  "main_rank": "5",
  "cards": ["2","3","4","5","6"],
  "valid": true,
  "type": "straight"
}
```

Python 和 JS 必须跑同一份用例。

---

## 8.2 `app.js` 职责过多

一个文件同时包含：

- 解析器；
- 牌型；
- reducer；
- 约束推断；
- localStorage；
- bridge 隐式接口；
- DOM；
- 回放；
- 文本导入。

### 问题

- 纯规则无法脱离 DOM 测试；
- bridge 依赖经典脚本的隐式 `window` 全局；
- 修改渲染可能影响领域状态；
- 多人协作冲突大；
- 难以做类型检查。

### 建议模块

```text
domain/cards.js
domain/rules.js
domain/reducer.js
domain/constraints.js
persistence/storage.js
bridge/client.js
ui/controllers.js
ui/renderers.js
```

显式导出 Bridge API：

```javascript
window.GuandanApp = {
  isStarted,
  startFromCurrentHand,
  appendPlayEvent,
  setMessage,
};
```

或迁移到 ES modules 后通过明确接口连接。

---

## 8.3 `parseCards()` 不是严格解析

当前使用正则提取认识的 token，未知字符被忽略。

例如：

```text
3abc4
```

可能被当成 `3 4`，而不是报输入含非法字符。

### 风险

- 用户拼写错误被静默接受；
- 自动输入中的污染字符不易发现；
- 合法牌型可能由错误子串意外组成。

### 建议

解析器返回：

```javascript
{
  cards,
  consumedRanges,
  unknownFragments,
  warnings,
}
```

交互输入若有未知非分隔字符，应提示并拒绝；兼容导入可以显式提供 lenient 模式。

---

## 8.4 对手总牌数超限被静默 clamp

`playerCardsLeft[player] = max(0, left - n)`。

如果对手只剩 2 张却录入 5 张：

- 直接变 0；
- 可能被标记为游位；
- 没有像 self 负数那样明确报错；
- 单点数外面剩余未必立即为负，因此错误可能隐藏。

### 建议

扣减前验证：

```text
if n > playerCardsLeft[player]:
    record conflict
    不应直接产生可信游位
```

系统可以继续用于纠错，但必须把 finish 标记为“不可信/待修正”。

---

## 8.5 计牌推断是启发式，不是规则必然

“出某点后默认断该点”并不是严格逻辑：玩家可能仍保留同点牌。

项目用 fix 自动撤销部分冲突，说明它本质是策略先验。

### 风险

如果 UI 用确定措辞展示：

- 用户可能把提示当成事实；
- 错误推断会影响实战决策；
- 自动纠偏只能发现部分容量冲突。

### 建议

将状态分为：

```text
confirmed_void       手工/规则确定
heuristic_void       出即断推测
rule_inferred_void   过牌推测
contradicted         已有反证
```

UI 用不同样式，并明确“启发式”。

---

## 8.6 单点数区间不保证全局可行

`estimateRank()` 对每个 rank 独立计算三家上下界。

可能出现：

- 对每个 rank 单独看都可行；
- 把某玩家所有 rank 下界相加却超过其总余牌；
- 多个 rank 的上界不能同时实现。

### 建议

如果继续做启发式 UI：明确标注“逐点数局部区间”。

如果要精确：

- 变量：`x[player, rank]`；
- 约束：每 rank 总量、每玩家总余牌、void、fix、已知牌；
- 对每个变量分别求 min/max；
- 使用 ILP、CP-SAT 或流模型。

---

## 8.7 每事件存在 O(E²) 累计成本

每次事件：

1. `computeGameState()` 从头扫事件；
2. `persistTimelineText()` 序列化整个数组和文本；
3. `renderAll()` 重建多块 DOM。

如果从 snapshot 逐条回放 E 个事件，总成本接近：

\[
1+2+...+E=O(E^2)
\]

### 建议

- snapshot 加载批量 append，最后一次 persist/render；
- reducer 增量更新；
- 每 N 条事件缓存 checkpoint；
- DOM 使用 keyed update 或 DocumentFragment；
- localStorage debounce；
- 大数据迁移 IndexedDB。

---

## 8.8 `localStorage` 失败被静默吞掉

`safeStorageSet/Get` 捕获所有异常但不告警。

### 风险

- quota 满；
- 浏览器隐私模式限制；
- 序列化过大；
- origin 变化；

用户仍以为“最后一局已保存”。

### 建议

- 返回成功/失败；
- UI 显示持久化状态；
- 记录 schema version；
- 提供导出和清理；
- 数据大时使用 IndexedDB。

---

## 8.9 clear 事件被 Bridge 完全忽略

对“累计出牌数量”而言，忽略 clear 可以理解。但 clear 也包含时序语义：

- 一轮桌面牌消失；
- 相同 signature 之后再次出现可能是新动作；
- 可用于重置 trick 状态和解释 implicit pass。

### 建议

Bridge 可以不把 clear 计入牌数，但应保留为领域事件：

```text
trick_clear / seat_clear
```

前端 reducer 用它更新回合边界，而不是完全丢弃。

---

## 9. 工程化和业内规范差距

## 9.1 依赖管理

### 当前缺口

没有：

- `pyproject.toml`；
- requirements/lock；
- Python 版本声明；
- 安装入口；
- 可重复环境说明。

### 影响

Pillow、SciPy、NumPy 版本可能改变：

- ImageGrab；
- morphology；
- dtype 行为提示；
- 图片编码；
- 性能。

### 建议

增加：

```toml
[project]
requires-python = ">=3.11,<3.14"
dependencies = [
  "numpy>=...",
  "pillow>=...",
  "scipy>=..."
]
```

并使用 uv/pip-tools/Poetry 中任一方式生成 lock。不要只写未经验证的精确版本。

---

## 9.2 配置和 profile

### 当前缺口

阈值散落在函数中：

- RGB 门控；
- ROI；
- seat boundary；
- button slot；
- shape gate；
- white context；
- JOKER fallback；
- wildcard。

### 业内更佳模型

```python
@dataclass(frozen=True)
class DetectorProfile:
    name: str
    reference_size: tuple[int, int]
    color_thresholds: ...
    hand_regions: ...
    table_regions: ...
    seat_zones: ...
    button_slots: ...
    class_thresholds: ...
```

每次事件或 session 记录 profile 版本。

---

## 9.3 测试和 CI

### 当前缺口

没有可执行测试门禁。

### 最低业内基线

```text
静态语法
-> 单元测试
-> 规则共享向量
-> 小型 golden replay
-> 协议/Bridge 并发测试
-> 性能预算
-> CI
```

测试必须按牌局划分，不能把相邻帧随机分散到模板来源和验证集。

---

## 9.4 模板/模型治理

模板目录实际上就是模型，但缺少：

- manifest；
- 来源；
- bbox；
- 适用 profile；
- train/dev/test 归属；
- 许可；
- hash；
- 版本；
- 指标。

建议 manifest：

```json
{
  "version": "templates-v1",
  "profile": "tencent-1125x699-v3",
  "classes": ["2", "3", "..."],
  "files": [
    {
      "path": "Q_9.png",
      "rank": "Q",
      "kind": "positive",
      "source_session": "...",
      "source_frame": 43,
      "bbox": [1,2,3,4],
      "sha256": "..."
    }
  ]
}
```

---

## 9.5 事件协议治理

最低应加入：

- `schema_version`；
- `session_id`；
- `event_id`；
- `capture_ts`；
- `processed_ts`；
- `source_frame_id/path/hash`；
- detector/profile/template version；
- repair metadata。

协议变更应：

- 向后兼容或提供 migration；
- 有 JSON Schema/Pydantic 模型；
- 有 producer/consumer contract tests。

当前仓库的 `events.jsonl` 还是旧字段形态，已说明协议在漂移。

---

## 9.6 可观测性

当前 debug 图强，但运行指标弱。

需要增加：

```text
actual_fps
capture_ms
hand_ms
table_ms
encode_ms
candidate_count
repair_count
low_conf_count
latch_state
queue_depth
sse_clients
sse_dropped
seq_gap
disk_free
raw_storage_bytes
last_good_event_age
recognizer_restart_count
```

日志应结构化并带 session，而不是只依赖多个文本文件。

---

## 9.7 数据保留与隐私

截图可能包含：

- 昵称；
- 头像；
- 房间信息；
- 整局手牌；
- 其他屏幕内容（全屏截图）。

最佳实践：

- 默认不保存；
- bbox 最小化；
- debug 环形缓存；
- 自动过期；
- 可配置脱敏；
- 明确用户知情；
- 导出前清理个人信息。

---

## 9.8 代码质量工具

建议基线：

### Python

- Ruff；
- Black；
- Pyright/Mypy；
- pytest；
- coverage；
- Bandit 作为辅助而非唯一安全依据。

### JavaScript

- ESLint；
- Prettier；
- Vitest/Jest；
- 可选 TypeScript 或 JSDoc 类型检查。

工具不是目的。先拆纯函数和测试，再提高类型严格度。

---

## 9.9 文档治理

当前文档详细，但存在“旧正文 + 后置 Design Update”模式。

风险是新人只读前半部分就得到错误默认值。

建议：

- 当前行为只保留一份权威说明；
- 历史设计移到 changelog/ADR；
- 默认参数表从 argparse/profile 自动生成；
- CI 校验文档中的关键默认值；
- 每个重大设计使用 ADR：背景、选择、替代、后果。

---

## 10. 不建议采取的“伪改进”

## 10.1 没有评测集就直接换 YOLO

无法回答：

- 新方案真的更准吗；
- 哪些座位变差；
- 事件延迟如何；
- 模型是否跨皮肤；
- 回归来自候选还是分类。

先建立基线再换模型。

## 10.2 为了现代化立刻改成 React + FastAPI + WebSocket

这会同时引入：

- 新构建链；
- 新服务框架；
- 新通信协议；
- 大量迁移风险。

而当前最严重的问题是 dtype、测试和可靠消息窗口，并不是技术栈不够现代。

## 10.3 继续为每个坏帧增加一个 fallback

没有独立负例时，修复目标帧可能扩大误报面。任何新 fallback 必须回答：

- 触发范围；
- 正例数量；
- 负例数量；
- 指标变化；
- 是否能合并已有规则。

## 10.4 把 `confidence` 改名为 probability 就结束

IoU 不会因为改名变成概率。要么叫 `similarity_score`，要么做验证集校准并说明概率语义。

## 10.5 只增加日志，不增加可执行断言

日志能帮助复盘，但不能阻止回归进入主分支。每个历史 issue 最终都应转成测试。

---

## 11. 推荐目标架构

## 11.1 数据流

```mermaid
flowchart LR
    A[Capture Scheduler] --> B[Bounded Frame Queue]
    B --> C[Detector]
    C --> D[Observation Stream]
    D --> E[Temporal FSM / Tracker]
    E --> F[Versioned Event Store]
    F --> G[SSE API]
    G --> H[Frontend Reducer]

    C --> I[Optional Debug Sink]
    F --> J[Replay / Golden Test]
```

## 11.2 关键边界

### Capture Scheduler

- 使用 monotonic deadline；
- 只截最小 bbox；
- 定义队列满时丢旧帧或丢新帧；
- 记录 capture_ts。

### Detector

- 纯函数或近似纯函数；
- 只读 profile 和模板；
- 不写文件；
- 输出 observation 和 evidence。

### Temporal FSM

- 按毫秒而不是帧数；
- play/clear 独立迟滞；
- 支持 occluded；
- session reset 明确。

### Event Store

- schema version；
- session/event 唯一键；
- SQLite 或单写者 WAL；
- 可按 seq 补发；
- JSONL 作为导出。

### Debug Sink

- 可选；
- 环形容量；
- 只在低置信度、修补、告警时保存；
- 与核心检测解耦。

### Frontend Reducer

- 纯领域函数；
- bridge 批量 apply；
- 明确 confirmed 与 heuristic；
- 可回放和测试。

---

## 12. 分阶段修复计划

## 12.1 第一阶段：立即修复，1~3 天

| 项目 | 验收标准 |
|---|---|
| 修复所有 RGB 差值 dtype | 单元测试覆盖负差，golden replay 差异有报告 |
| Bridge queue 丢失 | `[A,B,C]` 中间失败后保留 `[B,C]` |
| SSE 注册竞态 | 并发发布测试 1 万次无 seq gap |
| 关闭默认 raw/debug | 默认运行不生成 PNG |
| 补 K/A 主牌模板 | 启动类别校验通过 |
| 统一顺子规则 | Python/JS 共享用例全部一致 |
| 子进程启动错误传播 | 错误 Python 路径时 health 明确 failed |

## 12.2 第二阶段：建立质量门禁，1~2 周

- `pyproject.toml` 和 lock；
- Ruff/Black/Pyright；
- JS lint/test；
- 颜色、模板、规则、latch 单测；
- 脱敏 replay fixture；
- 帧级和事件级 golden；
- CI；
- 关键性能预算。

验收：

```text
任何模板、阈值、规则修改都必须自动给出：
- 新增正确
- 新增错误
- 消失正确
- 消失错误
- 事件级差异
- 性能差异
```

## 12.3 第三阶段：模块化和协议，2~4 周

- 拆 table detector；
- 引入 `DetectorProfile`；
- 模板构建与 runtime 分离；
- 事件加入 schema/session；
- reducer 从 DOM 拆出；
- stdout/Queue 或 SQLite 替代实时 JSONL tail；
- seq gap/resync；
- 运行指标。

## 12.4 第四阶段：算法升级，4~8 周

在评测基线上比较：

1. 当前模板；
2. 保比例 padding + soft matching；
3. 候选 + 轻量 CNN/background；
4. 候选 + tracker/FSM；
5. 必要时端到端 detector。

选择标准：

- 事件级 F1；
- 重复率；
- P95 延迟；
- CPU/内存；
- 跨牌局、分辨率和皮肤表现；
- 调试和回滚成本。

---

## 13. 建议的修复优先级

如果资源有限，建议严格按以下顺序：

```text
1. uint8 颜色差值
2. 最小 golden replay
3. Bridge 两个丢事件问题
4. 默认无限截图
5. K/A 主牌模板
6. Python/JS 规则一致性
7. session/schema
8. 子进程和运行异常恢复
9. profile/依赖/模板治理
10. 模块化
11. 轻量 CNN 和时序 FSM
12. 端到端检测器评估
```

原因：

- 第 1 项是确定性正确性错误；
- 第 2 项为后续所有修改提供安全网；
- 第 3~8 项直接影响数据完整性和长期运行；
- 第 9~10 项提升可维护性；
- 算法升级应放在可量化基线之后。

---

## 14. 本次验证证据

已执行：

```text
python -m py_compile recognize_card_ranks.py realtime_card_events.py
                     card_plugin/auto_bridge.py card_plugin/ui_only_server.py
结果：通过

node --check card_plugin/app.js
node --check card_plugin/bridge_client.js
结果：通过

离线 replay 前 5 帧和前 30 帧
结果：程序可执行；前 30 帧关闭 raw/debug 后约 11.033 秒
```

额外验证了 NumPy 下溢：

```text
uint8(130) - uint8(150) = 236
int16(130) - int16(150) = -20
```

并在真实 replay 前 5 帧观察到普通 red mask 每帧多入约 1544~1608 个像素；加入桌面 `card_zone` 后仍多入约 564~595 个像素。

限制：

- 当前没有 ground truth；
- 运行成功不能证明准确；
- 尚未修改任何上述源码问题；
- 本文是设计审查和整改依据，不是已完成修复报告。

---

## 15. 最终结论

## 15.1 应保留的核心思想

- 视觉、时序、领域三层分离；
- 手牌和桌面不同候选策略；
- 候选、分类、上下文、负样本级联；
- mask 级按钮抑制；
- replay 和阶段可视化；
- 事件作为前端状态事实源；
- 本地默认回环和手工降级路径。

## 15.2 必须正视的问题

最严重的不是“没有使用深度学习”，而是：

1. RGB 差值存在 `uint8` 下溢，直接影响核心 mask；
2. 没有自动回归，无法安全修改已有规则；
3. Bridge 存在确定丢事件路径；
4. 默认无限保存截图；
5. 主牌模板和跨语言规则不完整/不一致；
6. 协议没有 session/schema；
7. 规则、配置、模板和文档缺少版本治理。

## 15.3 是否符合业内最佳实践

对“快速验证的个人本地工具”而言，当前选型和多项局部设计是合理的；对“可维护、可验证、长期运行的产品”而言，还不符合完整的业内基线。

真正的最佳实践不是简单替换技术栈，而是：

```text
数值计算正确
-> 有独立评测和自动回归
-> 协议可靠且可恢复
-> 配置和资产可版本化
-> 默认安全、最小留存
-> 性能可测量
-> 再根据数据选择传统、混合或深度学习方案
```

项目下一阶段的关键目标应从“继续修更多问题帧”转为“让每一次修复都可验证、可回归、可解释、可发布”。
