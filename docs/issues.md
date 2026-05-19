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

---

## 4. frame_000043：left 出牌 `6 Q* 8 9 10` 漏掉 `10`

### 现象

- 期望：left = `6 Q* 8 9 10`
- 实际：left = `6 Q* 8 9`
- 用户疑问：既然已经做了 `不出/提示/出牌` 按钮区域挖空，为什么还是会漏牌？

### 图像证据

1) 检测流水线分步图（build/prompt/final）：

![left10 pipeline](assets/issue_left10_miss_pipeline.png)

2) `10` 候选的上下文判定窗口（rank crop / ctx_full / ctx_top）：

![left10 context](assets/issue_left10_context_explain.png)

3) 按钮挖空差分图（被挖掉像素）：

![left10 prompt diff](assets/issue_left10_prompt_diff_explain.png)

### 根因

这次不是“按钮挖空把 `10` 删掉了”，而是：

- `10` 候选连通块在 final mask 中仍存在；
- `classify_rank` 已给出 `('10', 0.7006)`；
- 但 `table_context_ok()` 因按钮动画污染了下方白底上下文，导致 `ctx_white_full` 低于阈值而拒绝该候选。

关键数据（frame_43）：

- 候选框约：`(268,246,293,275)`
- 分类分数：`0.7006`
- `ctx_white_full ≈ 0.433`（偏低）
- `ctx_white_top ≈ 0.757`（上半区其实健康）

另据差分图统计：

- `removed_total_pixels = 5199`
- `removed_in_left_focus = 445`
- `removed_in_left10_bbox = 0`

说明按钮挖空在全局有作用，但对该 `10` 框没有直接删除。

### 修复

文件：`recognize_card_ranks.py`  
函数：`table_context_ok()`

新增侧边位按钮遮挡兜底：

```text
if score >= 0.70 and ctx_white_top >= 0.72: return True
```

意图：仅在“分数达标 + 上半区白底很强”时放行，避免漏掉被按钮遮挡下半区的真实牌（尤其 `10`）。

### 验证结果

- `frame_000043` 恢复为：left = `6 Q* 8 9 10`
- 事件流回归（前 70 帧）已发出：`left 6 Q* 8 9 10`
- 历史按钮误检帧 `frame_000114` / `frame_000127` 未复发。

---

## 5. frame_000054：left 出牌 `8 8 9 9 10 10` 漏掉第一个 `10`

### 现象

- 期望：left = `8 8 9 9 10 10`
- 实际：left = `8 8 9 9 10`
- 后续牌型修补还可能把最后一张低分 `10` 改成 `8`，形成错误的 `8 8 9 9 8`。
- 用户疑问：既然已经有 `不出 / 提示 / 出牌` 按钮挖空，为什么这个被按钮遮挡的 `10` 还是没识别？

### 图像证据

1) 原图标注：红框是漏掉的第一个 `10`，绿框是其他牌，蓝框是按钮挖除的大致区域。

![frame54 left annotated](assets/issue_frame54_left_annotated.png)

2) 按钮挖除后的 left ROI mask。可以看到按钮前景确实被挖掉了。

![frame54 after button carve](assets/issue_frame54_after_button_carve_mask.png)

3) 最终连通块 overlay。漏掉的第一个 `10` 候选仍然存在，并不是被挖空删掉。

![frame54 components](assets/issue_frame54_components_overlay.png)

4) `ctx_white_full` 和 `ctx_white_top` 的区别。红框是 rank crop，蓝框是 top window，黄框是 full window，紫色点是按钮挖除区域。

![frame54 ctx full vs top](assets/issue_frame54_ctx_full_vs_top.png)

### 根因

这次按钮挖除是生效的，但它只作用在 **text mask 前景** 上，避免按钮文字/色块和牌面文字粘成大连通块。

漏掉的第一个 `10` 在前景阶段并没有丢：

```text
bbox = (269, 242, 296, 273)
classify_rank = 10
score = 0.7785
```

真正拒绝它的是后续的 `table_context_ok()` 白牌上下文检查：

```text
ctx_white_full = 0.332
ctx_white_top  = 0.524
prompt_removed_overlap = 457
```

解释：

- `ctx_white_full` 会从 rank 框向右、向下扩展，用来确认周围像真实白牌；
- 这个 full window 吃进了“不出”按钮主体，所以白色比例被拉低到 `0.332`；
- `ctx_white_top` 只看 rank 同高度附近，没有吃进按钮主体，仍有 `0.524`；
- 按钮挖除区域和该候选的 full window 明显重叠，说明 full 白底变低是按钮遮挡造成的。

