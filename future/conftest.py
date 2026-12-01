"""把 future/ 加入 sys.path，使 tests/ 能导入 cta、backtest、scripts（设计 §2.4 目录结构）。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
