# card_detect 代码库分析

## 概述

本项目用于**实时识别腾讯掼蛋游戏截图中的扑克牌**，输出稳定、去重的 JSONL 事件流。

核心目标：从腾讯掼蛋截图中识别**手牌**、**桌面出牌**、**主牌（级牌）**和**逢人配（红心配）**标记。

技术特点：**不使用深度学习**，全部基于传统计算机视觉方法——固定/比例坐标、颜色阈值分割、连通分量分析、二值模板匹配（IoU）、帧间稳定性去抖、基于规则的模式修复。

---

## 项目结构

```
card_detect/
├── recognize_card_ranks.py          # 核心：单帧牌面识别引擎 (2537行)
├── realtime_card_events.py          # 核心：多帧事件流引擎 (1489行)
├── AI_prompt.md                     # 调试可视化图片生成提示
├── events.jsonl                     # 事件输出示例
├── size.png                         # 尺寸参考截图
├── templates/                       # 85个牌面模板mask PNG (如 K_1.png, JOKER_14.png)
├── trump_rank_templates/            # 27个主牌数字模板mask PNG
├── negative_templates/              # 5个负样本模板（抑制误检）
├── card_plugin/                     # Web桥牌计数UI (HTML+JS+CSS+Python桥接服务)
│   ├── auto_bridge.py               # 识别器→Web UI桥接服务 (512行)
│   ├── ui_only_server.py            # 纯手动UI服务
│   ├── index.html / app.js / style.css / bridge_client.js
│   └── 游戏规则.pdf
├── docs/
│   ├── project_guide.md             # 详细实现指南 (1763行)
│   └── issues.md                    # 13个已解决的bug记录
├── replay/                          # 离线回放帧（gitignore）
├── tmp_seq/                         # 测试中间产物
├── later_to_analyse/                # 待分析的调试包
├── mannual_code/                    # 预留手动代码目录
└── wenbo_*.py                       # 8个调试可视化工具脚本
```

---

## 技术栈

| 技术 | 用途 |
|------|------|
| Python 3 | 主要语言 |
| NumPy | 数组运算、像素操作、颜色阈值 |
| SciPy (`scipy.ndimage`) | 连通分量标注、形态学操作 |
| PIL/Pillow | 图片加载保存、屏幕截图、调试绘图 |
| argparse | CLI参数解析 |
| JSON / dataclasses | 数据序列化与结构定义 |

**注意：不使用 OpenCV**，所有图像处理基于 NumPy + SciPy + PIL。

---

## 核心模块

### 1. `recognize_card_ranks.py` — 单帧识别引擎

#### 核心数据结构
```python
@dataclass
class DetectResult:
    rank: str                              # "K", "10", "RED_JOKER" 等
    score: float                           # 模板匹配 IoU 分数
    bbox: Tuple[int, int, int, int]        # (x0, y0, x1, y1)
    is_wildcard: bool = False              # 是否为逢人配
```

#### 关键功能

**模板管理：**
- `load_templates()` — 加载/初始化牌面模板，包含从多张参考图（card1.png, c3.png, c4.png, c5.png）提取的引导种子
- `load_trump_templates()` — 加载主牌数字指示器模板
- `load_negative_templates()` — 加载负样本模板用于误检过滤

**前景遮罩提取：**
- `extract_foreground_mask()` — 从牌面裁剪区提取黑/红文字前景。黑色判定：`mx<170, mx-mn<65`；红色判定：`r>125, r-g>36, r-b>36`。使用二值开/闭运算但**故意不填充孔洞**（保留区分 6/8/9/10/Q 的字形特征）
- `prune_rank_components()` — 仅保留相关连通分量
- `normalize_mask()` — 归一化到 48×64 统一尺寸

**模板匹配（核心识别机制）：**
- `iou_score()` — 两个二值遮罩之间的 IoU（交并比），作为唯一相似度度量
- `classify_rank()` — 对所有模板计算最大 IoU 确定牌面。包含特殊规则：JOKER 偏好（高窄字形）、3 vs 8 粘连修复（竖向开运算断开意外桥接）、遮挡小丑部分回退
- `joker_template_score()` — 专用 JOKER 模板评分
- `refine_joker_rank()` — 根据牌面窗口红色像素比例区分 RED_JOKER / BLACK_JOKER

