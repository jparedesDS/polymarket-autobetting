"""
Redeem manual: solo mercados NORMALES (CTF, no neg_risk).
Lanza redeem_manual.py con --mode normal.

Uso:
  python scripts/redeem/redeem_manual_normal.py
  python scripts/redeem/redeem_manual_normal.py --level spam --scan --hours 48
"""
import os
import sys
import subprocess
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
while _PROJECT_ROOT.name != "scripts":
    _PROJECT_ROOT = _PROJECT_ROOT.parent
PROJECT_ROOT = str(_PROJECT_ROOT.parent)
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

script = os.path.join(PROJECT_ROOT, "scripts", "redeem", "redeem_manual.py")
args = ["--mode", "normal"] + [a for a in sys.argv[1:] if a != "--mode"]
sys.exit(subprocess.run([sys.executable, script] + args).returncode)
