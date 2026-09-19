# card_detect 技术架构、实现解析与面试手册

> 文档定位：这不是简单的代码导览，而是一份可以用于项目答辩、技术面试和后续重构决策的源码级分析。
>
> 分析基线：当前 `master`，提交 `9881959`。结论以源码为准；仓库中的旧文档存在少量默认值和阈值漂移。

---

## 1. 执行摘要

`card_detect` 是一个面向腾讯掼蛋固定游戏界面的本地实时辅助系统。它完成四件事：

1. 从截图或离线回放帧中识别自己的手牌、四个座位的桌面出牌和主牌等级；
2. 识别红桃主牌，即“逢人配/红配”；
3. 把逐帧识别结果稳定成 `init_hand`、`play`、`clear` 事件；
4. 将事件通过本地 Python Bridge 和 SSE 推送到纯前端计牌页面，计算剩余牌、断牌、王分布、游位和风险提示。

项目不是“通用扑克牌识别器”，而是一个**针对固定 UI、固定字体、固定座位布局优化的领域视觉系统**。它只识别计牌所需的点数和红配，不识别普通牌的完整花色。

核心选型是：

- Python；
- Pillow 截图与图像读写；
- NumPy 像素运算；
- `scipy.ndimage` 形态学和连通域；
- 二值模板 IoU 分类；
- 多帧签名去抖；
- JSONL 事件；
- Python 标准库 HTTP Server + SSE；
- 原生 HTML/CSS/JavaScript。

### 1.1 一句话评价

**这是一个对单机、固定皮肤、低数据量场景很务实的传统视觉原型，但目前还不是可稳定发布、可跨皮肤泛化、可长期无人值守的生产系统。**

### 1.2 最值得在面试中强调的亮点

- 没有盲目上深度学习，而是根据类别少、字体固定、需要可解释调试的约束选择传统视觉；
- 将“单帧看见了什么”和“多帧应该发什么事件”分层；
- 对按钮遮挡、炸弹动画、JOKER 碎片、座位边界等真实问题做了系统复盘；
- 建立了白底上下文、负模板、牌型约束和时序去抖等多级防线；
- 提供离线 replay、调试叠加图和 1~10 阶段可视化包，问题定位能力较强；
- 从视觉识别一直打通到 SSE 和前端领域计算，是完整端到端项目。

### 1.3 最需要诚实说明的不足

- 没有依赖清单、自动测试、CI 和可提交的 golden replay；
- `detect_table_ranks()`、事件主循环和 `app.js` 都已经成为大函数/大文件；
- 视觉规则对当前分辨率、纵横比、皮肤和动画高度耦合；
- 模板和阈值缺少独立验证集，存在“修一帧、坏另一帧”的过拟合风险；
- Bridge 存在客户端排队事件丢失和 SSE 注册竞态；
- Python 与前端的顺子规则不一致；
- 默认保存原始帧和 debug 帧，长期运行有磁盘与隐私风险；
- `confidence` 实际主要是 IoU 或 IoU 均值，不是经过校准的概率。

---

## 2. 项目目标、边界与使用场景

## 2.1 输入

系统支持两类输入：

- 实时模式：`PIL.ImageGrab.grab()` 截取全屏或 `--bbox` 指定区域；
- 离线模式：`--frame-dir` 读取 PNG/JPG/JPEG/BMP/WebP 回放帧。

实时入口位于 `realtime_card_events.py:821-826, 1046-1485`，单帧入口位于 `recognize_card_ranks.py:2434-2533`。

## 2.2 输出

识别层输出三类事件：

- `init_hand`：稳定的 27 张初始手牌；
- `play`：某座位稳定出现一组合法出牌；
- `clear`：某座位之前的桌面牌稳定消失。

Bridge 再将它们转换为网页事件：

- `init_hand -> kind:init`；
- `play -> kind:play`；
- `clear` 被网页忽略，因为计牌只需要累计出牌。

## 2.3 明确的非目标

当前实现不是：

- 通用 OCR；
- 通用扑克牌检测 SDK；
- 对任意游戏皮肤都鲁棒的模型；
- 完整花色识别器；
- 自动出牌 AI；
- 精确概率求解器；
- 多用户公网服务。

前端的三家牌量是基于约束和业务启发式得到的区间，不是统计概率，也不是全局联合求解的唯一答案。

---

## 3. 仓库结构与职责

| 路径 | 职责 |
|---|---|
| `recognize_card_ranks.py` | 单帧视觉识别：主牌、手牌、桌面牌、红配 |
| `realtime_card_events.py` | 实时/离线循环、座位切分、牌型修补、时序去抖、事件输出 |
| `templates/` | 普通牌面正模板 |
| `trump_rank_templates/` | 主牌指示器模板 |
| `negative_templates/` | 已知 UI/花色/伪候选负模板 |
| `card_plugin/auto_bridge.py` | 启动识别器、tail JSONL、HTTP/SSE 服务、事件转换 |
| `card_plugin/bridge_client.js` | 浏览器桥接状态机、恢复、排队、去重、重连 |
| `card_plugin/app.js` | 输入解析、牌型规则、计牌状态、约束推断、持久化和渲染 |
| `card_plugin/index.html` | 页面结构 |
| `card_plugin/style.css` | 页面样式、响应式布局和动画 |
| `card_plugin/ui_only_server.py` | 不启动识别器的纯静态页面服务 |
| `docs/project_guide.md` | 原有实现导览和调试指南 |
| `docs/issues.md` | 真实问题、根因、修复和回归记录 |
| `wenbo_generate_table_debug_pack.py` 等 | 分阶段图像调试工具 |
| `replay/raw`、`replay/debug` | 本地回放输入和调试输出，当前被 Git 忽略 |

当前源码规模大致为：

- `recognize_card_ranks.py`：2537 行；
- `realtime_card_events.py`：1489 行；
- `card_plugin/auto_bridge.py`：512 行；
- `card_plugin/app.js`：2344 行；
- `card_plugin/style.css`：1146 行。

这说明项目已超过“几个脚本”的复杂度，应该开始按领域模块拆分。

## 3.1 主要运行方式

```powershell
# 单帧识别
python recognize_card_ranks.py --image replay/raw/frame_000033.png --debug-out replay/debug/debug_one.png

# 离线事件回放；显式关闭二次保存，避免污染输入和额外 I/O
python realtime_card_events.py --frame-dir replay/raw --jsonl - --detail-log - --simple-log - --save-frame-dir "" --save-debug-dir ""

# 实时识别
python realtime_card_events.py --bbox 0,0,1119,696

# 识别器 + 网页自动桥接
python card_plugin/auto_bridge.py --open-browser --bbox 0,0,1119,696

# 仅启动手工计牌网页
python card_plugin/ui_only_server.py --open-browser
```

运维注意：

- 相对模板路径以当前工作目录为基准，建议从仓库根目录启动；
- `--clear-replay` 会清理 `replay/` 下已有内容，代码虽有路径保护，但仍是破坏性操作，不应放进无确认的日常启动命令；
- 自动 Bridge 会把未识别的参数透传给 `realtime_card_events.py`；
- 默认 raw/debug 保存是开启的，长期运行时应显式传空目录，或先按本文建议修改默认值；
- `file://` 可手工使用页面，但自动 Bridge 只在 HTTP(S) 页面启动。

---

## 4. 技术栈分析

## 4.1 Python 视觉与事件层

| 技术 | 用途 | 评价 |
|---|---|---|
| Python 3 | 主语言、CLI、事件处理、Bridge | 研发效率高，适合快速迭代和图像实验 |
| NumPy | RGB 阈值、布尔 mask、数组计算 | 对整图像素运算高效，代码直接 |
| Pillow | 图片读写、最近邻缩放、截屏、debug 绘制 | 依赖轻，满足当前需求 |
| SciPy `ndimage` | opening/closing、dilation、label、find_objects | 无需 OpenCV 即可完成核心形态学 |
| `argparse` | 命令行参数 | 适合脚本工具，但配置已逐渐过多 |
| `dataclasses` | 检测和事件模型 | 简单清晰，但缺少运行时 schema 校验 |
| JSON/JSONL | 事件输出和本地 IPC | 可检查、可回放，但不等于可靠消息队列 |
| `http.server` | 静态文件、API、SSE | 本机工具足够，公网/多用户不合适 |

仓库没有 `requirements.txt`、`pyproject.toml` 或锁文件。分析机器上观测到的环境是：

- Python 3.13.5；
- NumPy 2.3.2；
- Pillow 12.1.1；
- SciPy 1.17.1。

这些只是本次运行环境，不是项目声明的兼容版本。

## 4.2 前端

前端是无框架、无打包器的原生技术栈：

- HTML5；
- ES6 JavaScript；
- CSS Variables、Grid、媒体查询、动画；
- `localStorage`；
- `EventSource` SSE；
- 原生 `<dialog>`。

优点：

- 可直接打开或启动一个极轻的本地服务；
- 无 npm 安装和构建链；
- 对个人工具部署成本最低。