**手牌检测流水线：**
1. `find_hand_card_edges()` — 在手牌 ROI（y=43%~92%屏高）内检测白色到非白色过渡找到左边缘
2. `detect_card_tops_for_edge()` — 多偏移扫描、去重、规则性评分（偏好阶梯一致性间距），在 rank/suit 间隙优先偏移（~32像素缩放）
3. `smooth_column_predictions()` — 同列一致性：如果同 x 位置的堆叠牌多数共享同一 rank，低置信度异常值重写为多数值
4. `detect_hand_ranks()` — 手牌检测主入口

**桌面出牌检测流水线（最复杂部分）：**
1. `build_text_mask_near_cards()` — 创建文字遮罩：检测白色像素（牌区域）→ 膨胀得到 card_zone → 提取落入膨胀白色区域的黑色/红色文字
2. `suppress_action_prompt_buttons()` — 移除中央操作按钮（"不出/提示/出牌"），使用两阶段槽位方案（3按钮和2按钮动画布局），圆角矩形雕刻遮罩
3. `suppress_right_jiabei_button()` — 移除右侧"加倍"按钮
4. `suppress_center_bomb_overlay()` — 移除中央炸弹动画叠加碎片
5. `suppress_thin_horizontal_bridges()` — 断开 UI 叠加造成的横向细桥接
6. `table_context_ok()` — 验证候选 rank 周围有足够白色牌背景（双窗口策略：完整窗口 + 顶部窗口）
7. `detect_table_ranks()` — 主表检测，多分支流水线：
   - 正常尺寸：直接 classify_rank() + table_context_ok()
   - 高瘦+花色粘连：仅裁剪顶部 rank 部分
   - 过宽/粘连：多宽度尝试，选最佳非 JOKER 匹配
   - 高 JOKER 形状：专用 JOKER 流水线
   - JOKER 碎片合并：合并小的近距离垂直碎片
   - 超大侧块 JOKER 分割：按列投影分割
   - 超大顶部中央 JOKER 分割：带长宽比约束的列投影分割
   - 宽块 rank 切片救援：通用宽块按列投影分割
   - 最终去重 + 负样本过滤

**逢人配（红心配）检测：**
- `yellow_heart_score()` — 检测黄/橙色心形标记
- `mark_wildcards()` — 标记 rank 与主牌相同且在探测窗口中有足够黄色心形信号的牌（>80 像素, >4.5%）

**主牌（级牌）检测：**
- `detect_trump_rank()` — 读取左右两个主牌指示器，两者必须一致（或一方明显无色另一方有色），返回主牌 rank 或 None
- `trump_crop_red_fraction()` / `trump_crop_color_active_fraction()` — 颜色活跃度指标用于主牌不匹配时的回退

**坐标系统：**
- 参考分辨率：1125×699
- `scaled(value, width)` — 将参考坐标缩放到实际屏幕
- 桌面候选人 ROI：x=[0.11w, 0.89w], y=[0.22h, 0.46h]
- 手牌边缘 ROI：y=[0.43h, 0.92h]

---

### 2. `realtime_card_events.py` — 多帧事件流引擎

#### 核心数据结构
```python
@dataclass
class CardItem:           # 事件输出的简化牌面
    rank: str
    wildcard: bool

@dataclass
class Event:              # 输出到流的事件
    ts: float; frame_id: int; event_id: int
    type: str             # "init_hand", "play", "clear"
    player: str           # "left", "top", "right", "self"
    cards: List[CardItem]; signature: str; confidence: float
    trump_rank: str
```

#### 关键功能

**座位分配：**
- `detect_seat_for_table_card()` — 根据 bbox 中心分配座位：左(cx<0.30w)、右(cx>0.70w)、上(cy<0.36h)、自己(中央, cy<0.72h)
- `split_table_by_seat()` — 按座位分组、过滤手牌区泄漏(y>0.43h)、修复 Singleton 行分割、按从左到右排序

**修复与稳定：**
- `repair_singleton_row_split()` — 修复因硬座位边界导致的同行单牌分割
- `repair_singleton_rank_outlier()` — 将一致性组中的低置信度异常值重写（如 "K K K 8" → "K K K K"）
- `repair_low_confidence_by_pattern()` — 枚举低置信度牌的所有组合，选择形成有效掼蛋牌型的组合（单张/对子/三带二/顺子/钢板/炸弹/天王炸）
- `stabilize_same_rank_count_dropout()` — 防止同牌计数瞬时下降（如"3333"因UI遮挡变成"333"）
- `suppress_vertical_same_rank_duplicates()` — 移除同一垂直线上较低位置的重复候选
- `suppress_mixed_joker_with_nonjoker()` — JOKER与非JOKER混合时仅保留JOKER

