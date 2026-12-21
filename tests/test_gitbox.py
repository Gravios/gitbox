"""gitbox end to end, on throwaway repositories: bare "GitHub" remotes, the clones beside a box
folder, and patches, mboxes and a bundle made in an author's clones.

    python3 tests/test_gitbox.py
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
from gitbox import __version__  # noqa: E402
from gitbox.cli import main as gb_main  # noqa: E402

fails = 0
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
os.environ.update({k: ENV[k] for k in ENV if k.startswith("GIT_")})
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="gitbox-cfg-")   # never the real ~/.config
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"]
os.environ.pop("GITBOX_BOX", None)


def ok(cond, what):
    global fails
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    fails += not cond


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, name, text, msg):
    (Path(repo) / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-qm", msg)
    return git(repo, "rev-parse", "HEAD")


def run(box, ini, *argv):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = gb_main(["--box", str(box), "--projects", str(ini), *argv])
    return rc, o.getvalue(), e.getvalue()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="gitbox-test-"))
    try:
        remotes, root, author, box = tmp / "github", tmp / "code", tmp / "author", tmp / "code" / "gitbox"
        for d in (remotes, root, author, box):
            d.mkdir(parents=True)
        ini = box / "projects.ini"
        ini.write_text(f"""[settings]
root = {root}
[cli-lexicon]
dir = cli-lexicon
branch = main
id = [0-9]{{4}}
[fk]
dir = fiber-kit
branch = main
id = [0-9]{{4}}
aliases = fiber-kit
last = 0000
[mufasa]
dir = mufasa
branch = main
id = 122[a-z]{{2}}
""")
        heads = {}
        for name in ("cli-lexicon", "fiber-kit", "mufasa"):
            bare = remotes / f"{name}.git"
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
            a = author / name
            subprocess.run(["git", "clone", "-q", str(bare), str(a)], check=True, capture_output=True)
            git(a, "checkout", "-q", "-b", "main")
            commit(a, "README", "one\n", "start")
            git(a, "push", "-q", "origin", "main")
            subprocess.run(["git", "clone", "-q", str(bare), str(root / name)], check=True, capture_output=True)
            heads[name] = git(a, "rev-parse", "HEAD")

        # a history with bytes that are not UTF-8 (neurosuite-3 has such): gb reads past them
        a = author / "fiber-kit"
        (a / "latin1.txt").write_bytes(b"caf\xe9 \xe1\n")
        git(a, "add", "latin1.txt")
        git(a, "commit", "-qm", "latin-1 bytes")
        git(a, "push", "-q", "origin", "main")
        heads["fiber-kit"] = git(a, "rev-parse", "HEAD")
        # the author's changes, named by NAMING.md
        commit(a, "a.txt", "a\n", "fk: a")
        git(a, "format-patch", "-q", "-1", "-o", str(tmp))
        shutil.move(str(next(tmp.glob("0001-*.patch"))), box / "fk-0001-add-a.patch")
        base = git(a, "rev-parse", "HEAD")
        commit(a, "b.txt", "b\n", "fk: b")
        commit(a, "c.txt", "c\n", "fk: c")
        (box / "fk-0002-0003-b-and-c.mbox").write_text(git(a, "format-patch", "--stdout", f"{base}..HEAD") + "\n")
        commit(a, "d.txt", "d\n", "fk: d")
        (box / "fiber-kit-0004-add-d.patch").write_text(git(a, "format-patch", "--stdout", "-1") + "\n")
        a = author / "cli-lexicon"
        lex_tip = commit(a, "pin.py", "x\n", "lexicon: pin")
        git(a, "bundle", "create", "-q", str(box / "cli-lexicon-0001-pin.bundle"), "origin/main..main")
        a = author / "mufasa"
        commit(a, "m.txt", "m\n", "mufasa: m")
        (box / "mufasa-122aa-add-m.patch").write_text(git(a, "format-patch", "--stdout", "-1") + "\n")
        for bad in ("fk_0005_x.patch", "fk-5-x.patch", "fk-0006-Drift.patch", "patch-fk-0007.patch", "notes.txt"):
            (box / bad).write_text("x\n")

        print("list")
        rc, out, _ = run(box, ini, "list")
        lines = out.splitlines()
        order = [ln.split()[4] for ln in lines if ln[:3].strip().isdigit()]
        ok(order == ["cli-lexicon-0001-pin.bundle", "fk-0001-add-a.patch", "fk-0002-0003-b-and-c.mbox",
                     "fiber-kit-0004-add-d.patch", "mufasa-122aa-add-m.patch"],
           f"projects.ini's order, then the id: {order}")
        ok("(old prefix fiber-kit: use fk)" in out, "an old prefix is accepted, with a note")
        ok("fk_0005_x.patch: '_' instead of '-'" in out, "'_' is refused")
        ok("fk-5-x.patch: fk's id is [0-9]{4}" in out, "a short id is refused, with the pattern")
        ok("fk-0006-Drift.patch: <what> after the id" in out, "capitals in <what> are refused")
        ok("patch-fk-0007.patch: no project first" in out, "the project comes first")
        ok("notes.txt" not in out, "other files are not looked at")

        print("info, next, --json")
        rows = json.loads(run(box, ini, "list", "--json")[1])
        ok([r["order"] for r in rows if r["applies"]] == [1, 2, 3, 4, 5]
           and {r["file"].split("/")[-1] for r in rows if not r["applies"]} >= {"fk_0005_x.patch", "fk-5-x.patch"},
           "list --json: every file, in order, and those not applied with why")
        rc, out, _ = run(box, ini, "info", "fk-0002-0003-b-and-c.mbox", "--json")
        d = json.loads(out)
        ok(rc == 0 and [c["subject"] for c in d["commits"]] == ["fk: b", "fk: c"] and d["on_branch"] is False
           and (d["first"], d["last"]) == ("0002", "0003"), "info: the mbox's commits, not on the branch yet")
        rc, out, _ = run(box, ini, "info", str(box / "cli-lexicon-0001-pin.bundle"))
        ok(rc == 0 and "1. lexicon: pin" in out and "gb apply applies it" in out, "info: a bundle's commits, by path")
        ok(not git(root / "cli-lexicon", "for-each-ref", "refs/gitbox"), "info leaves no ref behind")
        # a subject and a name that are not ASCII: format-patch writes them as =?UTF-8?q?...?=, and a
        # console that is not UTF-8 (a Windows pipe is cp1252) cannot show them
        scratch = tmp / "scratch"
        subprocess.run(["git", "clone", "-q", str(author / "fiber-kit"), str(scratch)], check=True, capture_output=True)
        (scratch / "u.txt").write_text("u\n")
        git(scratch, "add", "u.txt")
        git(scratch, "-c", "user.name=J\u00fcrgen", "commit", "-qm", "fk: caf\u00e9 \u2192 \u00b5m",
            "--author", "J\u00fcrgen <j@j>")
        upatch = tmp / "fk-0009-utf8.patch"
        upatch.write_text(git(scratch, "format-patch", "--stdout", "-1") + "\n", encoding="utf-8")
        ok("=?UTF-8?" in upatch.read_text(encoding="utf-8"), "control: the patch's headers are RFC 2047 encoded")
        rc, out, _ = run(box, ini, "info", str(upatch), "--json")
        c = json.loads(out)["commits"][0] if rc == 0 else {}
        ok(c.get("subject") == "fk: caf\u00e9 \u2192 \u00b5m" and c.get("author", "").startswith("J\u00fcrgen"),
           f"info: an encoded subject and name are decoded: {c}")
        pp = os.pathsep.join([str(HERE.parent), str(HERE.parent / "external" / "cli-lexicon" / "src"),
                              os.environ.get("PYTHONPATH", "")])
        r = subprocess.run([sys.executable, "-m", "gitbox", "--box", str(box), "--projects", str(ini), "info", str(upatch)],
                           capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": pp})
        ok(r.returncode == 0 and b"caf\xe9 \\u2192 \xb5m" in r.stdout,
           f"info on a cp1252 console: what it cannot show is escaped, gb goes on (exit {r.returncode})")
        rc, _, err = run(box, ini, "info", "fk_0005_x.patch")
        ok(rc == 1 and "does not follow NAMING.md" in err, "info on a badly named file: exit 1, why")
        rc, out, _ = run(box, ini, "next", "--json")
        ok(json.loads(out) == [{"project": "cli-lexicon", "next": "0002"}, {"project": "fk", "next": "0005"},
                               {"project": "mufasa", "next": "122ab"}], "next: one past the highest id seen")
        rows = json.loads(run(box, ini, "status", "--json", "--no-fetch")[1])
        ok([(r["project"], r["ready"], r["ahead"], len(r["files"])) for r in rows] ==
           [("cli-lexicon", True, 0, 1), ("fk", True, 0, 3), ("mufasa", True, 0, 1)], "status --json")

        print("apply -n")
        rc, out, _ = run(box, ini, "apply", "-n")
        ok(rc == 0 and "fk: would apply fk-0002-0003-b-and-c.mbox" in out and "would push" in out, "a plan")
        ok(git(remotes / "fiber-kit.git", "rev-parse", "main") == heads["fiber-kit"]
           and (box / "fk-0001-add-a.patch").exists(), "-n changes nothing")

        print("a clone that is not ready stops it, before anything is applied")
        git(root / "fiber-kit", "checkout", "-q", "-b", "other")
        rc, _, err = run(box, ini, "apply", "fk")
        ok(rc == 2 and "fiber-kit is on other, not main" in err, "on another branch: exit 2, says how")
        git(root / "fiber-kit", "checkout", "-q", "main")

        print("apply")
        (root / "mufasa" / "README").write_text("my own edit, not committed\n")      # as in a real clone
        rc, out, err = run(box, ini, "apply")
        ok(rc == 0, f"exit 0 ({err.strip()})")
        ok(out.index("cli-lexicon: applied") < out.index("fk: applied") < out.index("mufasa: applied"),
           "cli-lexicon first, then fk, then mufasa")
        ok(git(remotes / "cli-lexicon.git", "rev-parse", "main") == lex_tip,
           "the bundle's commit is on the remote with its hash")
        ok(git(remotes / "fiber-kit.git", "log", "--format=%s", "-4", "main").splitlines() ==
           ["fk: d", "fk: c", "fk: b", "fk: a"], "fk's four commits pushed, in order")
        ok(git(remotes / "mufasa.git", "log", "--format=%s", "-1", "main") == "mufasa: m", "mufasa pushed")
        ok((root / "mufasa" / "README").read_text() == "my own edit, not committed\n",
           "an uncommitted edit of a file the patch does not touch stays as it was")
        archived = sorted(p.name for p in (box / "applied").rglob("*") if p.is_file())
        ok(len(archived) == 5 and not list(box.glob("fk-0001*")), "the applied files moved to applied/<date>/")

        print("a file already applied is skipped")
        shutil.copy(next((box / "applied").rglob("fk-0001-add-a.patch")), box / "fk-0001-add-a.patch")
        rc, out, _ = run(box, ini, "apply", "fk")
        ok(rc == 0 and "fk-0001-add-a.patch: on main already, skipped" in out
           and not (box / "fk-0001-add-a.patch").exists(), "skipped and archived")

        print("a patch that does not apply stops everything after it")
        a = author / "cli-lexicon"
        git(a, "fetch", "-q")
        git(a, "reset", "-q", "--hard", "origin/main")
        commit(a, "README", "two\n", "lexicon: conflicting")
        (box / "cli-lexicon-0002-conflict.patch").write_text(git(a, "format-patch", "--stdout", "-1") + "\n")
        commit(root / "cli-lexicon", "README", "local\n", "someone else's change")
        git(root / "cli-lexicon", "push", "-q", "origin", "main")
        a = author / "fiber-kit"
        commit(a, "e.txt", "e\n", "fk: e")
        (box / "fk-0005-add-e.patch").write_text(git(a, "format-patch", "--stdout", "-1") + "\n")
        before = git(root / "cli-lexicon", "rev-parse", "HEAD")
        rc, out, err = run(box, ini, "apply")
        ok(rc == 1 and "cli-lexicon-0002-conflict.patch: git am failed" in err,
           f"exit 1, which file ({err.strip()[:80]})")
        gd = Path(git(root / "cli-lexicon", "rev-parse", "--absolute-git-dir"))
        ok(git(root / "cli-lexicon", "rev-parse", "HEAD") == before and not (gd / "rebase-apply").exists(),
           "the clone is back where it was, no am under way")
        ok((box / "cli-lexicon-0002-conflict.patch").exists() and (box / "fk-0005-add-e.patch").exists()
           and "fk: e" not in git(remotes / "fiber-kit.git", "log", "--format=%s", "main"),
           "the failed file stays; fk, after it, untouched")
        (box / "cli-lexicon-0002-conflict.patch").unlink()

        print("--no-push, then push; a clone ahead stops apply")
        rc, out, _ = run(box, ini, "apply", "--no-push", "fk")
        ok(rc == 0 and "not pushed (--no-push)" in out
           and "fk: e" not in git(remotes / "fiber-kit.git", "log", "--format=%s", "main"), "applied, not pushed")
        commit(author / "fiber-kit", "f.txt", "f\n", "fk: f")
        (box / "fk-0006-add-f.patch").write_text(git(author / "fiber-kit", "format-patch", "--stdout", "-1") + "\n")
        rc, _, err = run(box, ini, "apply", "fk")
        ok(rc == 2 and "1 commit(s) not on origin/main: gb push fk" in err, "ahead: exit 2, says gb push")
        rc, out, _ = run(box, ini, "push")
        log = git(remotes / "fiber-kit.git", "log", "--format=%s", "main")
        ok(rc == 0 and "fk: pushed" in out and "fk: e" in log, "gitbox push pushes it")

        print("a failing check stops the push")
        ini.write_text(ini.read_text().replace("aliases = fiber-kit",
                                               "aliases = fiber-kit\ncheck = test -e nothing-here"))
        rc, _, err = run(box, ini, "apply", "fk")
        log = git(remotes / "fiber-kit.git", "log", "--format=%s", "main")
        ok(rc == 1 and "the check failed" in err and "fk: f" not in log, "exit 1, applied but not pushed")
        ini.write_text(ini.read_text().replace("check = test -e nothing-here", "check = test -e f.txt"))
        rc, out, _ = run(box, ini, "push", "fk")
        ok(rc == 0 and "fk: f" in git(remotes / "fiber-kit.git", "log", "--format=%s", "main"), "pushed once it passes")

        ok(run(box, ini, "next", "fk")[1].split()[:2] == ["fk", "0007"], "next counts the applied files too")

        print("the box: gb set box, $GITBOX_BOX, --box, projects.ini")
        cfgdir = tmp / "config"
        os.environ["XDG_CONFIG_HOME"] = str(cfgdir)          # not the real ~/.config
        os.environ.pop("GITBOX_BOX", None)

        def gb(*argv):
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                rc = gb_main(["--projects", str(ini), *argv])
            return rc, o.getvalue(), e.getvalue()

        rc, out, _ = gb("set", "box")
        ok(rc == 0 and out.startswith(str(box)) and "the gitbox clone" in out,
           f"no setting anywhere: the gitbox clone, and it says so ({out.strip()})")
        ini.write_text(ini.read_text().replace("[settings]\n", "[settings]\nbox = ../patches\n", 1))
        rc, out, err = gb("list")
        ok(rc == 2 and "no folder" in err and "gb set box" in err, "projects.ini's box missing: exit 2, says how")
        mine = tmp / "my patches"
        rc, out, _ = gb("set", "box", str(mine), "-n")
        ok(rc == 0 and "would set" in out and not mine.exists() and not cfgdir.exists(), "-n: nothing made or written")
        rc, out, _ = gb("set", "box", str(mine))
        ok(rc == 0 and mine.is_dir() and (cfgdir / "gitbox" / "config.ini").is_file() and "(made)" in out,
           "gb set box DIR: the folder made, the setting in your config")
        ok(git(root / "fiber-kit", "status", "--porcelain") == "" and "box =" not in ini.read_text().split("[cli-lexicon]")[0].replace("box = ../patches", ""),
           "no repository changed")
        shutil.copy(next((box / "applied").rglob("fk-0001-add-a.patch")), mine / "fk-0009-x.patch")
        rc, out, _ = gb("list")
        ok(rc == 0 and "fk-0009-x.patch" in out and "fk-0002" not in out, "gb list reads the box set")
        rc, out, _ = gb("version")
        ok(str(mine) in out and "gb set box" in out, "gb version names the box and where it came from")
        os.environ["GITBOX_BOX"] = str(box)
        ok(gb("set", "box")[1].startswith(str(box)) and "$GITBOX_BOX" in gb("set", "box")[1], "$GITBOX_BOX wins over it")
        del os.environ["GITBOX_BOX"]
        ok(gb("--box", str(box), "set", "box")[1].startswith(str(box)), "--box wins over both")
        rc, out, _ = gb("set", "box", "--reset")
        ok(rc == 0 and "projects.ini" in out and str(root / "patches") in out, "--reset: projects.ini's box again")
        (tmp / "afile").write_text("x")
        ok(gb("set", "box", str(tmp / "afile"))[0] == 2, "a file, not a folder: exit 2")
        from gitbox.core import user_config
        ok(user_config({"APPDATA": "C:/Users/j/AppData/Roaming"}, "win32") == Path("C:/Users/j/AppData/Roaming/gitbox/config.ini")
           and user_config({"XDG_CONFIG_HOME": "/x"}, "darwin") == Path("/x/gitbox/config.ini"),
           "the config: %APPDATA% on Windows, $XDG_CONFIG_HOME elsewhere")
        ini.write_text(ini.read_text().replace("box = ../patches\n", "", 1))

        print("gb register: the clones by their remotes, whatever their folders are called")
        from gitbox.core import url_key
        ok(len({url_key(u) for u in ("https://github.com/Gravios/fiber-kit.git", "git@github.com:Gravios/fiber-kit.git",
                                     "ssh://git@github.com/Gravios/fiber-kit", "https://github.com/gravios/fiber-kit/")}) == 1,
           "one repository in its https, git@ and ssh forms")
        reg_ini = tmp / "reg.ini"
        reg_ini.write_text(f"""[settings]