缺点：

- `app.js` 同时承担领域规则、状态、存储和 DOM；
- 全局函数是 Bridge 的隐式接口；
- 缺少单元测试和模块边界；
- 每次事件全量重算并重建大量 DOM，事件增长后会出现 O(E²) 累计成本。

## 4.3 为什么没有 OpenCV

当前形态学、连通域、缩放和读图能力已由 NumPy、SciPy、Pillow 覆盖。没有 OpenCV 并不是缺陷本身。

引入 OpenCV 的实际收益可能是：

- 更丰富的轮廓、距离变换、模板匹配和透视校正工具；
- 统一的图像处理 API；
- 某些操作的性能更好。

但 OpenCV 不会自动消除硬编码 ROI、模板偏置和规则补丁。是否迁移应由 profiler 和回归指标决定，而不是由技术流行度决定。

---

## 5. 总体架构

## 5.1 逻辑分层

```mermaid
flowchart TD
    A[屏幕截图 / replay 帧] --> B[单帧视觉识别]
    B --> B1[主牌等级]
    B --> B2[自己的手牌]
    B --> B3[桌面牌]
    B1 --> C[红配标记]
    B2 --> C
    B3 --> C
    C --> D[座位切分与规则修补]
    D --> E[多帧 StableLatch]
    E --> F[init_hand / play / clear JSONL]
    F --> G[auto_bridge.py]
    G --> H[内存事件缓存 + SSE]
    H --> I[bridge_client.js]
    I --> J[app.js 计牌状态和约束推断]
    J --> K[计牌面板 / 风险提示 / 回放]
```

## 5.2 部署进程与线程

自动模式下：

```text
auto_bridge.py 主进程
├─ ThreadingHTTPServer
│  ├─ 静态页面
│  ├─ /api/state
│  ├─ /api/events SSE
│  └─ /api/control/recognizer
├─ recognizer-bridge daemon thread
│  └─ realtime_card_events.py 子进程
│     └─ JSONL -> tmp_seq/bridge_events_live.jsonl
└─ tail-jsonl-events daemon thread
   └─ tail JSONL -> BridgeState -> EventHub -> SSE
```

这是一个典型的本地工具架构：易理解、易观察，但多了一次磁盘落地和 150ms 轮询。

## 5.3 分层的核心价值

单帧层回答：

> 当前这一帧里可能有哪些牌，它们在哪里，像什么点数？

事件层回答：

> 这些观察是否连续稳定，是否构成合法牌型，是否应该形成一条新事件？

前端领域层回答：

> 已知初始手牌和全部出牌后，外面还剩多少，每家可能持有哪些牌？

把三种问题分开，是当前架构最正确的决策之一。

---

## 6. 核心数据模型与协议

## 6.1 `DetectResult`

定义于 `recognize_card_ranks.py:123-128`：

```python
@dataclass
class DetectResult:
    rank: str
    score: float
    bbox: Tuple[int, int, int, int]
    is_wildcard: bool = False
```

含义：

- `rank`：`2..10,J,Q,K,A,BLACK_JOKER,RED_JOKER`；
- `score`：最佳模板 IoU；
- `bbox`：原图像素坐标；
- `is_wildcard`：是否为红桃主牌。

注意：`score` 不是统计概率。

## 6.2 `CardItem`

定义于 `realtime_card_events.py:93-97`：

```python
@dataclass
class CardItem:
    rank: str
    wildcard: bool
```

它将视觉层的 bbox 和 score 去掉，只保留事件消费者需要的信息。

## 6.3 `Event`

定义于 `realtime_card_events.py:99-111`：

```python
@dataclass
class Event:
    ts: float
    frame_id: int
    event_id: int
    frame_event_idx: int
    type: str
    player: str
    cards: List[CardItem]
    signature: str
    confidence: float
    trump_rank: str = ""
    hand_snapshot_frame_id: Optional[int] = None
```

重要字段：

- `event_id`：进程内递增；
- `frame_event_idx`：同一帧多事件的顺序；
- `signature`：例如 `"6* 6 7"`；
- `hand_snapshot_frame_id`：区分“手牌在哪一帧稳定”和“init_hand 在哪一帧真正发出”。

协议当前缺少：

- `schema_version`；
- `session_id/game_id`；
- `capture_ts` 与 `processed_ts` 的区分；
- detector/profile/template 版本；
- 输入源和原始文件标识。

因此进程重启后 `event_id` 会重置，跨局和跨版本去重并不可靠。

## 6.4 签名

`cards_signature()` 将牌按空格连接，并给红配加 `*`：

```text
3 3 3 9 9
6*
BLACK_JOKER
```

签名承担：

- 帧间一致性比较；
- 已发事件去重；
- 日志可读展示。

风险是桌面牌保留检测顺序。如果同一组牌的检测顺序抖动，可能形成不同签名；反之，连续两次真实出完全相同的牌，如果中间 `clear` 没有稳定出现，也可能被吞掉。

---

## 7. 单帧视觉识别详解

核心文件是 `recognize_card_ranks.py`。

## 7.1 坐标与尺度系统

参考分辨率：

```python
REFERENCE_W = 1125
REFERENCE_H = 699
```

牌角参考窗口：

```python
RANK_WIN_W = 34
RANK_WIN_H = 46
```

项目混合使用两种尺度方式：

1. ROI 常按实际 `w/h` 比例计算；
2. 很多长度通过 `scaled(value, width)` 只按宽度缩放；
3. 主牌固定框通过 `sx=w/1125`、`sy=h/699` 分别缩放。

这意味着系统支持“近似等比缩放”，但不真正支持任意纵横比、DPI、黑边或非等比窗口拉伸。

例如桌面候选 ROI 的当前源码值是：

```text
x = 0.11w ~ 0.89w
y = 0.22h ~ 0.46h
```

见 `recognize_card_ranks.py:608-610`。旧文档中的 `0.08w~0.92w` 已经过时。

## 7.2 模板资产

当前资产统计：

- 普通正模板：95 张，14 类；
- 主牌模板：26 张，11 类；
- 负模板：5 张。

普通模板分布不均：

```text
10:3, 2:4, 3:10, 4:7, 5:5, 6:6, 7:9,
8:12, 9:3, A:6, J:2, K:5, Q:9, JOKER:14
```

主牌模板缺 `K` 和 `A`，但代码允许的主牌集合包含 `K/A`。这意味着自动主牌识别在这两类上存在确定性的资产缺口。

模板文件名通过第一个下划线前的文本确定标签，例如：

```text
Q_1.png -> Q
JOKER_14.png -> JOKER
```

模板目录还承担“模型参数”的角色，但目前没有 manifest 记录：

- 来源帧；
- bbox；
- 适用皮肤/profile；
- 文件哈希；
- 正/负类别；
- 验证指标；
- 资产版本。

## 7.3 前景 mask

普通牌面前景由黑色和深红色构成，见 `recognize_card_ranks.py:204-237`：

```python
black = (mx < 170) & ((mx - mn) < 65)
red = (
    (r > 125)
    & ((r - g) > 36)
    & ((r - b) > 36)
    & (g < 170)
    & (b < 170)
)
fg = black | red
```

之后执行：

```python
binary_opening(2x2)
binary_closing(2x2)
```

直觉：

- opening 去小噪声；
- closing 连接轻微断笔；
- 不执行 `fill_holes`，因为 4/6/8/9/Q 的内部结构是重要判别特征。

`prune_rank_components()` 会过滤与主体无关的小连通域；但对竖排 JOKER 的多组件瘦高字形保留原 mask。

## 7.4 归一化与 IoU

前景会裁到最紧 bbox，再最近邻拉伸到 `48×64`：

```python
normalize_mask(mask, out_w=48, out_h=64)
```

IoU：

\[
IoU(A,B)=\frac{|A\cap B|}{|A\cup B|}
\]

分类策略：

1. 与每一张模板计算 IoU；
2. 同 rank 取最大分；
3. 所有 rank 再取最大分。

优点：

- 简单、快、可视化强；
- 分数能回溯到具体模板；
- 小类别固定字体场景有效。

缺点：

- 紧裁后直接拉伸，不保持宽高比；
- 对 1~2 像素位移、断笔、粘连、遮挡敏感；
- 模板更多的类别有更多机会取得偶然最大值；
- 最大 IoU 不是经过校准的置信概率。

## 7.5 普通 rank 分类的特殊规则

`classify_rank()` 位于 `recognize_card_ranks.py:727-805`。

除最大 IoU 外，还有两类重要救援：

### JOKER 偏好

当字形瘦高，且 JOKER 分数与冠军接近时，优先 JOKER。对局部遮挡的小王还有更宽松的弱分 fallback。

识别成通用 `JOKER` 后，再通过红色墨水比例区分：

```text
red_ratio >= 0.30 -> RED_JOKER
否则 -> BLACK_JOKER
```

### 3 与 8 的粘连修复

