"""
Единый прогон всех автотестов tests/check_*.py для Lenin Audio Books.
Запуск: venv/bin/python3 tests/run_all.py
"""
import glob
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(ROOT, "tests")


def main() -> int:
    tests = [p for p in sorted(glob.glob(os.path.join(TESTS_DIR, "check_*.py"))) if os.path.basename(p) != "check_llm.py"]
    if not tests:
        print("Не найдено ни одного теста tests/check_*.py")
        return 1

    t_all = time.time()
    passed, failed = [], []
    print(f"=== Запуск всех автотестов ({len(tests)}) ===", flush=True)
    for path in tests:
        name = os.path.basename(path)
        t0 = time.time()
        try:
            proc = subprocess.run(
                [sys.executable, path],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180,
            )
            dt = time.time() - t0
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            has_err = (
                proc.returncode != 0
                or "ОШИБКИ:" in out
                or any(
                    "FAIL" in line and "0 FAIL" not in line and "0 failed" not in line.lower()
                    for line in out.splitlines()
                )
            )
            if has_err:
                failed.append((name, proc.returncode, dt, out[-600:]))
                print(f"  [FAIL] {name} (code={proc.returncode}, {dt:.1f}s)", flush=True)
            else:
                passed.append((name, dt))
                print(f"  [ OK ] {name} ({dt:.1f}s)", flush=True)
        except subprocess.TimeoutExpired:
            dt = time.time() - t0
            failed.append((name, -1, dt, "TIMEOUT > 180s"))
            print(f"  [FAIL] {name} (TIMEOUT, {dt:.1f}s)", flush=True)

    print(f"\n=== ИТОГ: {len(passed)}/{len(tests)} OK, {len(failed)} FAIL за {time.time() - t_all:.1f} с ===")
    for name, code, dt, tail in failed:
        print(f"\n--- {name} (exit={code}) ---\n{tail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

