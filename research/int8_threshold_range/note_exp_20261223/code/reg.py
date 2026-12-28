"""写真の読み込みと, 切り出しの名前から写真の名前を作る関数 (find_*.py 共通). 公開していない実験で使う関数は除いた."""
import re, numpy as np, cv2
from pathlib import Path
rd = lambda p, f: cv2.imdecode(np.fromfile(str(p), np.uint8), f)
photo = lambda n: re.sub(r"_\d+_\d+$", "", n)