当 8 只小幅领先 3 时，对前景做轻量纵向 opening/closing，再重新比较 3/8，试图断开把 3 误变成 8 的水平桥。

这体现了项目的基本策略：

> 模板负责主分类，形态学和领域形状先验只处理已知混淆。

## 7.6 手牌检测

入口：`detect_hand_ranks()`，见 `recognize_card_ranks.py:2336-2376`。

完整流程：

```mermaid
flowchart LR
    A[手牌 ROI] --> B[白色牌左边缘]
    B --> C[每列多 offset 扫描牌顶]
    C --> D[牌角固定窗口]
    D --> E[前景归一化]
    E --> F[模板 IoU]
    F --> G[负模板否决]
    G --> H[红配标记]
    H --> I[同列平滑]
```

### 7.6.1 左边缘

`find_hand_card_edges()` 在 `0.43h~0.92h` 区域检测非白到白的列跳变：

```python
left[:, 1:] = white[:, 1:] & (~white[:, :-1])
score = left.sum(axis=0)
```

使用 98 分位和最小峰值约束选候选列，并用最小 x 间隔去重。

### 7.6.2 牌顶

`detect_card_tops_for_edge()` 对每个左边缘尝试多个右移 offset：

```text
8, 12, 16, 20, 24, 28, 32
```

在窄竖条上找白度从 `<0.35` 跳到 `>=0.75` 的位置，并检查后续窗口平均白度。候选还会经过：

- y 范围过滤；
- 约 30 像素去重；
- 与预期约 42 像素层距的规则性评分；
- 偏好靠近 rank/suit 间隙的 offset；
- 上层牌被遮挡时的高起点候选救援。

### 7.6.3 同列平滑

`smooth_column_predictions()` 利用“同一 x 列往往是同点数叠牌”的布局先验：

- 三张以上时，低分少数项可改成众数；
- 四张以上的单异常需要更明显的置信度差；
- 两张列中，下层明显更可靠时可覆盖上层；
- wildcard 不允许被这类规则重写。

所以正确顺序必须是：

```text
detect_hand_ranks
-> mark_wildcards
-> smooth_column_predictions
```

风险：如果不同 rank 因布局恰好共享同一 x 列，平滑可能制造错误。

## 7.7 主牌等级识别

主牌框在参考坐标中固定为：

```text
left  = (73, 97, 104, 134)
right = (130, 97, 161, 134)
```

流程：

1. 分别按 `sx/sy` 裁左右框；
2. 提取 dark/red/blue 前景；
3. 只保留最大连通域；
4. 归一化到 48×64；
5. 与主牌模板做 IoU；
6. 左右相同则平均分过门限后接受；
7. 左右不同时，如果一侧颜色 active 明显更强，则可接受该侧。

默认最小分是 `0.75`。实时层还要求默认连续 2 帧稳定。

旧文档中“左右不一致必定返回 None”的描述不再准确。

## 7.8 桌面牌检测

`detect_table_ranks()` 位于 `recognize_card_ranks.py:1424-2215`，约 792 行，是项目最复杂、风险最高的函数。

### 7.8.1 基础 mask

`build_text_mask_near_cards()`：

1. 找 RGB 三通道都大于 205 的白色牌面；
2. 用 `9×9` dilation 扩展成 `card_zone`；
3. 只保留 `card_zone` 附近的黑色或深红文字；
4. 做 2×2 opening/closing。

核心思想是：

> 不是所有黑红文字都可信，只相信靠近白色牌面的文字。

### 7.8.2 UI 抑制

进入连通域之前依次处理：

1. `suppress_action_prompt_buttons()`：中央“不出/提示/出牌”；
2. `suppress_right_jiabei_button()`：右侧“加倍”；
3. `suppress_center_bomb_overlay()`：炸弹暖色动画；
4. `suppress_thin_horizontal_bridges()`：UI 横线造成的细桥。

按钮抑制不是简单删除固定矩形，而是：

- 限制中心 lane；
- 检测蓝/黄色按钮体；
- 支持三按钮和两按钮布局；
- 校验组件面积、宽高和 aspect；
- 用近似圆角矩形 carve；
- 失败时宁可不删，也不做过宽 fallback。

这比“出现按钮就跳过整帧”更合理，因为遮挡帧中仍可能有有效出牌。

### 7.8.3 连通域与 shape gate

基础普通候选大致要求：

- 宽约 10~32；
- 高约 24~38；
- 面积至少约 80；
- 位于桌面候选 ROI。

但真实画面会出现：

- rank 与花色粘连，变高；
- rank 与按钮/边框粘连，变宽；
- JOKER 竖排文字破碎成多块；
- JOKER 与动画合成超大 blob；
- 自己或边家牌被按钮遮挡。

因此源码存在多类救援分支：

- 瘦高 JOKER；
- 多碎片竖向合并；
- side oversized JOKER 列投影切片；
- top oversized JOKER 列投影切片；
- center wide blob 拆分；
- near-wide/oversized rank 多宽度试裁；
- tall rank+suit 只裁顶部；
- bomb active 时放宽 wide blob；
- 通用宽块 rank slice rescue。

这些规则显著提升当前 replay 的召回率，也形成了“补丁森林”。

### 7.8.4 白底上下文

`table_context_ok()` 不只问“像不像某个字”，还问“它周围像不像一张白牌”。

主要有两个窗口：

- `ctx_white_full`：rank 框向右、向下扩展；
- `ctx_white_top`：只看 rank 同高度附近。

正常情况要求 full 白底足够；侧边低排被按钮遮挡时，允许使用 top 白底和按钮 overlap 做窄范围放宽。

这解决了很多“候选和分类都正确，但按钮让下方白底变低”的漏检。

### 7.8.5 去重

最终候选按 score 降序，如果中心点 x/y 都在约 10 像素内，则只保留高分项。

这不是标准 bbox IoU NMS。优点是简单；缺点是紧邻真实牌或不同救援分支可能互相误删。

## 7.9 负模板

负模板与正模板使用类似的前景和 48×64 归一化。候选若与任一负模板的最大 IoU `>=0.86`，默认被拒绝。

现有负样本针对：

- 徽章；
- “超级加倍”伪 JOKER；
- self 假 top 10；
- 黑桃 10 花色碎片；
- top 假 2。

优点：

- 修复已知稳定误检非常快；
- 可以直接解释“像哪个负样本”。

缺点：

- 容易记住某一帧、某一缩放和某一动画；
- 对新噪声无泛化；
- 真实牌可能与负模板相似，需要额外 bypass；
- 正负分数没有统一 margin 决策。

## 7.10 红配识别

`mark_wildcards()` 只有在以下条件同时成立时标记红配：

1. 主牌已经识别；
2. 该牌的 rank 等于主牌 rank；
3. rank 旁边/下方 probe window 有足够黄色或橙色像素；
4. 周围白牌比例足够。

当前主要门限：

```text
yellow count >= 80
yellow fraction >= 0.045
hand white fraction >= 0.22
table white fraction >= 0.15
```

桌面模式会排除中央操作按钮 carve 区，避免黄色“出牌”按钮被误当红配标志。

风险是像素计数 80 没有随 probe 面积或分辨率显式归一化，小窗口、压缩和色彩管理会影响结果。

---

## 8. 多帧事件层详解

核心文件是 `realtime_card_events.py`。

## 8.1 同步主循环

系统没有内部异步识别流水线。每帧依次执行：

```text
读取/截屏
-> 主牌识别
-> 手牌识别
-> 桌面识别
-> 保存 raw/debug（默认开启）
-> init_hand 状态机
-> 座位切分
-> 牌型修补
-> StableLatch
-> 写事件
-> 实时模式 sleep
```

优点：

- 顺序确定；
- 不需要锁；
- event_id 简单递增；
- 离线复现容易。

缺点：

- 截屏、识别、PNG 编码、日志写入互相阻塞；
- 任意阶段慢都会降低真实采样率；
- 不能使用有界队列吸收短时抖动；
- 异常会直接终止整个循环。

## 8.2 `StableLatch`

见 `realtime_card_events.py:829-849`。

逻辑可以表示为：

```python
if sig == candidate_sig:
    candidate_cnt += 1
else:
    candidate_sig = sig
    candidate_cnt = 1

ready = (
    candidate_cnt >= stable_frames
    and sig != emitted_sig
)
```

默认 `stable_frames=2`。

它解决：

- 单帧误检；
- 单帧漏牌；
- 短暂动画污染；
- 重复发送同一稳定状态。

它不解决：

- 连续多帧都稳定错误；
- 同一组牌顺序抖动；
- 两次相同出牌之间 clear 未稳定；
- 不同类型需要不同时间门限；
- 实际 FPS 抖动下“2 帧”的时间意义变化。

## 8.3 主牌状态

主牌必须连续多帧相同。任何空检测都会清空候选计数。一旦 `trump_rank` 被确认，自动检测停止，成为一次锁存。

优点是避免动画期间主牌反复跳变；缺点是如果第一次稳定确认错误，之后没有自动恢复机制。

