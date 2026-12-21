"""gb keeps the shared command-line lexicon (cli-lexicon): `cli-lexicon check` on gb's parser finds
nothing; pyproject.toml pins cli-lexicon to the submodule's commit; tab completion (bash driven as the
shell drives it, zsh parsed, PowerShell's lookup); install completion -n; doctor --json.

    python3 tests/test_cli.py
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from gitbox.cli import build_parser, lexicon_module  # noqa: E402
from gitbox.cli import main as gb_main  # noqa: E402

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="gitbox-cfg-")   # never the real ~/.config
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"]
os.environ.pop("GITBOX_BOX", None)
fails = 0


def ok(cond, what):
    global fails
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    fails += not cond


def run(*argv):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = gb_main(list(argv))
    return rc, o.getvalue(), e.getvalue()


def main():
    try:
        lexicon_module()
    except Exception as e:  # noqa: BLE001
        print(f"SKIP: {e}")
        return
    from cli_lexicon import check, load, model
    from cli_lexicon import completion as lc

    print("the lexicon")
    decl = {"tool": "gb", "context": "none"}
    found = [f for f in check.check(model.from_argparse(build_parser(), ["gb"]), load(), decl)
             if f.level in ("error", "warn")]
    ok(not found, f"cli-lexicon check: nothing ({[(f.rule, f.spelling) for f in found]})")
    ap = build_parser()
    verbs = next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))
    verbs.choices.pop("doctor")
    found = check.check(model.from_argparse(ap, ["gb"]), load(), decl)
    ok(any(f.rule == "L1" and "doctor" in f.spelling for f in found), "control: without doctor, L1")

    env = dict(os.environ, PYTHONPATH=str(ROOT / "external" / "cli-lexicon" / "src"))
    if (ROOT / ".git").exists() and (ROOT / "external" / "cli-lexicon" / "src").is_dir():
        r = subprocess.run([sys.executable, "-m", "cli_lexicon", "pin", "--check", "--repo", str(ROOT)],
                           capture_output=True, text=True, env=env)
        ok(r.returncode == 0, f"pyproject.toml pins the submodule's commit ({(r.stdout + r.stderr).strip()})")
    else:
        print("  SKIP the pin check (git submodule update --init external/cli-lexicon)")

    print("tab completion")
    tmp = Path(tempfile.mkdtemp(prefix="gitbox-cli-"))
    try:
        box = tmp / "box"
        box.mkdir()
        (box / "projects.ini").write_text((ROOT / "projects.ini").read_text())
        for name in ("fk-0221-drift.patch", "ns-0467-0469-steps.mbox", "notes.txt"):
            (box / name).write_text("x\n")
        scripts = {}
        for shell in ("bash", "zsh", "powershell"):
            rc, out, err = run("--box", str(box), "--projects", str(box / "projects.ini"), "completion", shell)
            ok(rc == 0 and out, f"gb completion {shell} ({err.strip()})")
            scripts[shell] = tmp / f"gb.{shell}"
            scripts[shell].write_text(out)
        ok(lc.bash32_problems(scripts["bash"].read_text()) == [], "the bash script runs on bash 3.2")
        if shutil.which("zsh"):
            ok(subprocess.run(["zsh", "-n", str(scripts["zsh"])]).returncode == 0, "the zsh script parses")

        def tab(*words):
            drive = (f"source {scripts['bash']}\nCOMP_WORDS=(" + " ".join(f"'{w}'" for w in words) + ")\n"
                     "COMP_CWORD=$(( ${#COMP_WORDS[@]} - 1 )); COMPREPLY=(); _gb_complete\n"
                     "printf '%s\\n' \"${COMPREPLY[@]}\"\n")
            r = subprocess.run(["bash", "-c", drive], capture_output=True, text=True, cwd=tmp)
            return [w for w in r.stdout.split("\n") if w]
        got = tab("gb", "")
        ok({"apply", "push", "list", "info", "next", "status", "lexicon", "doctor", "completion", "install",
            "help", "version"} <= set(got), "the verbs")
        ok(sorted(tab("gb", "apply", "f")) == ["fk", "freedlc"], "a project")
        ok(tab("gb", "lexicon", "") == ["status", "add", "update"], "gb lexicon <tab>")
        ok(sorted(tab("gb", "lexicon", "update", "n")) == ["ns", "ns3sb"], "gb lexicon update <project>")
        ok(set(tab("gb", "info", "")) >= {"fk-0221-drift.patch", "ns-0467-0469-steps.mbox"}
           and "notes.txt" not in tab("gb", "info", "n"), "gb info: the files in the gitbox folder")
        ok(tab("gb", "help", "le") == ["lexicon"], "gb help <verb>")

        from gitbox import completion
        spec = completion.spec(build_parser(), [], box)
        values = lc._load_values(spec.values)
        ok(values("boxfiles", "fk", [], 0, {"_gb_box": str(box)}) == ["fk-0221-drift.patch"],
           "PowerShell: the box files, this file loaded alone")

        print("install completion -n, doctor --json")
        home = tmp / "home"
        home.mkdir()
        lines = completion.install(build_parser(), [], box, "bash", home=home, environ={"HOME": str(home)},
                                   platform="linux", dry_run=True)
        ok(lines and not any(home.iterdir()), "install completion -n: says what, writes nothing")
        rc, out, _ = run("--box", str(box), "--projects", str(box / "projects.ini"), "--root", str(tmp), "doctor", "--json")
        d = json.loads(out)
        ok(set(d) == {"head", "checks", "problems", "warnings"} and d["problems"] == 0 and rc == 0
           and any(c["what"] == "fk" and c["level"] == "warn" for c in d["checks"]),
           "doctor --json: a missing clone is a warning, not a problem")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
    print(f"test_cli: {'PASS' if not fails else 'FAIL'} ({fails} failed)")
    sys.exit(1 if fails else 0)
