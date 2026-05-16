# card_detect 项目实现导览

这份文档面向“会 Python，但不熟图像处理、计算机视觉、游戏画面识别”的工程师。目标不是让你背下每个阈值，而是建立一张足够完整的地图：你能知道每一步在解决什么问题，为什么会这样写，出错时应该从哪里下手，最后能自信地改任意函数。

当前项目做的事可以压缩成一句话：

> 从腾讯掼蛋截图中识别手牌、桌面出牌、主牌等级和红配牌，然后输出稳定的事件流。

项目没有使用深度学习模型。它主要依赖传统图像处理：

- 固定坐标和相对坐标
- 颜色阈值分割
- 连通域分析
- 二值模板匹配
- 帧间稳定去抖
- 少量牌型规则修补

这也是项目“可解释、可手工调”的核心原因。每一次误判基本都能追到某个裁剪框、某个 mask、某个连通域、某个阈值。

## 1. 仓库地图

核心文件只有两个：

| 文件 | 作用 |
|---|---|
| `recognize_card_ranks.py` | 单帧识别。输入一张截图，输出手牌和桌面牌面的 `DetectResult` 列表。 |
| `realtime_card_events.py` | 多帧事件流。调用单帧识别，按玩家分区、稳定去抖、输出 `init_hand`、`play`、`clear` 事件。 |

重要目录：

| 目录 | 作用 |
|---|---|
| `templates/` | 普通牌面点数模板，比如 `3_1.png`、`Q_5.png`、`JOKER_11.png`。 |
| `trump_rank_templates/` | 左上角主牌等级模板，比如 `6_1.png`、`Q_1.png`。 |
| `replay/raw/` | 离线复盘帧。非常重要，调试时用它重跑问题帧。 |
| `replay/debug/` | 调试输出图和详细日志。 |
| `detect_log.txt`、`events.jsonl`、`tmp_*.jsonl` | 历史事件日志。用于对比行为变化。 |

## 2. 运行方式

单张截图识别：

```powershell
python recognize_card_ranks.py --image replay/raw/frame_000033.png --debug-out replay/debug/debug_one.png
```

离线 replay 输出事件：

```powershell
python realtime_card_events.py --frame-dir replay/raw --jsonl - --detail-log - --max-frames 80
```

实时截屏输出事件：

```powershell
python realtime_card_events.py --jsonl events.jsonl
```

常用参数：

| 参数 | 文件 | 说明 |
|---|---|---|
| `--frame-dir` | `realtime_card_events.py` | 离线读取帧目录。调试首选。 |
| `--save-frame-dir` | `realtime_card_events.py` | 保存实时截屏原图。 |
| `--save-debug-dir` | `realtime_card_events.py` | 保存带检测框的调试图。 |
| `--trump-rank` | 两个入口都有 | 手动指定主牌等级，绕过自动主牌识别。 |
| `--trump-min-score` | 两个入口都有 | 自动主牌识别最低置信度。 |
| `--stable-frames` | `realtime_card_events.py` | 同一出牌签名连续出现几帧才发事件。 |

## 3. 依赖库

项目依赖的库很少：

| 库 | 用法 |
|---|---|
| `PIL.Image` / `PIL.ImageDraw` | 读写图片、截图、画调试框。 |
| `PIL.ImageGrab` | 实时截屏。 |
| `numpy` | 像素数组计算，颜色阈值，mask 处理。 |
| `scipy.ndimage` | 连通域标记、形态学开闭运算、孔洞填充。 |
| `argparse` | 命令行参数。 |
| `json` | 输出事件日志。 |
| `dataclasses` | `DetectResult`、`CardItem`、`Event`。 |

这个项目没有 OpenCV。所有图像处理都用 `numpy + scipy.ndimage + PIL` 完成。

## 4. 核心数据结构

### DetectResult

定义在 `recognize_card_ranks.py`：

```python
@dataclass
class DetectResult:
    rank: str
    score: float
    bbox: Tuple[int, int, int, int]
    is_wildcard: bool = False
```

含义：

| 字段 | 说明 |
|---|---|
| `rank` | 识别出的牌面点数，比如 `"Q"`、`"10"`、`"BLACK_JOKER"`。 |
| `score` | 模板匹配分数，基本可理解为“像不像”。 |
| `bbox` | 检测框，格式 `(x0, y0, x1, y1)`。 |
| `is_wildcard` | 是否红配。只有主牌等级对应的红桃牌会标记为 `True`。 |

### CardItem

定义在 `realtime_card_events.py`：

```python
@dataclass
class CardItem:
    rank: str
    wildcard: bool
```

它是事件输出层的简化牌对象。`DetectResult` 还带 bbox 和 score，`CardItem` 只保留输出需要的信息。

### Event

定义在 `realtime_card_events.py`：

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

事件类型：

| 类型 | 说明 |
|---|---|
| `init_hand` | 初始手牌，一局通常只发一次。 |
| `play` | 某个玩家出牌。 |
| `clear` | 某个玩家桌面牌消失。 |

## 5. 总体架构

```mermaid
flowchart TD
    A[截图或 replay 帧] --> B[recognize_card_ranks.py 单帧识别]
    B --> C1[detect_hand_ranks 手牌识别]
    B --> C2[detect_table_ranks 出牌区识别]
    B --> C3[detect_trump_rank 主牌识别]
    C1 --> D1[mark_wildcards 标红配]
    C2 --> D2[mark_wildcards 标红配]
    D1 --> E[realtime_card_events.py]
    D2 --> E
    C3 --> E
    E --> F[split_table_by_seat 按玩家分组]
    F --> G[规则修补和稳定去抖]
    G --> H[JSONL 事件输出]
```

拆成两层理解：

1. `recognize_card_ranks.py` 回答：“这一帧里有哪些牌？”
2. `realtime_card_events.py` 回答：“这些牌连续几帧稳定了吗？应该发什么事件？”

## 6. 图像坐标系统

所有 bbox 都使用屏幕像素坐标：

```text
(x0, y0, x1, y1)
```

坐标原点在左上角：

```text
x 向右增大
y 向下增大
```

示意：

```text
(0,0) --------------------> x
  |
  |
  |
  v
  y
```

很多坐标不是写死像素，而是按画面宽高比例计算。这样窗口缩放后仍然能工作。

例如当前出牌候选范围：

```python
x_min = int(w * 0.08)
x_max = int(w * 0.92)
y_min = int(h * 0.22)
y_max = int(h * 0.46)
```

如果画面是 `1119x696`，则是：

```text
x = 89 ~ 1029
y = 153 ~ 320
```

真实图例：

![出牌候选区与玩家归属区](assets/table_candidate_and_seat_zones_ymin022.png)

