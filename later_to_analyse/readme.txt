python realtime_card_events.py --bbox 0,0,1119,696 --jsonl - --clear-replay

python realtime_card_events.py --bbox 0,0,1119,696 --jsonl - --save-frame-dir .\replay\raw --save-debug-dir .\replay\debug --stable-frames 2  --clear-replay

流程: detect -> crop -> mask -> compare?

- 给出连通域叠加图和二值化 text mask 原图

text mask 的生成原理就是这几步（在 recognize_card_ranks.py (line 649)）：

先找“白牌区域”
white = (r>205)&(g>205)&(b>205)，然后做 9x9 膨胀得到 card_zone
见 recognize_card_ranks.py (line 653)

再找“可能是文字的像素”
black 或 red 像素
见 recognize_card_ranks.py (line 658)

只保留在牌区附近的文字
text = (black | red) & card_zone
见 recognize_card_ranks.py (line 661)

形态学清理
opening(2x2)、closing(2x2)、fill_holes
见 recognize_card_ranks.py (line 662)


--stable-frames 1:
看起来只需要考虑将显示三种按钮的帧忽略不算，另外有顺子动画的剔除不算。应该准确率就很高了。




出牌候选范围
==================
每一帧的“出牌区候选总范围”是动态按画面尺寸计算的，但比例是固定的。
当前代码在 detect_table_ranks() 里用的是::

   x = 0.08 * width  ~ 0.92 * width
   y = 0.18 * height ~ 0.46 * height

所以如果画面一直是 1119x696，像素框就是固定的 x=89~1029, y=125~320；如果窗口缩放了，它会按新宽高重新算。

不是按玩家分别设定候选范围。流程是先用一个全局出牌候选范围找所有可能的牌面文字，然后再按每个检测框的中心点分配给玩家。
玩家归属逻辑在 detect_seat_for_table_card() ::

    left:  cx < 0.30w 且 cy < 0.72h
    right: cx > 0.70w 且 cy < 0.72h
    top:   cy < 0.34h
    self:  0.30w <= cx <= 0.70w 且 cy < 0.72h

注意这里有优先级：先判断 left/right，再判断 top，再判断 self。所以左上/右上的牌会优先归 left/right，不会被 top 抢走。

也就是说，现在不是“四个玩家各自一块候选区”，而是::

    全局候选范围 -> 识别牌面 -> 按 bbox 中心点分玩家


见图: table_candidate_and_seat_zones.png

红框：全局出牌候选范围，只有红框内的文字/牌面会进入 detect_table_ranks()。
黄色：left 归属区
绿色：top 归属区
蓝色：right 归属区
紫色：self 归属区
