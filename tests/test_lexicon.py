"""`gb lexicon status | add | update` end to end, on throwaway repositories: a cli-lexicon remote holding
the real cli-lexicon (its `pin` writes the pins), and two projects, one with a pip pin and one without.

    python3 tests/test_lexicon.py [path to a cli-lexicon clone, default: ../cli-lexicon]
"""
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
sys.path.insert(0, str(HERE.parent))
from gitbox.cli import main as gb_main  # noqa: E402

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="gitbox-cfg-")   # never the real ~/.config
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"]
os.environ.pop("GITBOX_BOX", None)
fails = 0
os.environ.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   # submodules from local paths: allowed for this test only
                   "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow", "GIT_CONFIG_VALUE_0": "always"})


def ok(cond, what):
    global fails
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    fails += not cond


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def run(box, ini, *argv):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = gb_main(["--box", str(box), "--projects", str(ini), *argv])
    return rc, o.getvalue(), e.getvalue()


def lexicon_source():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent / "cli-lexicon"
    if not (src / "src" / "cli_lexicon" / "pin.py").is_file():
        sub = HERE.parent / "external" / "cli-lexicon"
        src = sub if (sub / "src" / "cli_lexicon" / "pin.py").is_file() else None
    return src


def main():
    src = lexicon_source()
    if src is None:
        print("SKIP: no cli-lexicon 0.7.0+ at ../cli-lexicon or external/cli-lexicon (pass its path)")
        return
    tmp = Path(tempfile.mkdtemp(prefix="gitbox-lexicon-"))
    try:
        remotes, root, work = tmp / "github", tmp / "code", tmp / "work"
        for d in (remotes, root, work):
            d.mkdir()
        box = root / "gitbox"
        box.mkdir()
        bares = {}
        for name in ("cli-lexicon", "fiber-kit", "mufasa"):
            bares[name] = remotes / f"{name}.git"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bares[name])], check=True)
        # cli-lexicon: the real one, two commits
        lw = work / "cli-lexicon"
        subprocess.run(["git", "clone", "-q", str(bares["cli-lexicon"]), str(lw)], check=True, capture_output=True)
        git(lw, "checkout", "-q", "-b", "main")
        for part in ("src", "pyproject.toml"):
            (shutil.copytree if (src / part).is_dir() else shutil.copy)(src / part, lw / part)
        git(lw, "add", ".")
        git(lw, "commit", "-qm", "cli-lexicon")
        git(lw, "push", "-q", "origin", "main")
        first = git(lw, "rev-parse", "HEAD")
        # the projects: fk pins cli-lexicon (unpinned yet), mufasa does not
        for name, files in (("fiber-kit", {"pyproject.toml": 'dependencies = [\n    "cli-lexicon @ git+https://github.com/'
                                           'Gravios/cli-lexicon.git",\n]\n', "uv.lock": "lock 1\n", "README": "fk\n"}),
                            ("mufasa", {"README": "m\n"})):
            w = work / name
            subprocess.run(["git", "clone", "-q", str(bares[name]), str(w)], check=True, capture_output=True)
            git(w, "checkout", "-q", "-b", "main")
            for f, text in files.items():
                (w / f).write_text(text)
            git(w, "add", ".")
            git(w, "commit", "-qm", "start")
            git(w, "push", "-q", "origin", "main")
            subprocess.run(["git", "clone", "-q", str(bares[name]), str(root / name)], check=True, capture_output=True)
        ini = box / "projects.ini"
        ini.write_text(f"""[settings]
root = {root}
[cli-lexicon]
dir = cli-lexicon
url = {bares['cli-lexicon']}
id = [0-9]{{4}}
[fk]
dir = fiber-kit
id = [0-9]{{4}}
lexicon_after = echo "lock again" >> uv.lock
[mufasa]
dir = mufasa
id = 122[a-z]{{2}}
""")
        fk = root / "fiber-kit"
        (fk / "README").write_text("my own edit\n")                     # not committed: stays out

        print("status: no submodule yet")
        rc, out, _ = run(box, ini, "lexicon", "status", "--json")
        rows = json.loads(out)
        ok(rc == 0 and [(r["project"], r["state"]) for r in rows] == [("fk", "no submodule"), ("mufasa", "no submodule")]
           and all(r["newest"] == first for r in rows), "both without, cli-lexicon's newest commit read")

        print("add")
        rc, out, _ = run(box, ini, "lexicon", "add", "-n", "fk")
        ok(rc == 0 and "would add external/cli-lexicon" in out and not (fk / ".gitmodules").exists(), "-n changes nothing")
        rc, out, err = run(box, ini, "lexicon", "add", "fk", "mufasa")
        ok(rc == 0, f"exit 0 ({err.strip()[:120]})")
        fk_remote = bares["fiber-kit"]
        ok(git(fk_remote, "ls-tree", "main", "external/cli-lexicon").split()[2] == first, "fk: the submodule at the tip, pushed")
        ok(f"cli-lexicon.git@{first}" in git(fk_remote, "show", "main:pyproject.toml"), "fk: the pin written by cli-lexicon pin")
        ok("lock again" in git(fk_remote, "show", "main:uv.lock"), "fk: lexicon_after ran, its change committed")
        ok((fk / "README").read_text() == "my own edit\n" and "my own edit" not in git(fk_remote, "show", "main:README"),
           "fk: an edit of yours stays out of the commit")
        ok("no pip pin of cli-lexicon" in out and git(bares["mufasa"], "ls-tree", "main", "external/cli-lexicon"),
           "mufasa: no pin to write, says how to add one; the submodule committed")
        ok(json.loads(run(box, ini, "lexicon", "status", "--json")[1])[0]["state"] == "current", "status: current")

        print("update")
        (lw / "NEW").write_text("x\n")
        git(lw, "add", "NEW")
        git(lw, "commit", "-qm", "newer")
        git(lw, "push", "-q", "origin", "main")
        second = git(lw, "rev-parse", "HEAD")
        rows = json.loads(run(box, ini, "lexicon", "status", "--json")[1])
        ok([r["state"] for r in rows] == ["behind", "behind"], "status: both behind")
        rc, out, _ = run(box, ini, "lexicon", "update", "-n")
        ok(rc == 0 and out.count("would move external/cli-lexicon") == 2
           and git(fk_remote, "ls-tree", "main", "external/cli-lexicon").split()[2] == first, "-n changes nothing")
        rc, out, err = run(box, ini, "lexicon", "update")
        ok(rc == 0 and git(fk_remote, "ls-tree", "main", "external/cli-lexicon").split()[2] == second
           and git(bares["mufasa"], "ls-tree", "main", "external/cli-lexicon").split()[2] == second,
           f"both moved to the newest commit and pushed ({err.strip()[:100]})")
        ok(f"cli-lexicon.git@{second}" in git(fk_remote, "show", "main:pyproject.toml"), "fk: pinned to it")
        msg = git(fk_remote, "log", "-1", "--format=%B", "main")
        ok(msg.startswith("cli-lexicon 0.") and f"({second[:7]})" in msg, f"the commit says which ({msg.splitlines()[0]})")
        rc, out, _ = run(box, ini, "lexicon", "update")
        ok(rc == 0 and "at " + second[:7] in out, "again: nothing to do")
        rc, out, _ = run(box, ini, "lexicon", "update", "--to", first, "fk")
        ok(rc == 0 and git(fk_remote, "ls-tree", "main", "external/cli-lexicon").split()[2] == first,
           "--to: a chosen commit")

        print("an edit of yours in a file the update changes stops it")
        (fk / "pyproject.toml").write_text((fk / "pyproject.toml").read_text() + "# mine\n")
        head = git(fk, "rev-parse", "HEAD")
        rc, _, err = run(box, ini, "lexicon", "update", "fk")
        ok(rc == 1 and "pyproject.toml had edits of yours" in err and git(fk, "rev-parse", "HEAD") == head,
           "exit 1, nothing committed")
        sub_at = git(fk / "external" / "cli-lexicon", "rev-parse", "HEAD")
        ok((fk / "pyproject.toml").read_text().endswith("# mine\n") and f"@{first}" in (fk / "pyproject.toml").read_text()
           and sub_at == first and "put back" in err, "and put back: your edit as it was, the old pin, the submodule")
        git(fk, "checkout", "-q", "--", "pyproject.toml")

        print("a lexicon_after that fails, or is not there")
        clean = git(fk, "status", "--porcelain")
        ini.write_text(ini.read_text().replace('lexicon_after = echo "lock again" >> uv.lock',
                                               "lexicon_after = sh -c 'echo half >> uv.lock; exit 3'"))
        rc, _, err = run(box, ini, "lexicon", "update", "fk")
        ok(rc == 1 and "exit 3" in err and "put back" in err and git(fk, "rev-parse", "HEAD") == head
           and git(fk, "status", "--porcelain") == clean
           and git(fk / "external" / "cli-lexicon", "rev-parse", "HEAD") == first,
           "it fails: nothing committed, the clone as it was (uv.lock, the pin, the submodule)")
        ini.write_text(ini.read_text().replace("lexicon_after = sh -c 'echo half >> uv.lock; exit 3'",
                                               "lexicon_after = no-such-tool-gb lock"))
        (lw / "NEWER").write_text("y\n")                                  # a third commit: both behind it
        git(lw, "add", "NEWER")
        git(lw, "commit", "-qm", "newer still")
        git(lw, "push", "-q", "origin", "main")
        mu_before = git(bares["mufasa"], "rev-parse", "main")
        txt = ini.read_text()
        mu = txt[txt.index("[mufasa]"):]
        ini.write_text(txt.replace(mu, "").replace("[fk]", mu.rstrip("\n") + "\n[fk]", 1))   # mufasa before fk
        rc, _, err = run(box, ini, "lexicon", "update")
        ok(rc == 2 and "no-such-tool-gb" in err and "nothing changed" in err and git(fk, "rev-parse", "HEAD") == head
           and git(bares["mufasa"], "rev-parse", "main") == mu_before,
           "not on PATH: refused before any project, also those before it, is changed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
    print(f"test_lexicon: {'PASS' if not fails else 'FAIL'} ({fails} failed)")
    sys.exit(1 if fails else 0)