红框是全局出牌候选范围。彩色区域是后续按 bbox 中心点归属玩家的分区。

## 7. 模板匹配的基本思想

项目里最重要的识别方法是模板匹配。

步骤如下：

```mermaid
flowchart LR
    A[彩色裁剪图] --> B[提取前景 mask]
    B --> C[裁掉空白边缘]
    C --> D[缩放到 48x64]
    D --> E[和每个模板算 IoU]
    E --> F[取最高分对应 rank]
```

模板本质上是黑白小图：

- 白色像素表示牌面文字前景。
- 黑色像素表示背景。

识别时也把输入 crop 转成同样大小的黑白 mask，然后和模板比相似度。

### IoU 分数

函数：`iou_score(a, b)`

IoU 是：

```text
交集像素数 / 并集像素数
```

直观理解：

```text
两个形状越重合，分数越高。
完全一样时分数为 1.0。
完全不重合时分数为 0.0。
```

为什么不用 OCR？

因为牌面字体固定、位置固定、类别少。传统模板匹配足够快、足够可解释，调试也很直接。

## 8. 普通牌面模板

目录：`templates/`

文件名格式：

```text
rank_index.png
```

例子：

```text
Q_1.png
Q_2.png
JOKER_11.png
10_2.png
```

加载函数：

```python
load_templates(template_dir)
```

模板生成函数：

```python
ensure_templates(template_dir, bootstrap_ref)
append_templates_from_image(...)
```

项目一开始会用一些 seed 坐标从参考截图里裁模板。如果模板目录已经有对应文件，就不会重复生成。

### 为什么同一个 rank 有很多模板

同一张牌在不同位置会有差异：

- 手牌和出牌区大小略不同。
- 左右玩家的牌可能受头像、按钮、边框遮挡。
- JOKER 是竖排文字，容易只露出一部分。
- 红桃、黑桃、梅花、方块会影响旁边像素。

所以 `Q_1.png`、`Q_2.png`、`Q_3.png` 不是重复，它们是不同场景下的样本。

## 9. 主牌等级模板

目录：`trump_rank_templates/`

这个目录专门识别左上角“我方/对方”等级数字或字母，不用于识别牌面。

当前关键坐标：

```python
TRUMP_BOX_LEFT = (73, 97, 104, 134)
TRUMP_BOX_RIGHT = (130, 97, 161, 134)
```

这是参考分辨率 `1125x699` 下的坐标。实际画面会通过 `crop_ref_bbox()` 按比例缩放。

主牌识别流程：

```mermaid
flowchart TD
    A[整张截图] --> B[裁我方等级框]
    A --> C[裁对方等级框]
    B --> D[classify_trump_digit]
    C --> E[classify_trump_digit]
    D --> F{左右识别一致?}
    E --> F
    F -->|否| G[返回 None]
    F -->|是| H{平均分 >= min_score?}
    H -->|否| G
    H -->|是| I[返回 trump_rank]
```

函数：

```python
detect_trump_rank(img, trump_templates, min_score=0.75)
```

单框分类细节（`classify_trump_digit`）：

1. `crop_ref_bbox()` 从整图裁出 `TRUMP_BOX_LEFT/RIGHT`；
2. `extract_trump_digit_mask()` 在小框里提取数字前景（dark/red/blue）；
3. 保留最大连通域，裁紧，再 `normalize_mask(48x64)`；
4. 与 `trump_rank_templates/` 全模板做 IoU，取最高分 rank。

重要规则：

- 左右两个主牌框必须识别成同一个 rank。
- 平均置信度必须超过 `trump_min_score`。
- 缺模板时会识别失败，比如之前缺 `Q`，这局就一直 `trump_rank=""`。

实时事件层还有两道稳态门控（`realtime_card_events.py`）：

- `--trump-detect-delay-sec`：开局延迟若干帧后再读主牌；
- `--trump-stable-frames`：同一主牌连续命中 N 帧才真正接受。

默认值要和 `--fps` 一起理解。主牌最早稳定帧大致是：

```text
trump_delay_frames = round(trump_detect_delay_sec * fps)
earliest_trump_stable_frame = trump_delay_frames + trump_stable_frames - 1
```

例如当前默认 `--fps=3.0`、`--trump-detect-delay-sec=2.3`、`--trump-stable-frames=2`：

```text
round(2.3 * 3.0) = 7
7 + 2 - 1 = 8
```

所以主牌在第 7 帧开始读，第 8 帧连续命中 2 次后才接受。之前默认 `--trump-detect-delay-sec=6.0` 时，最早稳定帧会变成第 19 帧，这会把 `init_hand` 拖慢，即使手牌本身早就稳定了。

### 新增主牌模板的做法（标准流程）

以 `4` 为例（本次问题）：

1. 找一帧左上角主牌清楚的图，比如 `replay/raw/frame_000022.png`。
2. 用 `TRUMP_BOX_LEFT`、`TRUMP_BOX_RIGHT` 裁左右主牌框。
3. 调用 `extract_trump_digit_mask()` 提取 mask。
4. 保存为 `trump_rank_templates/4_1.png`、`4_2.png`（可再补 2~4 张变体）。
5. 复测 `detect_trump_rank()`。

这次新增（2026-05-09）：

```text
trump_rank_templates/4_1.png
trump_rank_templates/4_2.png
trump_rank_templates/4_3.png
trump_rank_templates/4_4.png
```

调试建议：

- 若一直识别成同一个错误 rank（例如总是 `8`），先检查是否缺少目标 rank 模板；
- 用左右框的 top-k IoU 分数对比，确认是“模板缺失”还是“掩码提取失败”；
- 若左右 rank 不一致，优先看单边小框是否被动画遮挡或颜色漂移。

## 10. 前景 mask 是什么

图像处理里经常把彩色图变成二值图：

```text
1 表示我们关心的像素
0 表示背景
```

项目里通常把黑色或红色文字当成前景。

函数：`extract_foreground_mask(crop_rgb)`

核心逻辑：

```python
black = (mx < 170) & ((mx - mn) < 65)
red = (r > 85) & ((r - g) > 8) & ((r - b) > 8)
fg = black | red
```

含义：

| 条件 | 作用 |
|---|---|
| `black` | 找黑色文字，例如黑桃、梅花、黑色点数。 |
| `red` | 找红色文字，例如红桃、方块、红色点数。 |
| `fg` | 牌面文字前景。 |

然后做形态学处理：

```python
fg = ndi.binary_opening(fg, structure=np.ones((2, 2)))
fg = ndi.binary_closing(fg, structure=np.ones((2, 2)))
```

直觉：

- opening 可以去掉很小的噪点。
- closing 可以连接轻微断裂。

项目刻意没有对普通牌面 `fill_holes`，因为填洞会让 `6/8/9/Q` 这类字形更容易互相混淆。

