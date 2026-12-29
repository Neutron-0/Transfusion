#!/usr/bin/env python3
"""Refresh the film evidence with a trusted local Blood compiler and native toolchain."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, str(ROOT / "bin/transfusion")]


def run(args, cwd, expected=0):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    if p.returncode != expected:
        raise RuntimeError(f"{args[0]} exited {p.returncode}, expected {expected}\n{p.stdout}\n{p.stderr}")
    return (p.stdout + p.stderr).strip()


def capture():
    with TemporaryDirectory(prefix="transfusion-capture-") as tmp:
        root = Path(tmp)
        source = "def square(x: int) -> int:\n    return x * x\n\nprint(square(int(input())))\n"
        (root/"square.py").write_text(source, encoding="utf-8")
        translated = run([*CLI, "translate", "square.py", "port", "--app"], root)
        package = root/"port/port"
        file = package/"port.blood"
        original = file.read_text(encoding="utf-8").strip()
        (root/"cases.jsonl").write_text("0\n1\n3\n-4\n", encoding="utf-8")

        def build(name):
            checked = run(["blood", "check"], package)
            built = run(["blood", "build", "--release", "main"], package)
            binary = package/("main.exe" if os.name == "nt" else "main")
            if not binary.is_file():
                raise RuntimeError("Blood did not produce the expected executable")
            dest = package/(name + binary.suffix)
            binary.rename(dest)
            return checked + "\n" + built, dest

        def compare(binary, expected):
            return run([*CLI, "compare", "--cases", "cases.jsonl", "--", sys.executable,
                        "square.py", ":::", str(binary)], root, expected)

        ok, binary = build("main_ok")
        initial = compare(binary, 0)
        mutant = original.replace("(v_x * v_x)", "(v_x + v_x)")
        if mutant == original:
            raise RuntimeError("Expected multiplication expression was not emitted")
        file.write_text(mutant + "\n", encoding="utf-8")
        bug, binary = build("main_bug")
        mismatch = compare(binary, 1)
        file.write_text(original + "\n", encoding="utf-8")
        fix, binary = build("main_fixed")
        repaired = compare(binary, 0)
        return dict(python_source=source.strip(), translate_out=translated, blood_code=original,
                    build_ok=ok, initial_cmp=initial,
                    buggy_line="return (v_x * v_x)  ->  return (v_x + v_x)",
                    build_bug=bug, mismatch_out=mismatch, build_fix=fix, repaired_cmp=repaired)


def capture_vm():
    """Compile and execute generated pure functions in Blood's VM when native tools are absent."""
    import re
    with TemporaryDirectory(prefix="vm-film-", dir=ROOT / ".lab") as tmp:
        root=Path(tmp)
        source="def square(x: int) -> int:\n    return x * x\n\nprint(square(int(input())))"
        (root/"square.py").write_text(source, encoding="utf-8")
        translation=run([*CLI,"translate","square.py","port","--app"],root)
        package=root/"port/port"
        generated=(package/"port.blood").read_text(encoding="utf-8")
        match=re.search(r"pub fn port_square\([^}]+}",generated)
        if not match: raise RuntimeError("Generated square function not found")
        original=match.group()
        mutant=original.replace("v_x * v_x","v_x + v_x")
        if original==mutant: raise RuntimeError("Mutation did not apply")
        def test_function(body,inputs,expect):
            assertions=[]
            for value in inputs:
                expected=subprocess.check_output([sys.executable,str(root/"square.py")],
                    input=str(value)+"\n",text=True).strip()
                assertions.append(f"assert(port_square({value}) == {int(expected)})")
            (package/"port.blood").write_text(generated.replace(original,body)+'\ntest "compare with Python" {\n' +
                "\n".join(assertions)+"\n}\n",encoding="utf-8")
            p=subprocess.run(["blood","test","--engine","vm"],cwd=package,capture_output=True,
                             text=True,encoding="utf-8",errors="replace",timeout=180)
            if p.returncode!=expect:
                raise RuntimeError(f"VM test exit {p.returncode}: {p.stdout} {p.stderr}")
            return (p.stdout+p.stderr).strip()
        checked=run(["blood","check"],package)
        initial=test_function(original,[0,1,3,-4],0)
        failure=test_function(mutant,[1],1)
        zero=test_function(mutant,[0],0)
        one=test_function(mutant,[1],1)
        repaired=test_function(original,[0,1,3,-4],0)
        return dict(source=source,translation=translation,generated=generated,check=checked,
                    initial_vm=initial,mutant=mutant,mismatch_vm=failure,
                    reduction_probes=[dict(input=0,result=zero),dict(input=1,result=one)],
                    repaired_vm=repaired,
                    limitation="VM tests compile and execute pure functions. Native build output in demo-capture.json is an earlier recorded session.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New evidence file")
    parser.add_argument("--vm", action="store_true", help="Use Blood VM for pure-function evidence")
    args = parser.parse_args()
    (ROOT/".lab").mkdir(exist_ok=True)
    result = capture_vm() if args.vm else capture()
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
        f.write("\n")
