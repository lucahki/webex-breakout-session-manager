"""Run every test: python3 tests/run_all.py   (exit code 0 = all passed)."""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = ["test_breakouts.py", "test_robustness.py", "test_report.py", "test_flow.py", "test_update.py", "test_safety.py"]
failed = []
for t in TESTS:
    print("=" * 70 + "\n" + t, flush=True)
    r = subprocess.run([sys.executable, os.path.join(HERE, t)], capture_output=True, text=True)
    out = r.stdout + r.stderr
    tail = "\n".join(out.strip().splitlines()[-3:])
    print(tail)
    if r.returncode != 0 or "ALL PASS" not in out:
        failed.append(t)
        print(out[-4000:])
print("\nSUMMARY:", "ALL PASS" if not failed else "FAILED: " + ", ".join(failed))
sys.exit(1 if failed else 0)