## 11. 连通域分析

连通域就是“一坨连在一起的前景像素”。

函数常见写法：

```python
labels, n = ndi.label(mask)
objects = ndi.find_objects(labels)
```

可以理解成：

- `labels` 给每一坨前景编号。
- `n` 是总共有多少坨。
- `objects` 能拿到每一坨的 bbox。

出牌区识别严重依赖连通域。每个点数字母通常是一坨，比如一个 `Q`，一个 `7`。但问题也经常出在这里：

- `Q` 和下面红桃花色粘在一起，bbox 变得过高。
- `JOKER` 竖排字被拆成多坨。
- 玩家头像区域也可能产生类似文字的连通域。
- 按钮或边框可能和牌面字粘住。

所以 `detect_table_ranks()` 里有很多“特殊救援逻辑”。

## 12. 手牌识别

入口：

```python
detect_hand_ranks(img, templates, min_score=0.42)
```

整体流程：

```mermaid
flowchart TD
    A[整张截图] --> B[find_hand_card_edges]
    B --> C[找到每列牌的左边缘]
    C --> D[detect_card_tops_for_edge]
    D --> E[找到每张叠牌的顶部]
    E --> F[裁固定 rank 窗口]
    F --> G[classify_rank]
    G --> H[smooth_column_predictions]
    H --> I[手牌 DetectResult]
```

### find_hand_card_edges

函数：

```python
find_hand_card_edges(img)
```

它在手牌区域找白色牌面的左边缘。

核心想法：

```text
如果某一列从非白色突然变成白色，很可能是牌左边缘。
```

代码里：

```python
white = (roi[:, :, 0] > 210) & ...
left[:, 1:] = white[:, 1:] & (~white[:, :-1])
score = left.sum(axis=0)
```

`score[x]` 表示第 `x` 列有多少个像素像“白牌左边缘”。

### detect_card_tops_for_edge

函数：

```python
detect_card_tops_for_edge(white_mask, edge_x, y_offset, img_h, img_w)
```

找到某一列叠起来的多张牌：

```text
同一列里，从上到下会出现多个白色牌面起点。
```

它沿着某个 `edge_x + offset` 的竖条扫描，找白色比例突然升高的位置。

### `detect_card_tops_for_edge()` 详细机制（含实图）

这一段是手牌列顶点检测里最容易误解的部分。下面用 `frame_000001`、`edge_x=806` 做完整说明。

#### 1) 先明确坐标系：`local_y` 和 `abs_y`

- `local_y`：手牌 ROI 内的行号。
- `abs_y`：整张图里的绝对行号。
- 转换公式：

```text
abs_y = local_y + y_offset
```

本例 `h=696`，所以 `y_offset=int(0.45*h)=313`。  
因此：

```text
473 = 160 + 313
507 = 194 + 313
549 = 236 + 313
```

图示：  
![坐标还原与三处触发点](assets/detect_tops_frame000001_math.png)

#### 2) 每个 offset 都会独立产生一组 `raw_starts`

代码会尝试多个 `off`，在 `edge_x + off` 的窄竖条上计算 `row_score`（该行白色比例）。  
当以下条件同时满足时记为“起点”：

```text
row_score[y-1] < 0.35
row_score[y]   >= 0.75
mean(row_score[y:y+lookahead]) > 0.55
```

本例 `off=8` 的 raw 示意（能看到 473/507/516/549）：  
![off=8 raw starts](assets/detect_tops_edge806_off08.png)

本例 `off=12` 的 raw 示意（主候选是 507/549）：  
![off=12 raw starts](assets/detect_tops_edge806_off12.png)

#### 3) `raw_starts` 不是最终结果：还要过两道过滤

1. **去重过滤（dedupe）**  
   相邻候选若间距 `< dedupe_gap`（当前约 30 像素），后者会被合并掉。  
   典型例子：`507` 和 `516` 只差 9，会只保留一个。

2. **高度范围过滤（range）**  
   只保留 `y_low <= y <= y_high`，默认：

```text
y_low  = 0.44h
y_high = 0.82h
```

#### 4) 为什么可能选中 `off=12` 而不是 `off=8`

每个 `off` 过滤后得到 `deduped`，再计算评分：

```python
regularity = -mean(abs(diff(deduped) - expected_step))  # 越接近期望间隔越好
stability_score = regularity + 3.0 * len(deduped) + off_bias
key = (multi_flag, stability_score, regularity, -off_distance, -first_y)
```

- `multi_flag`：是否至少 2 个点（优先保证“成列”）。
- `regularity`：台阶间距越规整越高。
- `off_bias`：偏好更靠近 `off=32` 的采样列（通常更靠近 rank/suit 间隙，噪声更低）。
- `off_distance`：同分时优先更接近 32 的 `off`。

本例里，`off=8` 虽然点更多，但间距更不规整；`off=12` 间距更规整，早期策略常会把它排在前面。  
引入 `off=32` 偏好后，候选稳定性更接近“rank/suit 间隙采样”。

`off=32` 示意：  
![off=32 raw starts](assets/detect_tops_edge806_off32.png)

对比更右侧采样（用于观察“还可否继续右移”）：  
![off=60 raw starts](assets/detect_tops_edge806_off60.png)  
![off=64 raw starts](assets/detect_tops_edge806_off64.png)

#### 5) 调参建议（手牌顶点问题优先看这里）

遇到“上层起点丢失 / 噪点抢分”时，建议按顺序排查：

1. 先看各 `off` 的 raw 图，确认问题发生在“候选生成”还是“后续分类”。
2. 检查 `dedupe_gap` 是否把真实点合并掉。
3. 检查 `lookahead` 阈值是否过严。
4. 评估 `off` 采样集合是否需要右移或扩展。
5. 最后再调评分权重（`regularity`、`len`、`off_bias`）。

### hand rank window

每张手牌的点数窗口固定在牌左上角附近：

```python
x0 = edge_x + scaled(2, w)
y0_abs = top_y + scaled(2, w)
x1 = x0 + scaled(RANK_WIN_W, w)
y1 = y0_abs + scaled(RANK_WIN_H, w)
```

参考窗口大小：

```python
RANK_WIN_W = 34
RANK_WIN_H = 46
```

### smooth_column_predictions

函数：

```python
smooth_column_predictions(results)
```

它处理“同一列叠牌应该点数一致”的情况。

例子：

```text
一列 4 张 K，其中一张因为遮挡被识别成 8。
如果其它 3 张都很稳定是 K，就把那个低置信度 8 修成 K。
```

这是经验规则，不是通用 OCR。它利用了掼蛋手牌按点数堆叠的视觉布局。

## 13. 出牌区识别

入口：

```python
detect_table_ranks(img, templates, min_score=0.40)
```