## 8.4 `init_hand` 状态机

`init_hand` 是整条事件流的硬门闩：没有完成初始手牌，桌面事件不发出。

过程：

1. 手牌数量至少达到 `--min-init-hand`，默认 17；
2. 手牌签名至少稳定 2 帧；
3. 选择快照；等待期间只用“牌更多的稳定快照”替换；
4. 默认要求达到 27 张目标；
5. 等主牌稳定，或者达到主牌等待超时；
6. 在冻结帧上重新标记 wildcard；
7. 发出一次 `init_hand`。

优点：

- 初始状态完整性高；
- 能解释“手牌早已稳定但主牌晚到”；
- `hand_snapshot_frame_id` 保留了冻结帧证据。

边界问题：

- 一直识别不到 27 张时，没有“手牌总等待超时”；
- 等待期间桌面事件直接丢弃且不会补放；
- 一旦 `init_hand_done=True`，不会自动开启下一局；
- 重启后状态丢失并重新发 `init_hand`。

## 8.5 座位切分

桌面候选按 bbox 中心分给：

- `left`；
- `top`；
- `right`；
- `self`。

基本边界见 `realtime_card_events.py:247-279`：

```text
left:  cx < 0.30w
right: cx > 0.70w
top:   cy < 0.36h
self:  中央且位于 top 下方
```

随后执行：

- 排除手牌区域泄漏；
- 同行 singleton 边界修复；
- 每座位只保留主要水平行；
- 按 x/y 排序。

`repair_singleton_row_split()` 用邻近座位簇将硬边界附近的单牌并回。这比继续放宽 rank 检测更符合问题分层，但仍是几何启发式。

## 8.6 牌型与后处理

每个座位依次执行：

1. `repair_singleton_rank_outlier()`；
2. `suppress_vertical_same_rank_duplicates()`；
3. `suppress_mixed_joker_with_nonjoker()`；
4. `repair_low_confidence_by_pattern()`；
5. 再次去垂直重复；
6. `stabilize_same_rank_count_dropout()`；
7. 合法牌型门禁。

支持的 Python 牌型：

- 单张；
- 对子；
- 三张；
- 三带二；
- 5 张顺子；
- 三连对；
- 钢板；
- 4 张及以上同点炸弹；
- 四王炸。

### 8.6.1 低置信度牌型修补

如果原结果不是合法牌型，最多选 3 张低于阈值的牌进行替换搜索。

候选规模约：

\[
15^3=3375
\]

每个组合再做牌型匹配。3 FPS 原型中可能可接受，但不应无限扩大。更合理的优化是只使用每张牌视觉分类的 top-k，而不是遍历全部 rank。

更重要的风险是：

> 牌型合法只说明“这个解释可行”，不说明“它就是真实出牌”。

当前优先级还可能偏向炸弹等高优先牌型。应记录修补前后、视觉 margin 和改动数量。

## 8.7 `play` 和 `clear`

非空合法签名稳定后发 `play`。

空签名稳定且上次已发非空时发 `clear`。同点数 4 张及以上组合还有一次额外 clear grace，避免动画遮挡造成：

```text
play -> 假 clear -> 同一 play 再次出现
```

`clear` 比 `play` 更需要保守，因为错误 clear 会让相同桌面牌重新被当成新事件。

## 8.8 捕获频率

实时模式在所有处理完成后再执行：

```python
time.sleep(1 / fps)
```

所以真实周期是：

\[
T_{actual}=T_{process}+T_{sleep}
\]

而不是固定 `1/fps`。

本次在当前机器上执行 30 帧离线识别，关闭 raw/debug 保存，墙钟约 11.033 秒，即约：

```text
0.368 秒/帧
2.72 帧/秒
```

这只是一次环境相关的观察，不是正式 benchmark，也不能证明准确率。若实时模式仍额外 sleep 0.333 秒，则在类似处理耗时下理论上只有约 1.43 FPS，且截图和默认 PNG 保存还会进一步增加成本。

正确调度应使用 `time.monotonic()` 和下一帧 deadline：

```text
next_deadline += 1/fps
sleep(max(0, next_deadline - monotonic()))
```

如果处理已经落后，应定义丢帧或降级策略，而不是继续累计延迟。

## 8.9 默认落盘问题

参数帮助说保存目录是“Optional”，但默认值非空：

```text
--save-frame-dir  ./replay/raw
--save-debug-dir  ./replay/debug
```

因此默认每帧保存两张 PNG。按 3 FPS 计算：

```text
每小时 10,800 张原图 + 10,800 张 debug 图
```

本地仓库当前总大小约 1.5GB，`replay/raw` 和 `replay/debug` 各接近千帧。长期运行可能：

- 填满磁盘；
- 降低实时帧率；
- 留存昵称、牌局和屏幕隐私。

生产默认应关闭，改为显式 `--record-raw/--record-debug`，并提供环形保留、容量上限和脱敏策略。

---

## 9. Bridge 与 SSE 详解

## 9.1 服务端 API

`auto_bridge.py` 同时提供静态页面和 API：

| API | 作用 |
|---|---|
| `GET /api/health` | 返回服务和识别器存活状态 |
| `GET /api/state` | 返回内存事件快照、next_seq、warning、识别器命令 |
| `GET /api/events?since=N` | SSE backlog + 实时事件 |
| `POST /api/control/recognizer` | 当前仅支持 `stop` |

SSE 每 20 秒发送 keepalive，事件包含：

```text
id: <seq>
event: bridge
data: <json>
```

## 9.2 服务端状态

`BridgeState` 维护：

- 单调 `seq`；
- 最近最多 5000 条事件；
- 已见识别器 `event_id` 集合；
- 最近 warning；
- EventHub 客户端队列。

每个客户端队列最多 2048 条，满时丢弃最旧事件。

这适合少量本地页面，但不能在无提示情况下把它当可靠消息传输。

## 9.3 事件转换

识别座位映射：

```text
left  -> up       上家
top   -> partner  对家
right -> down     下家
self  -> self     我
```

牌面快速文本：

```text
RED_JOKER   -> X
BLACK_JOKER -> Y
wildcard    -> H
普通点数     -> 原点数
```

只有合法主牌且恰好 27 张的 `init_hand` 才自动启动网页计牌。

## 9.4 客户端恢复与重连

`bridge_client.js`：

1. 先 `GET /api/state`；
2. 按 seq 消费快照；
3. 使用最新 `lastSeq` 建立 SSE；
4. 断线后 3 秒重连；
5. init 前收到的 play 放进队列；
6. init 成功后回放队列；
7. 按识别 `event_id` 或复合键二次去重。

这个设计比“只连 SSE 不拉快照”更能应对页面刷新。

## 9.5 当前两个 P1 可靠性问题

### 9.5.1 客户端队列丢后续事件

`flushQueue()` 复制并清空队列。如果处理到 B 失败，只把 B 放回并 `break`，B 之后的 C、D 永久丢失。

例：

```text
queue = [A, B, C]
A 成功
B 失败
结果 queue = [B]
C 丢失
```

应把 `queued.slice(failedIndex)` 全部放回。

### 9.5.2 SSE backlog/register 竞态

服务器当前顺序大意是：

```text
读取 events_after(since)
发送 backlog
register client queue
```

如果事件在读取 backlog 后、注册 queue 前发布，它既不在 backlog 中，也没有进入该客户端队列。

更正确的方案：

- 先注册；
- 在同一锁或高水位协议中取得 backlog；
- 发送 backlog 后消费 queue；
- 客户端按 seq 去重；
- 检测 seq gap 后强制 resync。

## 9.6 安全边界

默认监听 `127.0.0.1` 是正确的。但程序允许 `--host 0.0.0.0`，同时：

- API 无认证；
- 控制接口可停止识别器；
- `/api/state` 返回原始事件和识别命令；
- 未校验 Origin/Host；
- 请求体没有大小上限。

建议：

- 非回环地址默认拒绝，除非显式 `--allow-remote`；
- 远程模式强制随机 token；
- 限制 body 大小和连接数；
- 校验 Origin/Host；
- `/api/state` 只暴露必要字段；
- 对外部署使用 TLS、反向代理和鉴权。

---

## 10. 前端计牌领域实现

## 10.1 状态模型

`app.js` 的单一 `state` 保存：

- 是否已开始；
- 主牌；
- 初始手牌；
- 事件数组；
- 回放下标和定时器；
- 快速输入历史；
- 单张/断牌快照；
- 面板显隐。

优点是简单直观；缺点是状态、领域规则、存储和 UI 没有明确模块边界。

## 10.2 牌总量模型

掼蛋使用两副牌，共 108 张，每家初始 27 张。

前端按 key 建模：

- 普通非主点数：8 张；
- 主牌点数的非红桃部分：6 张；
- 红桃主牌 `H_MAIN`：2 张；
- 小王 `SJ`：2 张；
- 大王 `BJ`：2 张。

这使红配既能单独统计，又能在牌型中充当 wildcard。

## 10.3 输入解析