所以问题不是“按钮挖除没起作用”，而是：

```text
按钮从 mask 里挖掉了，
但原始 RGB 里的按钮仍然遮住白色牌面背景，
导致 ctx_white_full 偏低。
```

### 修复

文件：`recognize_card_ranks.py`

涉及函数：

- `suppress_action_prompt_buttons()`
- `table_context_ok()`
- `detect_table_ranks()`

做法：

1. `suppress_action_prompt_buttons(..., return_removed=True)` 返回 `prompt_removed_mask`，记录本帧哪些前景像素是按钮挖掉的。
2. `detect_table_ranks()` 将 `prompt_removed_mask` 传给 `table_context_ok()`。
3. `table_context_ok()` 在侧边低排候选中加入按钮遮挡特例：

```python
if prompt_removed_mask is not None and score >= 0.74 and ctx_white_top >= 0.50:
    prompt_overlap = int(prompt_removed_mask[y0:ctx_y1, x0:ctx_x1].sum())
    if prompt_overlap >= max(24, scaled(24, w)):
        return True
```

这个放松很窄：

- 候选必须在 side-seat lower row；
- 分类分数要至少 `0.74`；
- `ctx_white_top` 至少 `0.50`；
- full context window 必须和按钮挖除区域明显重叠。

没有按钮 overlap 的低白底候选不会因此放行。

### 验证结果

`frame_000054` 修复后：

```text
split   8 8 9 9 10 10
outlier 8 8 9 9 10 10
pattern 8 8 9 9 10 10
```

第一个 `10` 恢复为：

```text
rank=10
score=0.7785
bbox=(269, 242, 296, 273)
```

---

## 6. frame_000056：left `10♠` 花色下半部分误检为 `self:4`

### 现象

事件日志出现：

```json
{"frame_id": 56, "type": "play", "player": "self", "signature": "4", "confidence": 0.5858}
```

但画面上 self 没有出牌。真实桌面状态是 left 仍在展示上一手：

```text
left = 8 8 9 9 10 10
self = 空
```

### 图像证据

1) 误检位置总览。红框是被识别成 `4` 的区域；绿框是 left 最后一张 `10♠`；黄色竖线是 self 归属区的左边界，橙色横线是 table/hand 分界。

![frame56 self4 annotated](assets/issue_frame56_self4_annotated.png)

2) 实际送入 `classify_rank()` 的 crop。它位于 left `10♠` 的大黑桃花色右下部分。

![frame56 self4 crop on original](assets/issue_frame56_self4_crop_on_original.png)

3) crop 放大图和 top scores。

![frame56 self4 crop enlarged](assets/issue_frame56_self4_crop_enlarged.png)

4) 实际用于模板匹配的前景 mask。

![frame56 self4 mask enlarged](assets/issue_frame56_self4_mask_enlarged.png)

### 根因

误检候选：

```text
bbox = (334, 292, 358, 330)
center = (346, 311)
classify_rank = 4
score = 0.5858
```

这个区域不是点数 rank，而是 left 最后一张 `10♠` 的大黑桃花色下半部分。由于 crop 比较窄，前景 mask 归一化后和 `4` 模板的 IoU 最高：

```text
4     0.5858
Q     0.5229
10    0.5112
JOKER 0.4945
6     0.4855
```

它被归到 self 的原因是空间边界刚好卡线：

```text
cx = 346
self_x_min = 0.30w = 335.7
```

所以 `detect_seat_for_table_card()` 认为它属于 self。与此同时：

```text
y0 = 292
table_hand_split_y ≈ 299
```

它又刚好在手牌泄漏过滤线之上，没有被 `split_table_by_seat()` 的 hand-area guard 删掉。

完整链路：

```text
left 10♠ 大黑桃花色下半部分
-> 被当作 table 连通块候选
-> 裁剪后误分类为 4
-> bbox 中心点越过 0.30w，归属到 self
-> y0 又刚好在 table/hand split 上方
-> 输出 self:4
```

### 修复

将这个具体误检 crop 加入 negative template：

```text
negative_templates/NEG_SPADE_10S_SELF4_1.png
```

来源：

```text
frame_000056
bbox=(334, 292, 358, 330)
```

negative template 使用同样的前景 mask 流程：

