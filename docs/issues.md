# 问题复盘（Issues）

本文记录真实问题、定位过程、修复方案和验证结果，便于后续回归与排查。

## 1. frame_000004 上层 `10` 漏检

### 现象

- 期望：这一列应识别出两张 `10`（上层和下层）。
- 实际：只识别出下层一张 `10`。
- 影响：`init_hand` 的 rank 统计少一张 `10`，后续事件签名可能不稳定。

### 现场示意图

叠加图（候选窗口与起点）：

![Top10 Missed Overlay](assets/issue_top10_missed_overlay.png)

曲线图（`off=8` vs `off=20` 的 `row_score`）：

![Top10 Missed Curve](assets/issue_top10_missed_curve.png)

### 根因

问题发生在 `detect_card_tops_for_edge()` 的 offset 选优阶段，不在分类阶段。

- 同一列 `edge_x=517` 会尝试多个 `offset`。
- `off=20/32` 给出正确起点：`[472, 514]`。
- `off=8` 给出噪声起点：`[430, 514, 555]`。

旧逻辑 key 为 `(len(starts), regularity, -first_y)`，先比数量，导致 `off=8` 因为 `3 > 2` 被选中。

随后：

- `y=472`（上层 `10`）没有进入分类。
- `y=430` 误入分类但分数仅 `0.094`，低于阈值被丢弃。
- 结果只剩 `y=514` 那张 `10`。

### 关键细节

`off=8` 的 `y=555` 明明在牌内，却被当作起点，是因为该 8 像素竖条出现了局部白度跳变：

- `row_score[554]=0.0`
- `row_score[555]=1.0`

满足了起点条件 `prev < 0.35 && cur >= 0.75`，再加上 lookahead 区域均值较高，形成了假起点。

### 修复

文件：`recognize_card_ranks.py`，函数：`detect_card_tops_for_edge()`

- 将 offset 选优从“先比数量”改为“先比层叠规律性，再比数量”。
- 新 key：`(multi_flag, regularity, len(deduped), -first_y)`
  - `multi_flag=1` 表示至少有 2 个起点（更像真实叠牌）。
  - `regularity` 越接近预期步长越优先。

### 验证结果

- 修复后 `edge_x=517` 选出的起点为：`[472, 514]`。
- `frame_000004` 识别结果恢复为两张 `10`。
- signature 从 `... J J J 10 8 ...` 恢复为 `... J J J 10 10 8 ...`。