`parseCards()` 支持：

- 中文和英文；
- 全角转半角；
- `10/T/十`；
- `A/1`；
- `小王/大王`；
- `X/Y/H`；
- `红5/5红/♥5` 等红桃主牌形式；
- 忽略普通花色符号。

它将输入统一成：

```text
3..A, H_MAIN, SJ, BJ
```

## 10.4 前端牌型校验

支持：

- 单张；
- 对子；
- 三张；
- 三带二；
- 顺子；
- 钢板；
- 三连对；
- 炸弹；
- 四王炸。

红配可代普通点数，但不能代王。

### 规则漂移

Python 事件层只把“恰好 5 张连续牌”建成顺子目标；前端允许 5~13 张连续单牌。

这会导致：

- 同一输入在前端合法，在识别层被丢弃；
- 自动桥接和手工输入行为不一致；
- 牌型文档无法作为唯一规范。

应先确认产品规则，再建立 Python/JS 共用 JSON 测试向量。

## 10.5 状态归约

`computeGameState()` 每次从初始手牌重新扫描当前回放位置之前的全部事件：

1. 初始化每个 key 的总量；
2. 计算自己的当前手牌和外面剩余；
3. 四家余牌均从 27 开始；
4. 逐条扣除出牌；
5. 推断隐含过牌；
6. 维护自动/手动/规则断牌；
7. 应用冲突修正；
8. 判断炸弹和游位；
9. 产生负数和冲突 warning。

每次从头重算的优点：

- 纯事件溯源思路；
- 回放、撤销容易；
- 不需要维护复杂逆操作；
- 一局百级事件时性能可接受。

缺点：

- 每次新事件都全量扫描；
- 每次还全量持久化和重建 DOM；
- snapshot 恢复逐事件追加时可能形成 O(E²) 成本。

## 10.6 “出即断”和过牌推断

项目使用一套实战启发式，而不是纯规则必然性：

- 非主牌、非王的点数，一家出过后默认该家断此点数；
- 如果该点数属于顺子，不触发“出即断”；
- 主牌和王不自动断；
- 面对敌方单主牌过牌，推断无小王；
- 面对敌方单小王过牌，推断无大王；
- 同盟不压不触发；
- 用户可手工标记断牌；
- 用户可用 `fix` 反证和修正。

这套模型适合提示，但不能表达为确定的游戏真相。

## 10.7 区间收紧

`estimateRank()` 为每个点数分别计算上家、对家、下家的 `[lb, ub]`：

- 断牌玩家 `[0,0]`；
- 手工修正形成下界；
- 每家上界不超过该点数外面剩余和该家总余牌；
- 迭代使用其他两家上下界收紧；
- 若自动断牌造成总容量不足，则按启发式撤销部分自动断牌并补 `+1`；
- 仍不满足则标记冲突。

局限：它按点数独立求解，没有把所有点数与每家总牌数放进一个全局约束系统。因此不同点数分别显示的区间未必能同时实现。

如果产品需要“严格可行上下界”，可使用：

- 最大流；
- 整数线性规划；
- 约束满足问题；
- 对每个查询变量分别求最小/最大可行解。

## 10.8 持久化和回放

`localStorage` 保存：

- 最近主牌和手牌；
- 最近事件 JSON；
- 文本时间线；
- 最后一局完成快照；
- 面板显隐。

优点：零后端、离线可用。

限制：

- `file://` 与 `http://127.0.0.1` 的 origin 不同，缓存隔离；
- 没有 schema version 和 migration；
- 容量有限；
- 原始牌局保存在浏览器本地，缺少清理/导出治理。

回放通过 `replayIndex` 截断事件流，每一步重新归约并渲染。

---

## 11. 功能特点总结

## 11.1 视觉侧

- 实时全屏或 bbox 截图；
- 离线 replay；
- 27 张手牌识别；
- 四座位桌面牌识别；
- 主牌等级识别；
- 红配识别；
- JOKER 大小王颜色区分；
- 正模板和负模板；
- 按钮、加倍、炸弹动画抑制；
- 连通域破碎/粘连救援；
- debug bbox 图；
- 分阶段 mask、连通域和 drop reason 调试包。

## 11.2 事件侧

- `init_hand/play/clear`；
- 多帧稳定；
- 座位分配和边界修复；
- 牌型合法性门禁；
- 低分牌型纠错；
- 同点数组合掉一张保护；
- JSONL、详细日志、简洁日志；
- 同帧事件顺序 ID。

## 11.3 网页侧

- 自动或手工初始化；
- 快速手牌文本输入；
- 四家出牌录入；
- 过牌、断牌、冲突修正；
- 外面剩余牌；
- 三家可能区间；
- 王分布推断；
- 单张/断牌/成火风险；
- 玩家剩余牌和游位；
- 全员余牌可视化；
- 撤销；
- 时间线文本导入；
- 自动回放；
- 最后一局本地恢复。

---

## 12. 技术选型是否合理

## 12.1 传统视觉：在什么条件下合理

当前方案在以下前提下是合理的：

- 只支持一个相对固定的腾讯游戏皮肤；
- 字体和牌角样式稳定；
- 参考纵横比稳定；
- 类别很少；
- 没有足够标注数据；
- 希望 CPU 本地运行；
- 希望每次误检都能解释到 mask、bbox、模板和阈值；
- 产品允许通过 replay 逐例维护。

在这些约束下，模板匹配比直接引入 YOLO 更低成本，也更容易在早期达到可用。

## 12.2 为什么它开始不再是最合理的最终方案

`detect_table_ranks()` 已经出现：

- 多座位特判；
- 多种 JOKER 救援；
- 多种 oversized/wide/tall 分支；
- 多个 UI 按钮和动画抑制；
- 多级白底 fallback；
- 负模板 bypass。

这意味着系统进入“新增场景需要新增规则，新增规则又影响旧场景”的阶段。若目标扩展到：

- 多分辨率；
- 多皮肤；
- 窗口缩放；
- 视频压缩；
- 更多动画版本；
- 稳定长期运行；

继续增加特判将不是成本最优方案。

## 12.3 最推荐的下一代方案

不是立刻端到端重写，而是**混合方案**：

```text
保留现有 ROI/白牌候选
-> 统一候选生成和 bbox 规范化
-> 用轻量 CNN/ONNX 分类 rank + background
-> 使用时序 track/FSM 融合
-> 保留传统规则作为可解释的上下文门禁
```

原因：

- 当前大量问题来自分类和局部形变，轻量分类器能直接改善；
- 现有候选生成在固定 UI 上已有较多经验积累，不必一次丢弃；
- `background` 类能替代一部分手工负模板；
- 数据量要求明显低于端到端检测器；
- 可以逐步 A/B，比一次重写风险低。

---

## 13. 替代方案对比

## 13.1 视觉方案

| 方案 | 优点 | 缺点 | 适用阶段 |
|---|---|---|---|
| 当前二值模板 IoU | 零训练、可解释、CPU、实现快 | 对位移/缩放/动画敏感，规则膨胀 | 当前固定皮肤原型 |
| 改良模板：保比例 padding + soft IoU/Chamfer + 多平移 | 保留可解释性，迁移成本小 | 仍依赖候选和颜色阈值，计算略增 | 短期优化 |
| OpenCV 轮廓 + 自适应 HSV/Lab | 工具丰富，颜色和轮廓处理更成熟 | 不会自动解决布局和规则补丁 | 传统方案重构 |
| 通用 OCR | 接入快，主牌小字符可尝试 | 特殊字体、竖排 JOKER、遮挡效果未必好 | 主牌或辅助验证 |
| 几何候选 + 轻量 CNN 分类 | 对形变/遮挡更稳，可有 background | 需要标注、训练、校准和模型治理 | 最推荐的中期方案 |
| YOLO/RT-DETR 等端到端检测 | 减少连通域特判，可跨布局学习 | 小目标难、需要大量覆盖数据、部署更重 | 多皮肤和产品化后期 |
| 合法官方接口/状态数据 | 几乎无视觉误差、延迟低 | 通常不可用，且必须满足授权、平台规则和合规 | 只有正式接口时优先 |

不建议通过未授权进程注入、内存读取或规避平台机制替代视觉。若没有正式接口，屏幕视觉是更安全的产品边界。

## 13.2 时序方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| 连续 N 帧签名 | 简单、确定、低内存 | 帧率变化影响时间意义，无法表达复杂迟滞 |
| 时间窗多数票 | 对偶发噪声和变帧率更稳 | 引入窗口延迟，冲突处理更复杂 |
| 显式 FSM：EMPTY/APPEARING/VISIBLE/DISAPPEARING | play/clear 可独立门限，可建模遮挡 | 状态更多，需要充分测试 |
| bbox/rank tracking + 概率累积 | 可处理顺序抖动、短时遮挡、同牌重复动作 | 关联和生命周期复杂 |

推荐将“按帧数”升级为“按毫秒 + 状态机”，并保留可配置的最大延迟。