```text
extract_foreground_mask -> normalize_mask -> negative_template_score
```

这样它会在 `detect_table_ranks()` 最后的 negative filtering 阶段被过滤。

### 验证结果

不使用 negative template：

```text
self 4 [('4', 0.586, (334, 292, 358, 330))]
```

使用 negative template 后：

```text
self []
left 8 8 9 9 10 10
```

结论：  
这个问题不适合继续放宽/收紧 `ctx_white`，因为候选本身来自真实牌面花色，不是按钮噪声。更合适的处理方式是把这种“花色局部像 rank”的形状加入 negative templates。

## 7. frame_000001 上层 `7` 漏检

### 现象

第 1 帧 self 手牌里同一列实际有两张 `7`，但初始手牌只识别出下面那张。

事件里的手牌缺少上层 `7`，导致 rank 统计少一张：

```text
实际：... 7 7 ...
识别：... 7 ...
```

### 图像证据

1) 第 1 帧 `7` 这一列的候选框。上层候选已经被切出来，但标签显示最高分类为 `K:0.366`，低于手牌阈值；下层 `7` 是 `7:0.935`。

![frame1 7 column annotated](assets/issue_frame1_7_column_annotated.png)

2) 实际送入 `classify_rank()` 的上层 `7` crop。可以看到 rank 窗口里带了牌叠边界线/遮挡残留。

![frame1 7 candidate y472](assets/issue_frame1_7_candidate_y472.png)

### 根因

问题不在切牌起点。`detect_card_tops_for_edge()` 已经在 `edge_x=660` 找到了两个 top：

```text
tops = [470, 512]
```

两个候选窗口分别是：

```text
上层 7 bbox=(662, 472, 696, 518)
下层 7 bbox=(662, 514, 696, 560)
```

分类分数如下：

```text
上层候选 top5:
K      0.3665
7      0.3360
A      0.3119
JOKER  0.3116
4      0.3008

下层候选:
7      0.9355
```

`detect_hand_ranks()` 的 `min_score=0.42`，所以上层候选没有被误发成 `K`，而是直接被丢弃。根因是这张上层 `7` 的前景 mask 与现有 `7` 模板差异较大，模板覆盖不足。

### 修复

将第 1 帧上层低分 `7` 加入 rank 模板：

```text
templates/7_9.png
```

来源：

```text
frame_000001
bbox=(662, 472, 696, 518)
```

生成方式沿用普通 rank 模板流程：

```text
extract_foreground_mask -> save_mask
```

### 验证结果

新增模板后，同一 crop 的分类结果变为：

```text
classify_rank = 7
score = 1.0
```

第 1 帧手牌检测结果恢复为两张 `7`：

```text
RAW_7_COL 7 1.0000 (662, 472, 696, 518)
RAW_7_COL 7 0.9355 (662, 514, 696, 560)
```

修复后示意图：

![frame1 7 column after template](assets/issue_frame1_7_column_after_template.png)

---

## 8. init_hand 手里多出一张普通 `10`（实为“逢人配”竖字触发伪牌头）

### 现象

- 在一局 `trump_rank=10` 的开局里，`init_hand` 识别为：
  - `10` 普通牌 `3` 张
  - `10*`（红配）`1` 张
- 实际手牌应为：
  - `10` 普通牌 `2` 张
  - `10*`（红配）`1` 张

对应事件（节选）：
```json
{"type":"init_hand","frame_id":8,"hand_snapshot_frame_id":3,"signature":"... 10 10 10 10* ..."}
```

### 图像定位（本次真实样本）

1) 同一列检测到了两个“牌头”  
上方是真牌头，下面是伪牌头（红线）。伪牌头进入 rank 裁窗后被误识别成普通 `10`。

![false top overlay](assets/explain_false_top_frame3_overlay.png)

2) 触发伪牌头的条带评分曲线（触发条带 `x=[176,184)`）  
可见在 `y=553` 发生了 `prev<0.35 && cur>=0.75` 的跳变，并且 lookahead 均值满足阈值。

![false top strip score](assets/explain_false_top_frame3_strip.png)

3) 二值条带可视化  
在下方又形成了一段白块结构，导致算法把它当成“新一张牌的顶部”。

![false top mask strip](assets/explain_false_top_frame3_mask_strip.png)

### 根因

- 问题不在 wildcard 标注，而在手牌顶点检测 `detect_card_tops_for_edge()`：
  - 同列出现 `tops=[512,553]`
  - `y=553` 是伪牌头（来自“逢人配”竖字/边缘结构）
