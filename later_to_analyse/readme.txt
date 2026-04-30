python realtime_card_events.py --bbox 0,0,1119,696 --jsonl - --save-frame-dir .\replay\raw --save-debug-dir .\replay\debug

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