出牌区比手牌难很多，因为：

- 四个玩家位置不同。
- 桌面有头像、倒计时、按钮、文字。
- 牌可能只显示点数和花色的一部分。
- JOKER 是竖排字，容易拆碎。
- 多张牌横向贴近，连通域可能粘住。

流程：

```mermaid
flowchart TD
    A[整张截图] --> B[build_text_mask_near_cards]
    B --> C[suppress_action_prompt_buttons]
    C --> D[suppress_right_jiabei_button]
    D --> E[suppress_thin_horizontal_bridges]
    E --> F[ndi.label 连通域]
    F --> G[按全局候选范围过滤]
    G --> H[特殊 JOKER 恢复]
    G --> I[宽块拆分]
    G --> J[高但不宽的 rank+花色处理]
    H --> K[普通 classify_rank]
    I --> K
    J --> K
    K --> L[table_context_ok 白牌上下文检查]
    L --> M[去重]
    M --> N[桌面 DetectResult]
```

### 全局候选范围

当前代码：

```python
y_min = int(h * 0.22)
y_max = int(h * 0.46)
x_min = int(w * 0.08)
x_max = int(w * 0.92)
```

这个范围只决定“哪些连通域有资格进入桌面牌面检测”。它不是玩家分区。

真实图：

![当前出牌候选范围](assets/table_candidate_and_seat_zones_ymin022.png)

### build_text_mask_near_cards

函数：

```python
build_text_mask_near_cards(img)
```

它先找白色牌面区域，再只保留白色牌附近的黑色/红色文字：

```python
white = (r > 205) & (g > 205) & (b > 205)
card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9)))
text = (black | red) & card_zone
```

直觉：

```text
只相信“靠近白色牌面”的文字，减少桌面 UI 噪声。
```

### suppress_thin_horizontal_bridges

函数：

```python
suppress_thin_horizontal_bridges(mask)
```

有些 UI 横线或牌边会把多个字粘成一个超宽块。这个函数会找很薄的水平桥，然后把它切断。

### table_context_ok：白牌上下文检查

`classify_rank()` 只回答“这个 crop 像不像某个点数”，但还不能证明它真的是一张牌。桌面上有按钮文字、头像文字、倒计时、昵称等 UI 噪声，也可能被模板误打到高分。

所以桌面候选在分类之后，还要经过 `table_context_ok()`：

```python
ctx_x1 = min(w, x1 + scaled(28, w))
ctx_y1 = min(h, y1 + scaled(40, w))
ctx_white_full = white_card_fraction(img[y0:ctx_y1, x0:ctx_x1])
```

直觉：

```text
真实牌面点数旁边和下方，应该能看到足够多白色牌面背景。
如果周围不是白色，很可能是 UI 文字或按钮噪声。
```

这里有两个白底比例：

| 名称 | 窗口 | 用途 |
|---|---|---|
| `ctx_white_full` | rank 框 + 右侧背景 + 向下延伸一段 | 默认强检查，确认候选周围像真实牌面。 |
| `ctx_white_top` | rank 框 + 右侧背景，高度只到 rank 底部 | 侧边玩家被按钮遮挡时的兜底检查。 |

`ctx_white_full` 更严格，但容易被 `不出 / 提示 / 出牌` 按钮污染。按钮压在牌的下半部分时，rank 本体还在、分类分数也对，但 full window 往下延伸后会吃进按钮颜色，白底比例就会下降。

`ctx_white_top` 只看 rank 同高度附近，避开按钮主体。如果候选在 left/right 低排、分类分数够高，且上半区白底仍然健康，就可以作为按钮遮挡帧的补救。

### 按钮挖除和 ctx_white 的关系

`suppress_action_prompt_buttons()` 会从 text mask 里挖掉中央按钮区域，防止按钮文字和牌面文字粘成大连通块。现在它还可以返回 `prompt_removed_mask`，表示“本帧哪些前景像素是按钮挖掉的”。

注意：按钮挖除影响的是 **候选前景 mask**，而 `ctx_white_full/top` 是在 **原始 RGB 图** 上计算白牌比例。也就是说：

```text
按钮已经从 mask 里挖掉了，
但按钮在原图里仍然会遮住白色牌面背景，
所以 ctx_white_full 仍可能变低。
```

因此 `table_context_ok()` 有一个很窄的按钮遮挡特例：

```python
if prompt_removed_mask is not None and score >= 0.74 and ctx_white_top >= 0.50:
    prompt_overlap = int(prompt_removed_mask[y0:ctx_y1, x0:ctx_x1].sum())
    if prompt_overlap >= max(24, scaled(24, w)):
        return True
```

这表示：只有当候选上下文窗口确实和按钮挖除区域明显重叠，且候选本身分数够高、上半区白底还过得去，才放松 `ctx_white_full`。没有按钮 overlap 的低白底候选不会因此放行。

### 高但不宽的普通牌面候选

近期加的逻辑：

```python
is_tall_rank_with_suit = (
    min_bw <= bw <= max_bw
    and max_bh < bh < joker_tall_min_bh
    and area >= min_area
)
```

用途：

```text
Q 和下面红桃/黑桃花色粘住后，高度超出普通 rank 上限。
但宽度仍然像一个普通点数。
这时只裁上半段 rank 区域去分类。
```

典型问题：

```text
Q + 红桃被当成一个高连通域，导致原本 Q 被过滤。
```

修法：

```text
识别出“高但不宽”的连通域，只取顶部 rank 部分。
```

### JOKER 特殊处理

JOKER 麻烦在两个点：

1. 竖排文字 `J O K E R` 很高很窄。
2. 它经常被拆成多个碎片，或者只露出 `ER`。

相关逻辑包括：

- 合并边家竖向碎片。
- 拆分 oversized side/top blob。
- 对低分、瘦高、JOKER 分接近的候选做偏向。
- 用 `refine_joker_rank()` 按红色像素比例区分大小王。

`refine_joker_rank()` 的核心：

```python
red_ratio = red_ink.sum() / nonwhite.sum()
return "RED_JOKER" if red_ratio >= 0.30 else "BLACK_JOKER"
```

## 14. rank 分类

入口：

```python
classify_rank(crop_rgb, templates)
```

流程：

```mermaid
flowchart TD
    A[crop_rgb] --> B[extract_foreground_mask]
    B --> C[normalize_mask 48x64]
    C --> D[对每个 rank 模板计算 IoU]
    D --> E[选最高分]
    E --> F[JOKER 偏向规则]
    F --> G[3 vs 8 粘连救援]
    G --> H[返回 rank, score]
```

重点规则：