- 伪牌头对应裁窗 `bbox=(158,555,192,601)`，分类为普通 `10`，分数约 `0.4536`；
- 该分数仍高于手牌阈值 `min_score=0.42`，因此被保留，最终导致普通 `10` 多 1 张。

### 修复方案

采用负样本拦截（negative template）：

1. 从误检裁窗提取 mask，新增负样本：
   - `negative_templates/NEG_SELF_FAKE_TOP_10_1.png`
2. 将 negative 过滤从“仅桌牌”扩展到“手牌也生效”：
   - `detect_hand_ranks(..., negative_templates, negative_min_score)` 增加负样本过滤
   - `realtime_card_events.py` 中手牌调用链同步传入 `negative_templates`

### 验证结果

使用 `frame_000003`（即 `init_hand` 快照帧）复测：

- 修复前：`n=28`，普通 `10` 为 `3` 张，`10*` 为 `1` 张
- 修复后：`n=27`，普通 `10` 为 `2` 张，`10*` 为 `1` 张（与真实手牌一致）

结论：  
本 issue 的核心不是“伪牌头出现”（允许出现），而是“伪牌头裁窗未被拦截”。  
通过负样本 + 手牌链路负过滤后，可稳定消除该类误检。


---

## 9. frame_000034 self ?????right ?? 7 ??????

### ??

??????????

```text
frame_29: self -> 5 5 6 6 7 7   (??)
frame_34: self -> 5 5 6 6 7 7 7 (????????? 7)
frame_35: right -> 7 8 8 9 9
```

???????????????

```json
{"frame_id": 29, "type": "play", "player": "self", "signature": "5 5 6 6 7 7"}
{"frame_id": 34, "type": "play", "player": "self", "signature": "5 5 6 6 7 7 7"}
{"frame_id": 35, "type": "play", "player": "right", "signature": "7 8 8 9 9"}
```

### ????

1) 29 ?????self ??? `5 5 6 6 7 7`??????
![frame29 baseline self556677](assets/issue_frame29_baseline_self556677_annotated.png)

2) 34 ??????right ?? `7` ??? `self`??
![frame34 self extra7 annotated](assets/issue_frame34_self_extra7_annotated.png)

3) 34 ?????????? `x=0.70w` ? right ????
![frame34 self extra7 zoom border](assets/issue_frame34_self_extra7_zoom_border.png)

4) ??? 34 ???????? `7` ??? right??
![frame34 after row repair assignment](assets/issue_frame34_after_row_repair_assignment.png)

### ??

???????? + ???????????

1. **??? seat ???????**
   - ?? `w=1119` ??`right` ??? `x > 0.70w = 783.3`
   - ?????`bbox=(754,244,774,274)`??? `cx=764.0`
   - ? `764.0 < 783.3`????? `self`

2. **????????????**
   - `repair_singleton_row_split()` ???? `y0` ????`row_band=31`
   - 34 ???
     - right ? `y0?243/244`
     - self ? `y0?272/273`
   - ???? `~29`????????????
   - ??? seat ???? `self:7, right:5`???? `minor_count==1`???????????? seat?

???? `self` ???? `7`??????????? `self: 5 5 6 6 7 7 7`?

### ??

?? `realtime_card_events.py` ? `repair_singleton_row_split()`?

- ??? `row_band` ???
- ???????????????????? y ? overlap ???????
- ?? `y=243` ? `y=273` ??????????

?????

- right ??? self ??????????
- ????? `right:5 + self:1` ??? split?
- `minor_count==1` ??????????? `right`?

### ????

?????? `max_frames=45`?

```text
self    5 5 6 6 7 7
right   7 7 8 8 9 9
right   2
```

?????? `tmp_seq/events_after_fix.jsonl` ??

- ???? `frame_34 self 5 5 6 6 7 7 7`
- `right` ? `frame_35` ????? `7 7 8 8 9 9`

???
?????? seat ??????????????? rank ???????????????????? play ?????

---

## 10. frame_000115：top BLACK_JOKER 因炸弹残留红光触发 `clear`（重复事件根因）

### 现象

- 期望：`frame_112` 到 `frame_117` 属于同一次 top 出小王事件，中间不应出现 `top clear`。
- 实际：旧逻辑在 `frame_115` 触发了 `top clear`，导致 `frame_117` 又发一次 `top BLACK_JOKER`，被事件层当作新事件。