root = {root}
[cli-lexicon]
dir = cli-lexicon
url = {remotes / 'cli-lexicon.git'}
[fk]
dir = fiber-kit
url = {remotes / 'fiber-kit.git'}
[mufasa]
dir = mufasa
url = {remotes / 'mufasa.git'}
""")
        reg_text = reg_ini.read_text()

        def rg(*argv):
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                rc = gb_main(["--box", str(box), "--projects", str(reg_ini), *argv])
            return rc, o.getvalue(), e.getvalue()

        (root / "work").mkdir()
        shutil.move(str(root / "fiber-kit"), str(root / "work" / "fk-clone"))     # another name, one level down
        git(root / "work" / "fk-clone", "remote", "rename", "origin", "github")
        subprocess.run(["git", "clone", "-q", str(remotes / "fiber-kit.git"), str(root / "other" / "fk-two")],
                       check=True, capture_output=True)
        nested = root / "cli-lexicon" / "external" / "sub"                       # a clone inside a clone
        subprocess.run(["git", "clone", "-q", str(remotes / "fiber-kit.git"), str(nested)], check=True, capture_output=True)
        rc, out, err = rg("status", "fk", "--json")
        ok(rc == 2 or '"ready": false' in out, "before: fk's clone is not where projects.ini says")
        rc, out, _ = rg("register", "-n")
        ok(not (cfgdir / "gitbox" / "config.ini").exists() or "[project" not in (cfgdir / "gitbox" / "config.ini").read_text(),
           "-n: nothing recorded")
        rc, out, _ = rg("register")
        ok(rc == 1 and "several clones" in out and "fk-clone" in out and "fk-two" in out and str(nested) not in out,
           "two clones of fk: both named, none chosen, exit 1; the clone inside a clone is not one")
        ok("= cli-lexicon" in out.replace("+ cli-lexicon", "= cli-lexicon") and "mufasa" in out, "the others found")
        rc, out, _ = rg("register", str(root / "work" / "fk-clone"))
        ok(rc == 0 and "fk-clone" in out and "remote github" in out, "a clone named by its path wins; its remote is github")
        rc, out, _ = rg("status", "fk", "--json")
        row = json.loads(out)[0] if rc == 0 else {}
        ok(row.get("ready") and row.get("dir", "").endswith("fk-clone") and row.get("dir_from") == "gb register"
           and row.get("remote") == "github/main", f"fk works from its clone, whatever the folder: {row}")
        ok(reg_ini.read_text() == reg_text, "projects.ini unchanged: the record is in your config")
        other_ini = tmp / "other.ini"
        other_ini.write_text(f"[settings]\nroot = {root}\n[fk]\ndir = fiber-kit\nurl = https://example.org/x/fk.git\n")
        o = io.StringIO()
        with redirect_stdout(o):
            gb_main(["--box", str(box), "--projects", str(other_ini), "status", "fk", "--json", "--no-fetch"])
        ok(json.loads(o.getvalue())[0]["dir"] == str(root / "fiber-kit"),
           "another projects.ini's fk (another url) keeps its own dir")
        rc, out, _ = rg("register", "--forget", "fk")
        ok(rc == 0 and "forgot fk" in out and rg("status", "fk", "--json", "--no-fetch")[1].count("fk-clone") == 0,
           "--forget: projects.ini's dir again")
        shutil.rmtree(root / "other")
        shutil.move(str(root / "work" / "fk-clone"), str(root / "fiber-kit"))
        git(root / "fiber-kit", "remote", "rename", "github", "origin")
        shutil.move(str(root / "fiber-kit"), str(root / "fk renamed"))
        rc, out, err = rg("status", "fk", "--json", "--no-fetch")
        row = json.loads(out)[0] if rc == 0 else {}
        ok(row.get("dir") == str(root / "fk renamed") and "found by its remote" in err,
           "a clone moved and not recorded: gb finds it by itself, says so on stderr, --json stays JSON")
        ok("fk renamed" in (cfgdir / "gitbox" / "config.ini").read_text(), "and records it")
        rg("register", "--forget", "fk")
        shutil.move(str(root / "fk renamed"), str(root / "fiber-kit"))

        # the forms a remote is written in, linked folders, a submodule's checkout, a folder that is a repository
        ok(len({url_key(u) for u in ("https://graboski:tok@github.com/Gravios/fiber-kit.git",
                                     "github-lab:Gravios/fiber-kit", "ssh://git@github.com:22/Gravios/fiber-kit.git",
                                     "https://github.com/Gravios/fiber-kit")}) == 1,
           "a user name or token, an ssh host alias, a port: the same repository")
        side = tmp / "elsewhere"
        side.mkdir()
        shutil.move(str(root / "mufasa"), str(side / "muf"))
        os.symlink(side / "muf", root / "mufasa-link")                       # the clone reached through a link
        git(side / "muf", "remote", "set-url", "origin", "https://graboski:tok@github.com/Gravios/mufasa.git")
        reg_ini.write_text(reg_text.replace(f"url = {remotes / 'mufasa.git'}", "url = https://github.com/Gravios/mufasa.git"))
        sub = root / "cli-lexicon" / "external" / "sub"                       # made a submodule's checkout
        shutil.rmtree(sub / ".git")
        (sub / ".git").write_text("gitdir: ../../.git/modules/external/sub\n")
        rc, out, _ = rg("register", "-n", "-v")
        ok("mufasa-link" in out.split("would record")[0] or str(side / "muf") in out, "a clone through a linked folder is seen")
        ok(any(ln.split()[:2] == ["+", "mufasa"] for ln in out.splitlines()), f"and matched though its address has a token: {out}")
        ok(str(sub) not in out, "a submodule's checkout is not a clone of its own")
        ok("github.com/Gravios/mufasa" in out and "origin" in out, "-v: every clone seen, with its remotes")
        subprocess.run(["git", "init", "-q", str(root)], check=True)                # the clones' folder a repository
        rc, out, _ = rg("register", "-n")
        ok(any(ln.split()[:2] in (["+", "cli-lexicon"], ["=", "cli-lexicon"]) for ln in out.splitlines()),
           "a clones' folder that is itself a repository is still looked into")
        shutil.rmtree(root / ".git")
        os.remove(root / "mufasa-link")
        shutil.move(str(side / "muf"), str(root / "mufasa"))
        git(root / "mufasa", "remote", "set-url", "origin", str(remotes / "mufasa.git"))
        reg_ini.write_text(reg_text)

        print("help, version, usage errors")
        ok(run(box, ini, "version")[1].startswith(f"gitbox {__version__}"), "version")
        ok(run(box, ini, "help", "nope")[0] == 2, "help on an unknown verb: exit 2")
        ok(run(box, ini, "apply", "nope")[0] == 2, "an unknown project: exit 2")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
    print(f"test_gitbox: {'PASS' if not fails else 'FAIL'} ({fails} failed)")
    sys.exit(1 if fails else 0)
