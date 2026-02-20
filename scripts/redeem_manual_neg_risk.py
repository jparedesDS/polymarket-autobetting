"""
Redeem manual: solo mercados NEG_RISK.
Lanza redeem_manual.py con --mode neg_risk. Nivel por defecto: normal.

Uso:
  python scripts/redeem_manual_neg_risk.py
  python scripts/redeem_manual_neg_risk.py --level spam --scan --hours 48
  python scripts/redeem_manual_neg_risk.py --level moderate --slugs "btc-updown-15m-1771410600"
"""

import os
import sys
import subprocess

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

script = os.path.join(PROJECT_ROOT, "scripts", "redeem_manual.py")
args = ["--mode", "neg_risk"] + [a for a in sys.argv[1:] if a != "--mode"]
sys.exit(subprocess.run([sys.executable, script] + args).returncode)