关键日志片段（旧行为）：

```text
frame_112: top play BLACK_JOKER
frame_115: top clear
frame_117: top play BLACK_JOKER
```

### 图像证据

1) 112/115/116 对比（原图 + text mask）

![top joker 115 raw mask compare](assets/issue_top_joker_115_raw_mask_compare.png)

2) `frame_115` 连通域叠加图。红框是异常大连通域（旧问题 `id50`），绿框是期望的 joker 区域。

![top joker 115 components](assets/issue_top_joker_115_components_overlay.png)

3) 异常大连通域列投影。旧逻辑只得到一个超宽段，无法按窄 joker 片段规则切分。

![top joker 115 col projection](assets/issue_top_joker_115_col_projection.png)

4) 即使在大连通域内，最佳窄切片仍落在真实 joker 位置（说明“信息在图里”）。

![top joker 115 best slice](assets/issue_top_joker_115_best_slice_overlay.png)

5) `frame_115` 的红色命中区域（受 `frame_114` 炸弹动画残留光照影响）。

![top joker 115 red mask](assets/issue_top_joker_115_red_mask.png)

### 根因

- `frame_115` 在 top joker 区域出现短时“泛红白底”。
- 旧 `build_text_mask_near_cards()` 的红色阈值较宽，导致该区域被大面积误判为前景，形成异常连通域。
- 即使后续能切回 joker 候选，仍可能在“上下文白底”或 negative-template 阶段被误拒。
- 本质是检测链路的视觉鲁棒性问题，不是事件层稳定器本身的问题。

### 修复

1. 收紧 text mask 的 `red` 条件，降低炸弹残留红光导致的误连通。
2. 增加 `white_with_boom_red_light_fraction()`：把“受爆炸红光影响的泛红白底”作为补充白底。
3. 新增 `white_context_fraction()`：按“普通白底 OR 泛红白底”判定，通过任一即算白底达标。
4. 在 top-center joker 的 negative-template 过滤处增加窄条件兜底，避免真实 joker 被误杀。

### 验证结果

回放 `replay/raw`（前 130 帧）后，关键区间变为：

```text
frame_112: top play BLACK_JOKER
frame_115: left play 4 4 4 4
frame_117: (无重复 top BLACK_JOKER)
```

即：`frame_115` 不再触发 `top clear`，`112~117` 保持同一事件连续性。

回归日志：

- `replay/debug/detail_log_regression_boomwhite_or.txt`
- `replay/debug/events_regression_boomwhite_or.jsonl`

---

## 11. frame_000050：`right` 边界牌误分到 `self`，触发错误事件 `self: 8`

### 现象

- `detail_log.txt` 出现错误事件：

```json
{"frame_id": 50, "type": "play", "player": "self", "signature": "8", "confidence": 0.8913}
```

- 同时上下文里真实出牌应是 `right` 的一组牌（`8/9` 组合），不应由 `self` 单独出 `8`。

### 根因

问题发生在座位切分，不在 rank 分类。

1. `detect_seat_for_table_card()` 使用硬边界：
   - `right_x_min = int(width * 0.70)`（1119 宽时约 `783`）
2. 该张 `8` 的框中心约 `cx=766`，落在边界左侧，被先判到 `self`。
3. 旧 `repair_singleton_row_split()` 只在“同一行恰好两家”时修复，三家同排（`left + self + right`）时不触发。
4. 在稳定器累计下，`self:8` 连续满足 `stable_frames`，最终被发成 `play` 事件。

### 修复

文件：`realtime_card_events.py`  
函数：`repair_singleton_row_split()`

- 将规则从“仅两家同排”升级为“通用同排单张并回”：
  - 支持两家、三家或更多席位同排场景；
  - 当某席位在该排仅 1 张，且与邻侧簇在空间上有足够邻域支持时，回并到邻侧簇席位；
  - 保留 top-lane 约束，避免跨 lane 误并。

说明：  
本次最终采用的是通用并回逻辑；中途实验过的定向 `self` 特判规则已撤回，不作为最终方案。

### 验证结果

1. 帧级回归（49/50/51）：

```text
frame 49: self=8, right=8
frame 50: self=空, right=8 8 8 9 9 9
frame 51: self=空, right=8 8 8 9 9 9
```

2. 事件流回归（`--max-frames 60`）：