| 规则 | 用途 |
|---|---|
| JOKER close score prefer | 瘦高字形且 JOKER 分数接近时，优先 JOKER。 |
| partial small joker fallback | 小王下半段可能像 `K/8/2`，在弱分场景救回 JOKER。 |
| 3 vs 8 sticky bridge | `3` 因粘连看起来像 `8` 时，尝试轻微开运算后重打分。 |

如果你看到某个牌面“明明 crop 正确但 rank 错”，优先看这个函数。

## 15. 红配识别

入口：

```python
mark_wildcards(img, results, mode, trump_rank)
```

红配判断条件：

1. 已经知道 `trump_rank`。
2. 这张牌的 `rank == trump_rank`。
3. 在它旁边的 probe window 里检测到足够多黄色/橙色红桃标识。

黄色红桃检测：

```python
yellow_heart_score(crop_rgb)
```

核心条件：

```python
mask = (
    (r > 180)
    & (g > 120)
    & (b < 140)
    & ((r - g) < 120)
    & ((r - g) > -10)
)
```

手牌和桌面牌 probe window 不同：

```python
wildcard_probe_window(bbox, img_w, img_h, mode)
```

手牌模式会看 rank 右侧的黄心标记；桌面模式会看 rank 下方附近。

### 为什么 init_hand 需要刷新红配

`init_hand` 可能先稳定，但主牌等级稍后才识别出来。为了避免手牌冻结时没有红配标记，发事件前采用“两段更新”：

1. 如果当前手牌 rank 列表和冻结快照一致，直接用当前 `hand_cards` 覆盖快照（rank + wildcard 一起更新）。
2. 不管 rank 列表是否一致，只要 `trump_rank` 已就绪，都要把当前帧的红配数量回填到冻结快照里，再生成最终 signature。

```python
if cards_rank_signature(pending_init.cards) == cards_rank_signature(hand_cards):
    pending_init.cards = hand_cards
if trump_ready:
    pending_init.cards = merge_wildcard_flags_from_current(
        pending_init.cards, hand_cards, trump_rank or ""
    )
pending_init.signature = cards_signature(pending_init.cards)
```

这样即使 `pending_init` 冻结得比较早，等 `trump_rank` 准备好后，`3*`、`6*`、`Q*` 这类红配标记也一定会补进最终发出的 `init_hand` 事件。

### init_hand 慢发诊断

如果看到类似：

```json
{"frame_id": 19, "type": "init_hand", "hand_snapshot_frame_id": 3, "trump_rank": "9"}
```

这通常表示手牌识别并不慢。`hand_snapshot_frame_id=3` 说明第 3 帧手牌已经稳定，事件拖到第 19 帧多半是因为 `init_hand` 在等 `trump_rank`。

排查顺序：

1. 看 `hand_snapshot_frame_id`：如果它很早，手牌稳定不是瓶颈。
2. 看 `trump_rank` 是否为空或很晚才出现。
3. 计算 `round(trump_detect_delay_sec * fps) + trump_stable_frames - 1`，确认主牌最早稳定帧。
4. 如果牌局第 8 帧主牌已清晰，默认参数应接近 `--trump-detect-delay-sec=2.3 --fps=3.0 --trump-stable-frames=2`。

`init_hand_timeout_fallback` 不能早于主牌最早可能稳定的帧，否则会在主牌刚开始识别但还没攒够稳定帧时，提前发出 `trump_rank=""` 的 `init_hand`。

## 16. 玩家分区

桌面牌先在全局候选范围里识别，然后按 bbox 中心点分玩家。

函数：

```python
detect_seat_for_table_card(bbox, width, height)
```

当前规则：

```python
if cx < width * 0.30 and cy < height * 0.72:
    return "left"
if cx > width * 0.70 and cy < height * 0.72:
    return "right"
if cy < height * 0.34:
    return "top"
if width * 0.30 <= cx <= width * 0.70 and cy < height * 0.72:
    return "self"
```

优先级很重要：

```text
left/right 优先于 top。
```

所以左上角出牌不会被 top 抢走。

图例：

![出牌候选区与玩家归属区](assets/table_candidate_and_seat_zones_ymin022.png)

## 17. 出牌排序

手牌和出牌排序不同。

手牌：

```python
cards_from_results()
```

会按点数排序：

```text
2 3 4 5 ... A BLACK_JOKER RED_JOKER
```

出牌：

```python
cards_from_results_in_table_order()
```

保留桌面从左到右的顺序。原因是用户希望：

```text
玩家怎么摆，事件就怎么显示。
```

这依赖 `split_table_by_seat()` 最后对每个玩家列表的排序：

```python
by_seat[seat].sort(key=lambda d: (d.bbox[0], d.bbox[1]))
```

## 18. 事件流架构

`realtime_card_events.py` 的工作是把“每帧检测结果”变成“稳定事件”。

主循环：

```mermaid
flowchart TD
    A[读取帧] --> B[自动识别 trump_rank]
    B --> C[识别 hand_results]
    B --> D[识别 table_results]
    C --> E[生成 hand_sig]
    D --> F[split_table_by_seat]
    F --> G[每个 seat 修补牌型]
    G --> H[生成 seat_sig]
    H --> I[StableLatch 判断是否稳定]
    I -->|稳定且新签名| J[emit play/clear]
    E --> K[init_hand latch]
    K --> L[emit init_hand]
```

### StableLatch

类：

```python
class StableLatch:
```

它解决“某一帧误检不要立刻发事件”的问题。

逻辑：

```text
同一个 signature 连续出现 stable_frames 次
并且和上次发出的 signature 不同
才允许发事件。
```

默认：

```python
--stable-frames 3
```

所以一个出牌至少要连续 3 帧稳定识别，才会输出 `play`。

### 按钮遮挡门控（left/right）

在“出牌提示”阶段，画面中央会出现 `不出 / 提示 / 出牌` 三个按钮。  
这些按钮会遮挡 `left/right` 的出牌区域，导致同一手牌短暂变成更短 signature（例如 `10 J Q K A` 被遮挡成 `J Q K A`）。

当前事件层在每帧先做一个按钮覆盖检测（中心 ROI 的蓝色按钮 + 黄橙按钮占比）：

```python
has_overlay, blue_frac, yellow_frac = detect_action_prompt_overlay(frame)
```

当 `has_overlay=True` 时：

- 当帧跳过 `left/right` 的 `play/clear` 更新；
- `self/top` 继续正常更新；
- 详细日志会写入 `seat_overlay_skip`，包含 `blue_frac/yellow_frac`，便于复盘。

### signature

签名是事件去重的核心：

```python
cards_signature(cards)
```

例子：

```text
"3 3 3 9 9"
"6*"
"BLACK_JOKER"
```

`*` 表示红配。

## 19. 出牌规则修补

识别不是每次都完美，所以事件层有几类修补。

### repair_singleton_rank_outlier