## 13.3 进程通信方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| 当前 JSONL tail | 易看、易留档、低耦合 | 轮询、竞态、无 ACK、会话弱 |
| 直接消费子进程 stdout JSONL | 少一次磁盘 I/O、实现仍简单 | 日志和协议需严格分流 |
| 父子进程内存 Queue | 低延迟、有背压 | 识别器需模块化，进程恢复需设计 |
| SQLite append-only event log | 事务、持久游标、重连补发 | 比 JSONL 稍复杂 |
| Redis/Kafka | 完整消息能力 | 对本地个人工具严重过度设计 |

本项目最合适的是：

- 识别器 stdout/Queue 做实时 IPC；
- SQLite 或可选 JSONL 做审计和回放；
- 不需要 Kafka。

## 13.4 SSE 与 WebSocket

SSE 更符合当前“服务器单向推事件”的需求：

- 浏览器原生；
- 文本协议易调试；
- 重连简单；
- 不需要完整双向通道。

WebSocket 的优势只在于：

- 需要双向控制；
- 需要 ack、gap 重传；
- 高频交互；
- 更复杂的会话协议。

当前不应因为 SSE 竞态就换 WebSocket；先修协议实现。控制 API 继续使用普通 HTTP 即可。

## 13.5 前端框架

React/Vue/Svelte 并不是当前第一优先级。

更高收益的第一步：

```text
domain/cards.js
domain/rules.js
domain/reducer.js
persistence/storage.js
ui/render.js
ui/controllers.js
bridge/client.js
```

先把纯函数模块化并测试。只有组件数量、多人开发和复杂交互继续增长时，再评估框架。

---

## 14. 工程质量与风险分级

## 14.1 P1：发布前阻断项

### 1. 没有自动化回归体系

未发现：

- `tests/`；
- `test_*.py`；
- pytest 配置；
- `package.json`；
- JS 测试；
- CI；
- 可提交的标注 replay manifest。

已有 `docs/issues.md` 很有价值，但人工文档不能代替可执行回归。

### 2. Bridge 客户端队列会丢事件

见第 9.5.1 节。

### 3. SSE 存在事件丢失竞态

见第 9.5.2 节。

### 4. Python/JS 牌型规则不一致

顺子长度定义不同，自动与手工路径可能行为分裂。

### 5. 默认无限保存 raw/debug PNG

造成性能、磁盘和隐私风险。

### 6. 主牌模板缺 K/A

代码宣称支持，但资产不完整。应优先补齐，或在启动时把缺失类别作为硬告警。

## 14.2 P2：重要演进项

### 1. 输入尺度和 profile 不明确

大量长度只按宽度缩放，未对纵横比做统一归一化。

### 2. 规则补丁森林

桌面检测已经过度集中，任何阈值修改影响面大。

### 3. 依赖不可复现

缺少 `pyproject.toml`、版本范围和 Python 版本声明。

### 4. 配置散落

颜色、ROI、按钮、座位、白底、JOKER 阈值散落在源码。应建立带版本的 `DetectorProfile`。

### 5. 协议无 schema/session/version

难以重启恢复、跨版本回放和全局去重。

### 6. 无运行时异常隔离

坏帧、磁盘错误、截图错误、JSON 写入错误都可能终止主循环。

### 7. 每帧始终识别手牌

`init_hand` 完成后仍持续跑完整手牌检测。若不需要手牌动态更新，可降频或关闭。

### 8. 前端大文件和规则重复

Python 与 JS 各自实现牌型，`app.js` 混合领域和 UI。

### 9. 前端区间不是全局联合解

需要明确产品措辞，避免将启发式区间表述为精确概率。

### 10. Bridge 无会话恢复

识别器退出只告警，不自动恢复；重启后 event_id 重置，已见 ID 集合和网页状态没有 session 隔离。

## 14.3 P3：治理和维护项

- 根目录缺少正式 README、LICENSE 和发布说明；
- 无 release tag；
- 多个提交信息为 `backup`，历史意图不清；
- `docs/project_guide.md` 部分默认值和 ROI 已漂移；
- 文档后部用 Design Update 覆盖前部旧设计，新人容易读错；
- 模板缺 manifest、版本、来源和许可说明；
- 运行产物和样例事件的边界不清晰。

---

## 15. 性能与复杂度

设：

- 图像像素数 `P = H×W`；
- 候选数 `C`；
- 正模板数 `T=95`；
- 负模板数 `N=5`；
- 归一化特征像素 `F=48×64=3072`。

## 15.1 视觉复杂度

- 全图颜色 mask、形态学、连通域：近似 `O(P)`；
- 单候选正模板分类：`O(TF)`；
- 负模板：`O(NF)`；
- 多宽度/切片救援：最坏放大为 `O(KCTF)`；
- 手边缘扫描：约 `O(E × offsets × ROI_height)`；
- 主牌：2 个小框 × 26 模板，成本相对小。

主要常数成本来自：

- 多次整图 morphology/label；
- 同一 blob 的重复分类；
- `mark_wildcards(table)` 为按钮 carve 重新在全图 ones mask 上计算；
- 每帧两张 PNG 编码；
- 低分牌型 15³ 搜索。

## 15.2 内存

多个 `H×W` bool mask 和整型 label 同时存在，空间是 `O(P)`。`ndi.label` 的整数数组通常比 bool mask 更重。

## 15.3 优化优先级

不要先凭感觉重写。先埋点：

```text
capture_ms
hand_detect_ms
table_mask_ms
cc_ms
classify_ms
pattern_repair_ms
debug_encode_ms
write_ms
loop_ms
actual_fps
candidate_count
rescue_count
```

随后优先：

1. 默认关闭 raw/debug 保存；
2. `init_hand` 后降低手牌检测频率；
3. 缓存全图颜色通道和按钮 carve；
4. 将模板堆叠为数组并批量算 IoU；
5. 每候选先按形状 shortlist 模板；
6. 牌型修补仅使用 top-k rank；
7. capture、recognition、writer 使用有界队列；
8. 最后再考虑 OpenCV/CNN。

---

## 16. 测试与评测设计

## 16.1 为什么不能只看“这个问题帧修好了”

相邻视频帧高度相似。如果从同一牌局随机抽帧做训练和验证，会发生数据泄漏：

- 同样的牌；
- 同样的位置；
- 同样的动画；
- 几乎同样的像素。

正确做法是按完整牌局、皮肤版本和分辨率划分 train/dev/test。

## 16.2 标注层级

### 帧级

- 主牌 rank；
- 每张牌 bbox；
- rank；
- seat；
- wildcard；
- 是否处于按钮/炸弹/遮挡状态。

### 事件级

- `init_hand` 内容和首次可发帧；
- `play` 座位、牌组、发生帧范围；
- `clear`；
- 是否允许一定延迟；
- 是否为重复事件。

## 16.3 指标

### 视觉指标

- rank precision/recall/F1；
- bbox IoU/中心误差；
- seat confusion matrix；
- wildcard precision/recall；
- 主牌准确率；
- 按座位、动画、分辨率分桶指标。

### 事件指标

- `init_hand` 27 张完整率；
- play 漏报率；
- play 误报率；
- 重复事件率；
- clear 误报率；
- 事件延迟毫秒/帧；
- 同一牌局端到端计牌差异。

### 系统指标

- 实际 FPS；
- P50/P95/P99 每帧耗时；
- 队列深度和丢帧数；
- SSE seq gap；
- 磁盘增长；
- 内存增长；
- 重启恢复成功率。

## 16.4 最小测试矩阵

| 测试 | 内容 |
|---|---|
| `test_masks.py` | 黑/红/白/黄色阈值和形态学 |
| `test_templates.py` | 模板 manifest、类别完整性、K/A 主牌检查 |
| `test_classifier.py` | 正例、负例、3/8、JOKER |
| `test_hand_detector.py` | edge/top/同列平滑 |
| `test_table_detector.py` | 按钮、炸弹、wide/tall/JOKER 分支 |
| `test_seats.py` | 四座位和边界 singleton |
| `test_rules.py` | Python 牌型和 wildcard |
| `test_latch.py` | play/clear/init 时序 |
| `test_replay_golden.py` | 整段事件流 golden |
| JS rules tests | parseCards、牌型、reducer、区间 |
| Bridge tests | SSE 竞态、seq gap、queue failure、重连 |
| Shared vectors | Python/JS 对同一牌型 JSON 用例结果一致 |

比较事件时应忽略处理墙钟 `ts`，重点比较 schema、frame、player、cards、signature 和相对顺序。

---

## 17. 建议重构架构

## 17.1 Python 模块

```text
card_detect/
  __init__.py
  models.py
  config.py
  profiles.py
  templates.py
  features.py
  hand_detector.py
  table_detector.py
  trump_detector.py
  wildcard.py
  seats.py
  rules.py
  event_fsm.py
  capture.py
  event_store.py
  cli_recognize.py
  cli_realtime.py
```

关键原则：

