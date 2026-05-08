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

---

## 2. frame_000127 右侧 `Q*` 漏检（与“加倍”按钮干扰有关）

### 现象

- 期望：Right 出牌是 `8 8 8 Q*`。
- 实际：只识别出 `8 8 8`，最右侧 `Q*` 丢失。

### 图像证据（分步透视）

1) `card_zone` 与前景 mask 生成过程：

![frame127 card-zone steps](assets/issue_frame127_card_zone_steps.png)

2) 连通域分块结果（可见异常大块 `64x56`）：

![frame127 components](assets/issue_frame127_components.png)

3) 局部放大（原图 vs 二值 mask）：

![frame127 blob zoom](assets/issue_frame127_blob_zoom.png)

4) 形态学阶段对比（raw/open/close/fill_holes）：

![frame127 blob morph stages](assets/issue_frame127_blob_stages.png)

### 根因

不是 wildcard 标记失败，而是 rank 候选在 table 连通块阶段被污染：

- `Q` 数字与邻近像素（花色/按钮边缘/动画像素）在 table mask 里形成大连通块（`64x56`）。
- 该大块进入 `is_oversized_rank_merge` 分支时，旧逻辑采用单一固定宽度裁剪，容易把 `Q` 误裁成低分 `RED_JOKER` 样式片段，最终被丢弃。

### 修复

1. 连通块前预抑制右侧“加倍”按钮像素：`suppress_right_jiabei_button(mask, img)`。
2. oversized rank 裁剪从“固定单宽度”升级为“多宽度试裁，取最高分非 JOKER 结果”。
3. table mask 去掉 `fill_holes`（仅保留 opening + closing），降低封闭后整块填实造成的粘连放大。

### 验证结果

- `frame_000127` 恢复为：Right = `8 8 8 Q*`。
- 结论：仅靠 negative template 不能解决“牌+按钮混合大块”；需要“前置抑制 + 裁剪策略升级”。

---

## 3. frame_000043 按钮动画导致 right 从 `Q Q Q 6 6` 变成 `Q Q 6 6`（重复发事件）

### 现象

- `frame_000038` 已发过：Right = `Q Q Q 6 6`。
- `frame_000043` 在三按钮动画期间又发了：Right = `Q Q 6 6`。
- 因为 signature 变化，事件层误以为是新出牌，产生重复 `play`。

### 图像证据

1) 两帧按钮槽位与 right 区域对比（可见 43 帧有覆盖动画）：

![frame38 slots](assets/issue_overlay_qdrop_frame38_slots.png)
![frame43 slots](assets/issue_overlay_qdrop_frame43_slots.png)

2) `frame_000043` 的 table mask 流程分步图：

![frame43 stage build](assets/issue_overlay_qdrop_frame43_stage_build.png)
![frame43 stage prompt](assets/issue_overlay_qdrop_frame43_stage_prompt.png)
![frame43 stage bridge](assets/issue_overlay_qdrop_frame43_stage_bridge.png)

### 根因

这次不是“按钮挖空把左侧 `Q` 挖掉了”。

定位结果：

- 左侧 `Q` 连通块在 `build -> prompt -> jiabei -> bridge` 全流程里都还在；
- 该 crop 的分类结果仍是 `Q`（分数约 `0.796`）；
- 但在 `table_context_ok()` 被上下文白底门槛卡掉：
  - 按钮动画污染了 rank 下方区域，`ctx_white_full` 下降；
  - 侧边位兜底分支使用 `ctx_white_top` 时，原阈值仍略严，导致 `Q` 被拒绝。

因此本质是 **上下文过滤过严**，不是 **前景挖空误删**。

### 修复

文件：`recognize_card_ranks.py`  
函数：`table_context_ok()`

在“侧边位 + 低排 + 按钮遮挡”兜底中，新增/微调轻度放宽：

```text
score >= 0.78 and ctx_white_top >= 0.62
```

目的：仅放行“分类分数够高且上半白底仍然充足”的候选，避免把按钮噪声放进来。

### 验证结果

- `frame_000043` 恢复为 Right = `Q Q Q 6 6`，不再产生短签名重复事件。
- 回归检查：
  - `frame_000114`（历史按钮误检 `self:3`）未复发；
  - `frame_000127`（历史按钮误检 `self:6`）未复发。

结论：  
按钮相关问题需要分清两类机制：
1) 挖空阶段是否误删候选；  
2) 候选存在但被上下文门槛误拒。  
本问题属于第 2 类。