**事件稳定性：**
- `StableLatch` 类 — 签名必须连续出现 N 帧（`--stable-frames`，默认2帧）才发射事件
- `clear` 事件对4张以上统一组合有额外一次性宽限（`clear_hold_hits=2`），减少动画遮挡造成的瞬态误清除

**主循环 (`main()`)：**
- 离线模式：从 `--frame-dir` 读取PNG帧
- 实时模式：使用 `PIL.ImageGrab` 截屏
- 每帧：检测主牌（延迟+稳定帧门控）→ 检测手牌+逢人配+列平滑 → 检测桌面牌+逢人配 → 管理 init_hand 发射（需27张目标+主牌就绪） → 按座位处理桌面结果通过修复流水线 → 通过 StableLatch 发射 play/clear 事件

---

### 3. `card_plugin/` — Web 桥牌计数 UI

独立的单页应用，用于可视化掼蛋计牌：
- `auto_bridge.py` — Python桥接服务，将识别器事件流转发给Web UI（HTTP + SSE）
- `index.html` + `app.js`(~76KB) — 手牌计数、出牌追踪、自动断牌推断、时间线回放
- `bridge_client.js` — 客户端SSE桥接

---

## 数据流

```
屏幕/回放帧
    │
    ▼
realtime_card_events.py main()
    ├── detect_trump_rank()           # 主牌检测
    ├── detect_hand_ranks()           # 手牌检测 + 逢人配标记 + 列平滑
    ├── detect_table_ranks()          # 桌面牌检测 + 逢人配标记
    │       │
    │       ▼
    │   split_table_by_seat()         # 按座位分组
    │       │
    │       ▼
    │   修复流水线:
    │   - singleton_outlier           # 单牌异常值修复
    │   - vert_duplicate              # 垂直重复去除
    │   - mixed_joker                 # JOKER混合处理
    │   - pattern_repair              # 牌型模式修复
    │   - count_dropout_stable        # 计数稳定性
    │       │
    ▼       ▼
StableLatch (init_hand)    StableLatch (play/clear)
    │                           │
    ▼                           ▼
emit_event() ────────────► events.jsonl
                                │
                                ▼
                    card_plugin/auto_bridge.py
                    (通过SSE推送到Web UI)
```

---

## 核心算法要点

### 模板匹配
- 所有模板归一化为 48×64 的二值遮罩
- 同一 rank 有多个模板变体（如 JOKER 有14个），覆盖不同视觉外观
- 仅使用 IoU 作为相似度度量，不做特征提取

### 前景色判定
- 红色前景收紧条件：`r>125, r-g>36, r-b>36`（需深红才判定为前景，避免动画红色污染）
- JOKER 的 `strict_min_white` 放宽至 0.30

### 按钮抑制
- 使用圆角矩形雕刻遮罩，而非简单的帧跳过
- 支持3按钮和2按钮两种动画布局
- 同时抑制"加倍"按钮和炸弹动画叠加

### 牌型修复
- 支持：单张、对子、三张、三带二、顺子(5连)、三连对、钢板(两个连续三张)、炸弹(4+同牌)、天王炸(4张JOKER)
- 枚举所有低置信度牌的重写组合，选择形成有效牌型且分数损失最小的方案

---

## 配置参数（命令行）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--templates` | `"templates"` | 牌面模板目录 |
| `--trump-templates` | `"trump_rank_templates"` | 主牌模板目录 |
| `--negative-templates` | `"negative_templates"` | 负样本模板目录 |
| `--negative-min-score` | `0.86` | 负样本 IoU 阈值 |
| `--trump-min-score` | `0.75` | 主牌检测置信度阈值 |
| `--trump-stable-frames` | `2` | 主牌确认帧数 |
| `--stable-frames` | `2` | 事件确认帧数 |
| `--fps` | `3.0` | 截屏帧率 |
| `--min-init-hand` | `17` | 最小手牌数开始 init_hand |
| `--init-hand-target-count` | `27` | 满手牌目标数 |
| `--bbox` | — | 屏幕截取边界框 |

---

## 入口点

```bash
# 单帧识别
python recognize_card_ranks.py --image replay/raw/frame_000033.png --debug-out debug.png

# 多帧事件流（离线回放）
python realtime_card_events.py --frame-dir replay/raw --jsonl - --max-frames 80

# 多帧事件流（实时）
python realtime_card_events.py --jsonl events.jsonl

# 识别器 + Web UI 桥接
python card_plugin/auto_bridge.py --open-browser --bbox 0,0,1119,696

# 纯手动 Web UI
python card_plugin/ui_only_server.py --open-browser

# 调试可视化
python wenbo_generate_table_debug_pack.py --image frame.png --out debug_pack/
```