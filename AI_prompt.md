写一个脚本，给你一张图做输入，你要生成：
1. white_mask图，类似 02_white_mask_rgt205_ggt205_bgt205.png (用蓝框标出table ROI)
2. global_card_zone_dilation_union图
3. text_mask_near_cards，类wn似05_m0_text_mask_build_text_mask_near_cards.png
4. 二值版本的上图，类似05b_m0_binary_white_true_black_false.png
5. 做完prompt_button_suppression,  removed_delta, after_right_jiabei_suppression,after_thin_bridge_suppression等所有处理之后的二值text mask图。(参考01_m3_binary.png)
6. 用不同颜色标识出所有连通域的图 (参考02_m3_connected_components_colored.png和03_m3_components_bbox_id_overlay.png)
7. 按筛掉原因分色的图(参考05_shape_gate_reasons_overlay.png 包含 PASS + DROP 全部 component，带 cid 编号和图例。06_shape_gate_dropped_only_reasons_overlay.png 只显示被筛掉的，更清楚看“为什么掉)， 详细列出每个component被筛掉的原因，放进明细CSV（参考frame_000043_roi_components_shape_gate_reasons.csv），颜色映射和说明汇总写进了README_about_drop.txt（参考README.txt）
8. 用最终 dets 回标 pos/neg。pos 绿色、neg 红色、det 黄色+rank文字。(参考05_filtered_components_pos_neg_and_detections.png)