函数：

```python
repair_singleton_rank_outlier(results)
```

场景：

```text
4 张相同牌里，有 1 张低置信度误识别。
```

例如：

```text
K K K 8
```

如果 `8` 置信度明显低，且其它 3 张 `K` 很稳定，就改成：

```text
K K K K
```

### repair_low_confidence_by_pattern

函数：

```python
repair_low_confidence_by_pattern(results)
```

它用牌型规则来修低置信度牌。

支持的目标模式来自：

```python
build_pattern_targets(card_count)
```

包括：

- 单张
- 对子
- 三张
- 三带二
- 顺子
- 三连对
- 钢板
- 炸弹
- 天王炸

它不是打牌 AI，只是用合法牌型约束纠错。

### stabilize_same_rank_count_dropout

函数：

```python
stabilize_same_rank_count_dropout(...)
```

场景：

```text
3333 因 UI 遮挡短暂识别成 333。
```

如果同一玩家当前正在出同点数组合，短一张时可以临时保留峰值数量，避免误发较小组合。

## 20. 调试一帧的推荐流程

当用户说：

```text
第 N 帧明明是 X，为什么识别成 Y？
```

建议按这个顺序查：

1. 看原图：

```powershell
# 直接打开 replay/raw/frame_000NNN.png
```

2. 打印单帧检测：

```powershell
@'
from pathlib import Path
import numpy as np
from PIL import Image
from recognize_card_ranks import load_templates, detect_table_ranks, mark_wildcards
from realtime_card_events import split_table_by_seat, cards_from_results_in_table_order, cards_signature

templates = load_templates(Path("templates"))
fid = 33
img = np.array(Image.open(Path("replay/raw") / f"frame_{fid:06d}.png").convert("RGB"))
res = mark_wildcards(img, detect_table_ranks(img, templates), mode="table", trump_rank=None)
by = split_table_by_seat(res, img.shape[1], img.shape[0])
print([(r.rank, round(r.score, 4), r.bbox) for r in res])
for seat, items in by.items():
    if items:
        print(seat, cards_signature(cards_from_results_in_table_order(items)))
'@ | python -
```

3. 如果候选没出现，查 mask 和连通域。

4. 如果候选出现但 rank 错，查 `classify_rank()` 的 top scores。

5. 如果 rank 对但事件错，查 `split_table_by_seat()`、行过滤、`StableLatch`。

## 21. 常见问题和定位点

### 牌面完全没识别出来

优先看：

- 是否在全局候选范围内。
- 连通域宽高是否被过滤。
- 是否被 `table_context_ok()` 判掉。
- 是否和花色或 UI 粘成大块。

相关函数：

- `detect_table_ranks()`
- `build_text_mask_near_cards()`
- `table_context_ok()`

### 识别成相近点数

优先看：

- `classify_rank()` top scores。
- 模板是否缺少当前姿态。
- 前景 mask 是否把洞填掉或断裂。

相关函数：

- `extract_foreground_mask()`
- `normalize_mask()`
- `iou_score()`
- `classify_rank()`

### 小王/大王识别错

优先看：

- JOKER 是完整竖排还是只有半截。
- 是否进了特殊 JOKER 恢复路径。
- `joker_template_score()` 是否偏低。
- 是否需要新增 `JOKER_*.png`。

相关函数：

- `refine_joker_rank()`
- `joker_template_score()`
- `detect_table_ranks()` 中 JOKER 相关段落

### 主牌识别为空

优先看：

- `trump_rank_templates/` 是否有该 rank 模板。
- 左右主牌框是否识别一致。
- `trump_min_score` 是否太高。

相关函数：

- `extract_trump_digit_mask()`
- `classify_trump_digit()`
- `detect_trump_rank()`

### 红配没标 `*`

优先看：

- `trump_rank` 是否已经识别出来。
- 这张牌 rank 是否等于 trump rank。
- `wildcard_probe_window()` 是否覆盖到黄心。
- `yellow_heart_score()` 的 count 和 frac 是否达标。

相关函数：

- `mark_wildcards()`
- `yellow_heart_score()`
- `wildcard_probe_window()`

### left/right 在提示按钮帧误发新事件

典型现象：

```text
前一帧 right: 10 J Q K A
后一帧变成 right: J Q K A（仅因按钮遮挡）
```

优先看：

- 误事件帧是否出现了 `不出 / 提示 / 出牌` 按钮；
- detail log 是否有 `seat_overlay_skip`（对应帧会跳过 left/right 更新）；
- 如果仍发出误事件，检查 `detect_action_prompt_overlay()` 的 ROI 和阈值。

## 22. 如何新增普通牌模板

适用场景：

```text
crop 本身就是正确的牌面，但模板分低，导致 rank 错。
```

步骤：

1. 找到问题帧。
2. 确认正确 bbox。
3. 裁 crop。
4. 调 `extract_foreground_mask()`。
5. 保存到 `templates/RANK_N.png`。
6. 复测问题帧。

注意：

```text
不要把错误裁剪保存成模板。
如果问题是 bbox 错，新增模板可能会让误检更严重。
```

典型反例：

```text
头像区域误检成 BLACK_JOKER。
这不是缺模板，而是候选范围太宽。
```

## 23. 如何新增主牌模板

适用场景：

```text
左上角主牌显示清楚，但 detect_trump_rank 返回 None。
```

步骤：

1. 找到主牌显示清楚的帧。
2. 用 `crop_ref_bbox()` 裁 `TRUMP_BOX_LEFT` 和 `TRUMP_BOX_RIGHT`。
3. 用 `extract_trump_digit_mask()` 得到 mask。
4. 保存到 `trump_rank_templates/RANK_N.png`。
5. 复测 `detect_trump_rank()`。

这次 `Q` 就是这样补的。

## 24. 如何改候选范围

出牌全局候选范围在 `detect_table_ranks()`：

```python
y_min = int(h * 0.22)
y_max = int(h * 0.46)
x_min = int(w * 0.08)
x_max = int(w * 0.92)
```

调参原则：

| 调整 | 影响 |
|---|---|
| `y_min` 变大 | 排除上方头像噪声，但可能漏 top 玩家很靠上的出牌。 |
| `y_min` 变小 | top 出牌更安全，但头像区域误检风险更高。 |
| `y_max` 变大 | 能覆盖更低的桌面牌，但更容易吃到手牌区噪声。 |
| `x_min/x_max` 放宽 | 覆盖边家更多区域，但 UI 噪声更多。 |

每次改范围后，建议画图确认。

稳定图例：

- `docs/assets/table_candidate_and_seat_zones_ymin022.png`

## 25. 如何判断该改模板还是改算法

这是维护项目最重要的直觉。

改模板的情况：