- `DetectorProfile` 管理阈值和 ROI；
- 模板加载只读，模板生成单独 CLI；
- 检测函数不写文件；
- debug sink 作为可选依赖注入；
- 规则是纯函数；
- 事件 FSM 不依赖图像库；
- 协议模型有 schema version。

## 17.2 前端模块

```text
card_plugin/
  domain/cards.js
  domain/rules.js
  domain/reducer.js
  domain/constraints.js
  persistence/storage.js
  bridge/client.js
  ui/controllers.js
  ui/render-board.js
  ui/render-timeline.js
  app.js
```

领域模块应能在 Node 中直接测试，不依赖 DOM。

## 17.3 推荐事件协议

```json
{
  "schema_version": 1,
  "session_id": "game-uuid",
  "event_id": 42,
  "frame_id": 135,
  "frame_event_idx": 1,
  "capture_ts": 1777354604.12,
  "processed_ts": 1777354604.44,
  "type": "play",
  "player": "left",
  "cards": [{"rank": "6", "wildcard": false}],
  "signature": "6",
  "score": {
    "mean_iou": 0.8783,
    "min_iou": 0.8421,
    "stable_ms": 710
  },
  "detector": {
    "version": "1.0.0",
    "profile": "tencent-1125x699-v3",
    "templates": "sha256:..."
  }
}
```

---

## 18. 可执行演进路线

## 18.1 阶段 0：止血，1~2 天

1. 修 Bridge 客户端队列丢失；
2. 修 SSE backlog/register 竞态；
3. 明确顺子规则并统一 Python/JS；
4. raw/debug 默认改为关闭；
5. 补主牌 K/A 模板或启动硬告警；
6. 增加请求体大小上限；
7. 非回环监听要求显式授权；
8. 更新旧文档默认值。

## 18.2 阶段 1：回归基线，1~2 周

1. 提交一小套脱敏 replay fixture；
2. 建立 manifest 和 golden event；
3. 每个历史 issue 至少一条正例和一条防误检负例；
4. 增加 Python/JS/Bridge 测试；
5. 增加 CI；
6. 增加性能埋点；
7. 增加 `pyproject.toml`。

## 18.3 阶段 2：模块化，2~4 周

1. 拆 `detect_table_ranks()`；
2. 配置迁移到 profile；
3. 拆事件 FSM；
4. 拆前端纯领域模块；
5. 事件加入 schema/session；
6. stdout/Queue 取代 JSONL 实时 IPC；
7. JSONL/SQLite 只做审计存储。

## 18.4 阶段 3：视觉升级，4~6 周

1. 固化传统方案指标；
2. 试验保比例 padding + soft matching；
3. 训练轻量 crop classifier，包含 background；
4. 按牌局独立测试；
5. 导出 ONNX CPU 模型；
6. 与当前模板方案 A/B；
7. 只有在多皮肤收益明确时才评估端到端检测器。

## 18.5 阶段 4：发布治理

- 根 README、LICENSE、隐私说明；
- release tag 和 changelog；
- 模板/模型 manifest；
- 日志轮转和数据保留策略；
- 安装包或可重复 CLI；
- 健康接口暴露实际 FPS、队列、磁盘和最近事件；
- 明确只支持的皮肤、分辨率和系统版本。

---

## 19. 本次源码验证记录

执行了以下只读或语法验证：

```text
python -m py_compile recognize_card_ranks.py realtime_card_events.py
                     card_plugin/auto_bridge.py card_plugin/ui_only_server.py
结果：通过

node --check card_plugin/app.js
node --check card_plugin/bridge_client.js
结果：通过

离线 replay 前 5 帧，关闭保存目录
结果：退出码 0，成功产生 init_hand

离线 replay 前 30 帧，关闭 raw/debug
结果：退出码 0，墙钟约 11.033 秒，产生 init_hand 和 play 输出
```

重要限制：

- 仓库没有现成自动测试；
- 没有 ground truth，所以上述运行只能证明“程序可执行”，不能证明识别准确率；
- 性能数字只对应本次机器和前 30 帧，不能外推为正式 SLA；
- 未修改用户当前已改动的 `card_plugin/README.md`。

---

## 20. 面试表达模板

## 20.1 30 秒版本

> 这是一个固定腾讯掼蛋 UI 的端到端实时识别和计牌系统。我用传统视觉而不是深度学习，是因为类别少、字体固定、早期缺少标注数据，而且需要把每次误判定位到具体 mask、连通域和阈值。系统分成单帧识别、多帧事件稳定和前端计牌三层：NumPy/SciPy/Pillow 做候选和模板 IoU，多帧 StableLatch 生成 init/play/clear，Python Bridge 用 SSE 推到原生 JS 页面。项目亮点是对按钮遮挡、炸弹动画、JOKER 碎片和座位边界有完整调试链路；当前主要不足是规则特判增多、缺少 golden replay 和协议可靠性，我会先建立评测，再升级为几何候选加轻量 CNN 的混合方案。

## 20.2 3 分钟版本

建议按以下顺序讲：

1. **业务目标**：不需要识别完整花色，只要点数、王、主牌和红配；
2. **约束**：固定 UI、CPU、本地、数据少、需要解释；
3. **选型**：传统视觉 + 模板，不盲目上模型；
4. **识别链路**：白牌附近文字 mask、连通域、48×64、IoU、上下文、负模板；
5. **困难点**：桌面四座位、按钮遮挡、JOKER 竖排、动画粘连；
6. **时序层**：StableLatch、牌型门禁、clear grace；
7. **端到端**：JSONL、Bridge、SSE、前端事件归约；
8. **工程反思**：没有评测就不能证明阈值演进，下一步先 golden test，再混合 CNN。

## 20.3 面试中不要过度宣称

不要说：

- “准确率很高”，除非有独立测试集数字；
- “confidence 是概率”；
- “支持任意分辨率”；
- “SSE 绝不丢事件”；
- “前端区间是精确概率”；
- “已经生产可用”；
- “深度学习一定不如模板”。

更专业的表达是：

> 当前在受控 replay 上解决了若干已知故障，但缺少独立标注集，因此我把它定义为可用原型，而不是已量化的生产模型。

---

## 21. 面试官深度问答

以下问题及答案均贴合当前项目。

### Q1：为什么不用 OCR 或 YOLO？

**答：**字体固定、类别只有 13 个点数加 JOKER，早期又没有大量标注数据。模板方案实现快、CPU 足够、每次错误可解释。很多问题来自候选和遮挡而不是分类，直接换 OCR 不能解决。不过现在特判已增多，说明项目到了应该用评测集比较轻量 CNN 的阶段。

### Q2：为什么使用二值 IoU？

**答：**归一化后字形是二值 mask，IoU 直接衡量笔画重叠，容易解释和实现。缺点是对裁剪、位移、笔画粗细和遮挡敏感，而且每类模板数量不同，最大 IoU 有类别偏置。

### Q3：`score` 为什么不能叫真正的置信概率？

**答：**它是最佳模板 IoU，不满足概率校准。0.8 不代表 80% 正确，不同 rank 和不同分支的 0.8 也不完全可比。事件层的 `mean_confidence` 还是多个 IoU 的平均，会掩盖单张极低分牌。

### Q4：为什么不对普通 rank mask 填洞？

**答：**6、8、9、Q 等内部孔洞是判别特征。填洞会把类别变得更相似，增加混淆，因此只做 opening/closing。

### Q5：看到误识别时，为什么不能直接补一张正模板？

**答：**先要确认 bbox 和 mask 是否正确。如果候选来自按钮、花色或头像，新增模板会强化伪候选。正确顺序是：候选存在吗、bbox 对吗、mask 对吗、最后才看分类模板。

### Q6：负模板适合解决什么问题？

**答：**适合“某个稳定 UI 片段长期像某张牌”的已知误检。它不适合修候选丢失、bbox 错位或座位分错。负模板还会过拟合，并可能误杀真牌，因此需要正负 margin 和独立回归。

### Q7：为什么同一 rank 要有多张模板？

**答：**手牌和桌面牌尺寸不同，边家有遮挡，动画会改变笔画，JOKER 又是竖排。多个模板覆盖场景变化。但每类数量不均，取最大值会使模板多的类有统计优势，所以需要按类校准或限制模板选择。

### Q8：手牌检测为什么不直接在整块区域做 OCR？

**答：**手牌是规则叠放结构。先找白牌左边缘，再找同列牌顶，能利用强几何先验，大幅缩小分类窗口和背景噪声。代价是对布局和等比缩放依赖强。

### Q9：同列平滑解决什么，风险是什么？

**答：**解决同点数叠牌中一张因遮挡低分误识别。风险是不同点数恰好共享 x 列时被众数错误覆盖，因此只改低分、要求明显多数，并保护 wildcard。

### Q10：为什么 wildcard 必须先标记再同列平滑？

**答：**平滑可能把列中的异常 rank 改成众数。真实红配是特殊牌，不能被普通同列规则重写，所以顺序必须是 detect、mark wildcard、smooth。

