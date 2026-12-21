"""Every test here: python3 tests/run_all.py (exit 1 when one fails)."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
failed = [t.name for t in sorted(HERE.glob("test_*.py"))
          if subprocess.run([sys.executable, str(t)], cwd=HERE.parent).returncode]
print(f"run_all: {'PASS' if not failed else 'FAIL: ' + ', '.join(failed)}")
sys.exit(1 if failed else 0)