- 不再出现 `frame_50 self:8` 事件；
- 该段事件顺序恢复为：
  - `right 8 8 8 9 9 9`
  - `top 7 7 7 7`
  - `left K K K K`
  - `left 8`

结论：  
这是典型的“边界牌 + 同排分裂”问题，修复点应放在 seat split 的同排并回，而不是继续放宽分类或上下文阈值。



---

## 12. frame_000001~frame_000010????? `2` ??????`init_hand` ?? 26 ?

### ??

- ????????????? `2 2`?
- ???????1~10??????? `2`?`init_hand` ???? `26/27`?
- ???????????????????????

### ?????

1) ???????? `2` ????????????

![right2 occlusion annotated](assets/issue_right2_occlusion_frame2_annotated.png)

2) ???????????????

![right2 tops compare](assets/issue_right2_top_candidates_compare.png)

### ??

?????????IoU???????????? `detect_card_tops_for_edge()` ? offset ???

- ? `edge_x=1009` ?????????????
  - ????`[510, 552]`?????????????? `2`?
  - ?????`[469, 510]`
- ??????????????????????????? `2` ????? `classify_rank()`?

### ??

???`recognize_card_ranks.py`  
???`detect_card_tops_for_edge()`

- ???????????
  - ?????????`stability_tol=0.35`???????????????????
  - ?? `min_top_gain`?? 0.6 ???????????????

### ????

- `frame_000002 ~ frame_000010`????? `2` ??????
- `init_hand` ? `26/27` ??? `27/27`????????
- ????? 15 ???????? `init_hand`?

---

## 13. frame_000061：left 出牌 `RED_JOKER` 漏检（`cid=123` 被 `bh>38` 标记但未最终放行）

### 现象

- 期望：`frame_000061` 左侧应识别出 `RED_JOKER`。
- 实际：修复前 `final_dets=0`，该帧未产出任何 table 检测。
- 用户观察：`07_shape_gate_component_reasons.csv` 中 `cid=123` 为 `shape_pass=False`，`drop_reason=bh>38`，怀疑“细长大王是否被提前 drop”。

### 图像证据

1) 修复前 shape-gate 视图（`cid=123` 落在 `bh>38` 组合中）：

![frame61 shape gate before](assets/issue_frame61_joker_shape_gate_before.png)

2) 修复前最终检测视图（无任何 final det）：

![frame61 final before](assets/issue_frame61_joker_final_before.png)

3) 修复后最终检测视图（恢复 `RED_JOKER`）：

![frame61 final after](assets/issue_frame61_joker_final_after.png)

### 关键定位结论

`cid=123` 的关键数据如下：

```text
cid=123
bbox=(137,275,151,324)
bw=14, bh=49, area=358
classify_rank -> RED_JOKER (score≈0.5747)
joker_template_score≈0.5427
ctx_white_full≈0.444
```

这次问题不是“在 debug csv 的 shape gate 阶段就被最终丢弃”。

真实链路是：

1. `cid=123` 因 `bh>38` 在 debug 视图被标记为 shape-drop；
2. 但在主流程 `detect_table_ranks()` 中，它仍会进入 `is_tall_rank_with_suit` 分支继续分类；
3. 分支内虽然已分类为 `RED_JOKER`，但被 `table_context_ok(strict_min_white=0.45)` 拒绝；
4. 最终导致漏检。

### 修复

文件：`recognize_card_ranks.py`（`is_tall_rank_with_suit` 分支）

在 `table_context_ok()` 失败后新增 Joker 专用兜底：

- 仅在 `rank in {JOKER, BLACK_JOKER, RED_JOKER}` 且细长竖条形态成立时触发；
- 复核 `joker_template_score(crop_full) >= 0.50`；
- 复核局部白底 `ctx_white >= 0.30`；
- 满足后按 Joker 结果放行（并保留更高置信度分数）。

意图：避免侧边/中路竖排大王在短时遮挡下被严格白底门槛误杀，同时不放宽到普通 rank。

### 回归结果

对 `replay/raw` 全量 338 帧做 `HEAD(改前) vs 当前(改后)` 对照：

- 仅 8 帧发生变化：`frame_000061`~`frame_000068`；
- 变化全部为新增同一条检测：`RED_JOKER (136,274,152,325, score=0.5747)`；
- 无 `JOKER` 检测被移除；
- 无其它类型新增误检。

回归报告：`tmp_seq/regression_table_head_vs_cur_frame000061_fix.json`