```text
检测框正确，crop 也正确，只是匹配分数低或 rank 错。
```

改算法的情况：

```text
检测框根本没出现。
检测框框到了错误区域。
候选被分错玩家。
候选被行过滤删掉。
UI 噪声进入候选。
```

经验判断：

```text
先问 bbox 对不对。
bbox 对，再谈模板。
bbox 不对，优先改检测逻辑。
```

## 26. 代码阅读路线

建议不要从文件头一路读到文件尾。更好的路线：

1. 先读 `DetectResult`、`CardItem`、`Event`，搞清数据结构。
2. 读 `main()`，理解程序怎么串起来。
3. 读 `detect_hand_ranks()`，理解手牌。
4. 读 `detect_table_ranks()`，理解出牌区。
5. 读 `classify_rank()`，理解模板匹配。
6. 读 `mark_wildcards()`，理解红配。
7. 读 `StableLatch`，理解为什么事件不是每帧都发。
8. 最后读各种 repair 函数。

## 27. 函数索引

### recognize_card_ranks.py

| 函数 | 你应该怎么理解 |
|---|---|
| `load_rgb` | 读图为 RGB numpy 数组。 |
| `extract_foreground_mask` | 从 crop 里提取牌面文字 mask。 |
| `normalize_mask` | 把 mask 缩放成统一大小。 |
| `iou_score` | 模板匹配相似度。 |
| `load_templates` | 加载普通牌模板。 |
| `extract_trump_digit_mask` | 提取左上角主牌等级 mask。 |
| `load_trump_templates` | 加载主牌模板。 |
| `classify_trump_digit` | 单个主牌框分类。 |
| `detect_trump_rank` | 左右主牌框一致才返回主牌。 |
| `find_hand_card_edges` | 找手牌每列左边缘。 |
| `detect_card_tops_for_edge` | 找同列叠牌顶部。 |
| `classify_rank` | 普通牌面 rank 分类。 |
| `joker_template_score` | 单独算 JOKER 模板分。 |
| `build_text_mask_near_cards` | 出牌区文字 mask。 |
| `yellow_heart_score` | 黄心红配标记检测。 |
| `table_context_ok` | 判断候选旁边是否像真实牌面。 |
| `wildcard_probe_window` | 计算红配检测窗口。 |
| `mark_wildcards` | 标记 `is_wildcard`。 |
| `detect_table_ranks` | 桌面出牌识别主流程。 |
| `smooth_column_predictions` | 手牌同列平滑。 |
| `detect_hand_ranks` | 手牌识别主流程。 |

### realtime_card_events.py

| 函数/类 | 你应该怎么理解 |
|---|---|
| `cards_from_results` | 手按点数排序输出。 |
| `cards_from_results_in_table_order` | 出牌按桌面顺序输出。 |
| `cards_signature` | 事件去重用字符串。 |
| `detect_seat_for_table_card` | 根据 bbox 中心点分玩家。 |
| `split_table_by_seat` | 把桌面检测结果分给 4 个玩家。 |
| `repair_singleton_rank_outlier` | 修同点数组合中的一个低分异常牌。 |
| `best_pattern_match` | 判断牌型目标。 |
| `repair_low_confidence_by_pattern` | 用牌型修低分牌。 |
| `stabilize_same_rank_count_dropout` | 防止同点数组合短暂少一张。 |
| `StableLatch` | 连续多帧稳定后才发事件。 |
| `emit_event` | 写 JSONL 和控制台输出。 |
| `main` | 实时/离线主循环。 |

## 28. 一次完整事件是怎么来的

以 `top 2 3 4 5 6` 为例：

```mermaid
sequenceDiagram
    participant Frame as frame_000033.png
    participant OCR as detect_table_ranks
    participant Seat as split_table_by_seat
    participant Latch as StableLatch
    participant Event as emit_event

    Frame->>OCR: 找出 2/3/4/5/6 的 bbox 和 rank
    OCR->>Seat: 返回 DetectResult 列表
    Seat->>Seat: 根据中心点分到 top
    Seat->>Latch: top signature = "2 3 4 5 6"
    Latch->>Latch: 连续 stable_frames 帧一致
    Latch->>Event: 允许发 play
    Event->>Event: 输出 JSONL
```

如果这一手被识别成 `BLACK_JOKER`，可能发生在任一层：

- `detect_table_ranks()` 误检了头像里的字。
- `split_table_by_seat()` 把假候选归到 top。
- 行过滤保留了更靠上的假候选，删掉真实牌。
- `StableLatch` 看到假签名连续 3 帧，发出事件。

之前的修复就是把全局候选上边界调到 `0.22h`，排除头像区域。

## 29. 维护时的安全习惯

每次改算法后至少做三件事：

1. `py_compile`

```powershell
python -m py_compile recognize_card_ranks.py realtime_card_events.py
```

2. 复测问题帧前后几帧。

```powershell
python realtime_card_events.py --frame-dir replay/raw --jsonl - --detail-log - --max-frames 80
```

3. 看有没有引入明显误检。

尤其是新增模板后，要警惕：

```text
新增模板不仅能修正确样本，也可能让错误 crop 更像某张牌。
```

## 30. 你可以怎样逐步掌控项目

推荐练习路径：

1. 找一个已经修过的问题，比如 `Q+红桃粘连`，重新打印它的连通域。
2. 手动裁一个 crop，跑 `classify_rank()`，看 top scores。
3. 修改一个阈值，比如 `y_min`，画出候选区。
4. 新增一个模板，然后复测。
5. 改 `StableLatch` 的 `stable_frames`，观察事件变快或变稳。
6. 故意删除一个主牌模板，观察 `trump_rank` 怎么失败。
7. 读 `detect_table_ranks()`，把每个特殊分支对应到一个真实案例。

当你能回答这三个问题时，就基本掌控了项目：

```text
1. 这个牌有没有进入候选？
2. 这个候选 bbox 对不对？
3. 如果 bbox 对，为什么 rank 分数输给了另一个模板？
```

这三个问题覆盖了项目 80% 以上的调试场景。

---

## Design Update (2026-05-08): Action Prompt Overlay Handling

This section supersedes older guidance that said to skip whole frames when the center action prompt is visible.

### 1) Do not skip whole frames anymore

Old behavior:
- when `detect_action_prompt_overlay(frame)` was true, event logic skipped all seats (or left/right seats in older versions).

New behavior:
- keep processing the frame normally;
- log overlay as diagnostic only (`seat_overlay_detected`, `action="mask_only"`);
- rely on mask-level suppression to remove overlay interference.

File:
- `realtime_card_events.py`

### 2) Remove button pixels at text-mask stage

In table detection, before connected-component analysis:

```python
text = build_text_mask_near_cards(img)
text = suppress_action_prompt_buttons(text, img)
text = suppress_right_jiabei_button(text, img)
text = suppress_thin_horizontal_bridges(text)
```

`suppress_action_prompt_buttons()` now uses a stricter two-stage strategy:
- stage A (preferred): fixed center slots + tighter color gates  
  - 3-button layout: `不出 / 提示 / 出牌`  
  - 2-button layout: `提示 / 出牌` (animation variant)  
  - each slot must pass minimum color fraction + geometry checks before masking;
- stage B (fallback): connected-component filtering with button-like size/area constraints.

Comment meaning:
- “Keep only button-like connected components in the center lane” means:
  only components that both (a) lie in the center action lane and (b) match button geometry are removed from the text mask; non-button regions are preserved.

File:
- `recognize_card_ranks.py`

### 3) Why this is better than frame skipping

- avoids throwing away valid plays during overlay frames;
- prevents overlay-to-card merging earlier (at mask level), instead of trying to recover later;
- fixed regression case: `frame_000209.png` where left play `10 10 10 J J J` should still be emitted even with overlay visible.

### 4) 2026-05-09 tighten update (button false positives)

Background:
- in some frames, button colors + glow + animation edges formed giant merged blobs in mask space;
- this caused occasional false plays like `self: 3` or `self: 6` from button strokes.

Fixes:
- tighten blue/yellow thresholds to reduce bridge pixels;
- prioritize slot-based masking (layout-aware), so merged giant components do not block removal;
- add explicit support for the 2-button variant (`提示 + 出牌`).

Verified regressions:
- `frame_000114`: removed false `self: 3`;
- `frame_000127`: removed false `self: 6`;
- `frame_000146` / `frame_000180`: overlay still suppressed, no new seat-side button misfires.

### 5) Hand wildcard order correction

For hand cards, wildcard marking must happen before column smoothing:

```text
detect_hand_ranks -> mark_wildcards -> smooth_column_predictions
```

And smoothing rules must not rewrite `is_wildcard=True` cards.

This prevents converting a true trump wildcard card (e.g. `8*`) into another rank by column heuristics.


# 手动debug

## 拿到手牌信息
```python
python recognize_card_ranks.py --image replay/raw/frame_000005.png
```

## 对手牌进行, crop并拿到每张牌的前景mask

- 注意下面的x0参数要通过上面的拿到手牌信息的执行结果里去查看detections

- rank_compare_with参数，可以和多个数字模板进行对比，用逗号隔开即可，如7,9。如果不加此参数，则只有自己的foreground mask信息，没有对比图o

```python
python .\wenbo_analyze_hand_column_rank_confusion.py --frame 5 --x0 787  --rank_compare_with 7,9 --out later_to_analyse/frame_000005_7v8
```

## 单帧调试包（1~10图，全流程可视化）

为了把「白牌区域 -> 文本mask -> 连通域 -> shape gate -> 最终dets」完整串起来，项目新增了脚本：

- `wenbo_generate_table_debug_pack.py`

### 一键生成

```powershell
python wenbo_generate_table_debug_pack.py --image replay/raw/frame_000043.png --out later_to_analyse/frame_000043_table_debug_pack
```

运行后会在 `--out` 目录生成 1~10 图 + CSV + README。

---

### 1~10 图说明（对应脚本输出）

1. `01_white_mask_with_table_roi.png`  
   白像素阈值图（`r/g/b > 205`），并用蓝框标出 table ROI。

2. `02_global_card_zone_dilation_union.png`  
   所有白像素经过 `9x9` 膨胀后的并集（global `card_zone`）。

3. `03_text_mask_near_cards_overlay.png`  
   `m0 = (black | red) & card_zone` 的叠加图。

4. `04_text_mask_near_cards_binary.png`  
   `m0` 二值图（`True=白, False=黑`）。

5. `05a/05b/05c/05d_*_binary.png`  
   清理链路的二值图：  
   `prompt_button_suppression -> removed_delta -> right_jiabei_suppression -> thin_bridge_suppression(m3)`。

6. `06a/06b_*`  
   `m3` 连通域可视化：彩色 label 图 + bbox/id 叠加图。

7. `07a/07b_* + 07_shape_gate_component_reasons.csv + README_about_drop.txt`  
   shape gate 原因可视化与明细：  
   `PASS + DROP` 全量图、仅 DROP 图、逐 component 的筛掉原因（CSV）。

8. `08_pos_neg_and_final_dets_overlay.png`  
   用最终 `dets` 回标 ROI 组件：`pos=绿, neg=红, det=黄+rank`。

9. `09_all_matched_components_vs_final_dets.png`  
   仅显示「匹配到 det 的组件」+ 黄框 det。  
   每个匹配组件单独颜色；组件 id 在图例里。

10. `10_shape_pass_matched_components_vs_final_dets.png`  
   仅显示「`shape_pass=True` 且匹配到 det」的严格子集 + 黄框 det。  
   组件 id 画在框右侧，det 文字使用双口径：`sp#... all#...`。

---

### 图例示例（frame_000043）

#### Shape gate 原因分色（第7步）
![shape gate reasons all](../later_to_analyse/frame_000043_table_debug_pack/07a_shape_gate_reasons_overlay_all.png)

#### POS/NEG + det 回标（第8步）
![pos neg final dets](../later_to_analyse/frame_000043_table_debug_pack/08_pos_neg_and_final_dets_overlay.png)

#### 仅匹配组件（第9步）
![all matched vs dets](../later_to_analyse/frame_000043_table_debug_pack/09_all_matched_components_vs_final_dets.png)

#### 严格 shape-pass+matched（第10步）
![shape pass matched vs dets](../later_to_analyse/frame_000043_table_debug_pack/10_shape_pass_matched_components_vs_final_dets.png)

---

### `shape_pass` 与 `pos` 为什么会不一致

这是最常见的困惑，口径如下：

- `shape_pass`（CSV里的 `shape_pass=True/False`）  
  只表示是否通过主线几何门限（`bw/bh/area`）。

- `pos`（第8/9图里的 matched）  
  表示是否与最终 det bbox 有中心落入或相交，不要求 `shape_pass=True`。

因此会出现：

- 某些 id 在 CSV 里是 `False`，但在第9图里仍是 matched；
- 这通常来自救援分支（如 oversized/near-wide 切片、joker恢复），不是矛盾。

第10图就是为了解这个歧义：

- `sp#...`：仅 shape-pass 严格匹配到该 det 的组件 id；
- `all#...`：所有匹配到该 det 的组件 id（含非 shape-pass）。

如果看到 `sp#NA all#100/105/...`，含义是：

- 这个 det 不是由 shape-pass 主线组件直接支撑；
- 但它与若干 ROI 组件在几何上匹配（中心落入或相交）。


