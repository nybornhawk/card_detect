'''
Usage:
    python -
'''

from PIL import Image, ImageDraw
from pathlib import Path

# 改这里：填你当前代码里的比例
XMIN = 0.12
XMAX = 0.886
YMIN = 0.23
YMAX = 0.46

img_path = Path('replay/raw/frame_000084.png')
out_path = Path('later_to_analyse/frame_000084_table_roi_custom.png')
out_path.parent.mkdir(parents=True, exist_ok=True)

img = Image.open(img_path).convert('RGB')
d = ImageDraw.Draw(img)
w, h = img.size

roi = (int(w*XMIN), int(h*YMIN), int(w*XMAX), int(h*YMAX))
for k in range(3):
    d.rectangle((roi[0]-k, roi[1]-k, roi[2]+k, roi[3]+k), outline=(255,90,90))
d.text((roi[0]+4, max(0, roi[1]-18)), f'ROI x:[{XMIN}w,{XMAX}w] y:[{YMIN}h,{YMAX}h]', fill=(255,90,90))

img.save(out_path)
print(out_path)
