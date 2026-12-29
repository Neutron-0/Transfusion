#!/usr/bin/env python3
"""Capture the real VM demonstration and the original program's sample outputs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from capture_film import ROOT, capture_vm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    (ROOT / ".lab").mkdir(exist_ok=True)
    result = capture_vm()
    with TemporaryDirectory(prefix="tf-source-") as tmp:
        source = Path(tmp) / "square.py"
        source.write_text(result["source"], encoding="utf-8")
        samples = []
        for value in (0, 1, 3, -4):
            output = subprocess.check_output(
                [sys.executable, str(source)], input=f"{value}\n", text=True
            )
            samples.append({"input": value, "python_output": int(output.strip())})
        result["samples"] = samples
        sys.path.insert(0, str(ROOT / "src"))
        from transfusion.cases import shrink
        package = Path(tmp) / "package"
        package.mkdir()
        (package / "package.blood").write_text('Package { name: "film" }\n', encoding="utf-8")
        probes = []

        def differs(value):
            expected = int(subprocess.check_output(
                [sys.executable, str(source)], input=f"{value}\n", text=True
            ).strip())
            test = f'\ntest "compare with Python" {{\n    assert(port_square({value}) == {expected})\n}}\n'
            (package / "main.blood").write_text(result["mutant"] + test, encoding="utf-8")
            p = subprocess.run(["blood", "test", "--engine", "vm"], cwd=package,
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=180)
            output = (p.stdout + p.stderr).strip()
            if p.returncode not in (0, 1) or (p.returncode and "assertion_failed" not in output):
                raise RuntimeError(output)
            probes.append(dict(input=value, expected=expected, failed=bool(p.returncode), output=output))
            return bool(p.returncode)

        initial = 16
        if not differs(initial):
            raise RuntimeError("The initial input did not reproduce the controlled defect")
        reduced, count = shrink(initial, differs, domain={"type": "int", "min": 0, "max": 16})
        if reduced != 1:
            raise RuntimeError(f"Unexpected reduced input: {reduced}")
        result["reduction"] = dict(initial=initial, reduced=reduced, count=count, probes=probes)
    result["scope"] = "Blood VM assertions against outputs of the original Python program."
    result["reduction_method"] = "Transfusion cases.shrink with real Blood VM comparison probes."
    with args.out.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2, ensure_ascii=False)
        out.write("\n")


if __name__ == "__main__":
    main()
