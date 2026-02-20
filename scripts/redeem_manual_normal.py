"""
Redeem manual: solo mercados NORMALES (CTF, no neg_risk).
Lanza redeem_manual.py con --mode normal. Nivel por defecto: normal.

Uso:
  python scripts/redeem_manual_normal.py
  python scripts/redeem_manual_normal.py --level spam --scan --hours 48
  python scripts/redeem_manual_normal.py --level moderate --slugs "btc-updown-5m-1771410900"
"""

import os
import sys
import subprocess

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

script = os.path.join(PROJECT_ROOT, "scripts", "redeem_manual.py")
args = ["--mode", "normal"] + [a for a in sys.argv[1:] if a != "--mode"]
sys.exit(subprocess.run([sys.executable, script] + args).returncode)