### Q11：桌面检测为什么比手牌复杂？

**答：**手牌布局稳定，桌面有四个座位、不同位置、按钮、头像、倒计时、炸弹动画、加倍按钮、部分遮挡和竖排 JOKER。候选生成和上下文判断的复杂度远高于手牌。

### Q12：`table_context_ok()` 的价值是什么？

**答：**模板只判断 crop 像不像字，UI 文本也可能高分。真实牌角旁边和下方应有白色牌面，因此白底上下文是第二道真实性门禁。按钮遮挡时 full window 失真，所以又需要 top window 和按钮 overlap 的窄 fallback。

### Q13：为什么按钮出现时不跳过整帧？

**答：**整帧跳过会丢失遮挡期间仍然可见的有效出牌。更合理的是在 text mask 阶段只 carve 确认的按钮区域，让其他座位继续识别。

### Q14：JOKER 为什么需要特殊分支？

**答：**JOKER 是高窄竖排文字，容易破碎成多连通域、只露出下半段或与动画粘成大块。普通 rank 的宽高 gate 会直接丢掉它，所以需要碎片合并、列投影切片和颜色区分大小王。

### Q15：当前分辨率适配为什么脆弱？

**答：**虽然 ROI 按 w/h 比例计算，但很多窗口高度和形态学长度只按 width 缩放。纵横比变化或非等比拉伸后，纵向尺度就错误。应先统一到参考画布，或显式使用 scale_x/scale_y。

### Q16：StableLatch 能保证正确吗？

**答：**不能。它只能过滤短暂不稳定错误。如果错误连续多帧稳定，仍会发出。它也不处理顺序抖动和相同出牌重复动作。它是时序去噪，不是正确性证明。

### Q17：为什么 clear 要比 play 更保守？

**答：**错误 clear 会把已发状态重置，随后同一桌面牌恢复时就会再次发 play，形成重复事件。当前对同点数 4+ 组合增加一次 clear grace，就是为了解决这种动画遮挡。

### Q18：为什么用帧数门限有问题？

**答：**真实时间延迟取决于实际 FPS。处理慢时 2 帧可能超过 1 秒，处理快时又很短。更稳的是使用 monotonic 时间和显式 FSM，分别配置出现与消失的毫秒门限。

### Q19：牌型修补为什么可能制造错误？

**答：**“合法”不等于“真实”。多个合法组合都可能解释低分牌，当前优先级还可能把结果拉向高优先牌型。应结合每张牌 top-k、视觉 margin、改动数量和历史轨迹评分，并保留修补前结果审计。

### Q20：`repair_low_confidence_by_pattern()` 的复杂度如何？

**答：**最多 3 个低分位置，每个约 15 个 rank，最坏 3375 个组合，再逐个匹配牌型。可用视觉 top-k 将候选降到 3³ 或 5³，并提前剪枝。

### Q21：为什么 `init_hand` 是硬门闩？

**答：**计牌必须先知道自己的 27 张牌和主牌，否则后续外面剩余不可信。缺点是等待期间的桌面动作全部丢失。更完整的设计可缓存事件，init 完成后按 capture time 回放，但要处理主牌和 wildcard 的后验更新。

### Q22：为什么 JSONL 适合作为原型 IPC？

**答：**易查看、易留档、子进程低耦合、崩溃后可人工分析。缺点是没有 ACK、事务、会话和可靠游标，需要轮询并处理截断。因此适合原型和审计，不适合作为长期核心消息总线。

### Q23：SSE 为什么比 WebSocket 更合适？

**答：**主要是服务端到浏览器的低频单向事件，SSE 原生、简单、文本可调试。当前问题是实现竞态，不是协议能力不足。只有需要双向 ack、高频控制时才值得换 WebSocket。

### Q24：SSE backlog/register 竞态如何发生？

**答：**服务端先取历史、后注册实时队列。两步之间发布的事件不会进入已取历史，也没有实时订阅者。应提供原子 `register_with_snapshot(since)`，再按 seq 去重。

### Q25：Bridge 客户端队列 bug 如何测试？

**答：**构造 `[A,B,C]`，mock A 成功、B 失败、C 本可成功。调用 `flushQueue()` 后期望队列仍是 `[B,C]`。当前实现只有 `[B]`，测试可稳定复现。

### Q26：为什么需要 `session_id`？

**答：**`event_id` 每个进程都从 1 开始。识别器重启或新一局后会重复，Bridge 的 `_seen_source_ids` 和浏览器去重可能把新事件当旧事件。`session_id + event_id` 才是稳定标识。

### Q27：为什么离线回放不能用 `time.time()` 表示事件发生时间？

**答：**它表示处理回放的当前墙钟，不是画面采集时间。协议应区分 capture_ts、processed_ts 和 frame_id；内部延迟和门限使用 monotonic 时间。

### Q28：本地 HTTP 为什么还需要安全设计？

**答：**程序允许绑定非回环地址，而且恶意网页可能探测本机服务。控制接口至少要 token/Origin 校验，非回环必须显式开启；状态接口不应暴露完整命令和原始手牌。

### Q29：为什么前端不一定要 React？

**答：**当前是本地单页工具，零构建是优势。核心问题不是缺框架，而是 2344 行单文件混合规则、存储、状态和 DOM。先拆 ES modules 和纯函数测试，收益更直接。

### Q30：Python 与 JS 两套牌型如何防漂移？

**答：**维护一份语言无关 JSON 规则向量，包含主牌、输入牌、期望合法性和牌型。Python 和 JS 在 CI 中执行同一份数据。当前顺子长度差异就会立即被发现。

### Q31：`estimateRank()` 输出是概率吗？

**答：**不是。它是按单点数计算的上下界和启发式断牌修正，没有概率分布，也没有联合所有点数满足每家总牌数。UI 应标注为“推断区间”。

### Q32：如何做全局精确区间？

**答：**把“玩家×点数”的持有数量建成整数变量，加上每个点数总量、每家总余牌、断牌和已知下界等约束。对每个变量分别求 min/max，可用 ILP、CP-SAT 或最大流的变体。

### Q33：该项目最重要的测试是什么？

**答：**按牌局独立划分的 golden replay 事件测试。因为最终用户关心的是漏报、误报、重复和延迟，不只是单张 rank 准确率。每个 issue 还要有负例，防止只修目标帧。

### Q34：如何避免视觉数据泄漏？

**答：**不能把同一牌局相邻帧随机分到训练和测试。要按牌局、皮肤、分辨率划分；模板来源帧不能再出现在独立测试集中。

### Q35：如果只能改一件事，先做什么？

**答：**建立可执行、可量化的 replay 回归和指标，而不是先重构或换模型。没有基线就无法判断任何修改是优化还是回归。

### Q36：如果只能做一个性能优化，先做什么？

**答：**默认关闭 raw/debug PNG，并测量各阶段耗时。它同时减少 CPU、磁盘和隐私风险，改动小且收益确定。

### Q37：如果要引入轻量 CNN，数据怎么构造？

**答：**从候选 crop 中按牌局采样，标签包括 14 个 rank 和 `background`，覆盖座位、遮挡、按钮、动画、缩放。训练集可增强亮度、色偏、模糊、压缩、轻微平移和遮挡；测试必须保留独立牌局。输出需要温度校准或阈值验证。

### Q38：为什么不直接端到端检测？

**答：**牌角是小目标，需要高分辨率和大量跨皮肤标注；当前候选几何已经有可用积累。先替换最脆弱的 crop 分类器，能以较小代价验证模型收益。如果候选召回仍是主要瓶颈，再升级端到端检测。

### Q39：该项目体现了什么工程能力？

**答：**体现了问题分层、传统视觉调试、真实样本复盘、时序稳定、领域规则建模和端到端集成能力。需要补强的是评测、测试、协议可靠性、模块化和发布治理。

### Q40：你会如何定义项目当前成熟度？

**答：**高质量个人原型或受控本地 Beta。功能链完整、问题定位深入，但缺少独立准确率、自动回归、可靠会话和长期运行治理，不能直接定义为生产级。

---

## 22. 最终结论

### 22.1 当前实现是不是合理

**对当前约束合理：**

- 固定 UI；
- 本地单用户；
- 少量类别；
- 数据不足；
- 强可解释性；
- 快速验证。

### 22.2 当前实现是不是“最合理的最终方案”

**不是。**

当目标升级到跨皮肤、跨分辨率、长期运行或稳定发布时，继续增加阈值和救援分支的边际收益会下降，回归成本会快速上升。

### 22.3 最合理的演进顺序

```text
先建立评测和 golden replay
-> 修 Bridge 和规则一致性
-> 关闭默认无限落盘
-> 模块化和 profile 化
-> 事件加入 session/schema
-> 用轻量 CNN 替换部分模板分类
-> 用时间 FSM/track 替换纯帧数 latch
-> 只有数据证明必要时才上端到端检测
```

这个顺序的核心不是追求“技术更先进”，而是让每一步都能用指标证明收益、控制回归并保留回滚能力。
