"""`gb lexicon`: cli-lexicon, the submodule every project keeps in external/cli-lexicon.

    gb lexicon status [PROJECT ...]     each project's submodule commit and pins against cli-lexicon's
                                        newest commit (its remote branch)
    gb lexicon add PROJECT ...          add the submodule to a project that has none, pin it, commit, push
    gb lexicon update [PROJECT ...]     move the submodule (default: every project that has it) to
                                        cli-lexicon's newest commit (or --to COMMIT), pin it, commit, push

A pin is cli-lexicon's pip dependency pinned to that commit (pyproject.toml, requirements.lock...): the
submodule's own `cli-lexicon pin` writes it, so the pin is written by the cli-lexicon pinned.  A
project's `lexicon_after` command (projects.ini) runs next, e.g. `uv lock`.  The commit takes the
submodule and the files these steps changed, nothing else: edits not yet committed stay out of it, and
a file that had such edits and is changed by the steps stops it.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys

from .core import Project, Stop, git, out, push, state

SUB = "external/cli-lexicon"
PIN_FILES = ("pyproject.toml", "requirements.lock", "requirements.txt", "requirements-dev.txt",
             "environment.yml", "environment.yaml")
PIN = re.compile(r"cli-lexicon\s*@\s*git\+https://github\.com/Gravios/cli-lexicon(?:\.git)?(?:@([0-9a-f]{7,40}))?")


def lexicon_project(projects):
    for p in projects:
        if p.key == "cli-lexicon":
            return p
    raise Stop("projects.ini has no [cli-lexicon]", 2)


def source(lex: Project):
    """Where cli-lexicon is fetched from: projects.ini's url, else its clone's remote."""
    if lex.url:
        return lex.url
    r = git(lex.dir, "remote", "get-url", lex.remote, check=False)
    if r.returncode:
        raise Stop("[cli-lexicon] in projects.ini has no url, and no clone to ask", 2)
    return r.stdout.strip()


def tip(lex: Project):
    """The newest commit of cli-lexicon's branch on its remote."""
    r = subprocess.run(["git", "ls-remote", source(lex), f"refs/heads/{lex.branch}"],
                       capture_output=True, text=True)
    if r.returncode or not r.stdout.split():
        raise Stop(f"cli-lexicon: cannot read {lex.branch} of {source(lex)}: {r.stderr.strip()}", 1)
    return r.stdout.split()[0]


def recorded(p: Project):
    """The commit the project records for the submodule (None: no submodule)."""
    line = out(p.dir, "ls-files", "--stage", "--", SUB)
    return line.split()[1] if line and line.startswith("160000") else None


def checked_out(p: Project):
    if not (p.dir / SUB / ".git").exists():
        return None
    r = git(p.dir / SUB, "rev-parse", "HEAD", check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def pins(p: Project):
    """[(file, commit or None)] for each pin of cli-lexicon in the project's pin files."""
    found = []
    for name in PIN_FILES:
        f = p.dir / name
        if f.is_file():
            found += [(name, m.group(1)) for m in PIN.finditer(f.read_text(encoding="utf-8"))]
    return found


def version_at(p: Project):
    try:
        text = (p.dir / SUB / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return "?"
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "?"


def row(p: Project, newest):
    rec, found = recorded(p), pins(p)
    r = {"project": p.key, "submodule": rec, "checked_out": checked_out(p), "pins": [
        {"file": f, "commit": c} for f, c in found], "newest": newest}
    if rec is None:
        r["state"] = "no submodule"
    elif any(not (c and rec.startswith(c)) for _, c in found):
        r["state"] = "pins differ"
    elif rec != newest:
        r["state"] = "behind"
    else:
        r["state"] = "current"
    return r


def status(projects, chosen):
    lex = lexicon_project(projects)
    newest = tip(lex)
    return newest, [row(p, newest) for p in chosen if p.key != lex.key]


# ── changing a project ────────────────────────────────────────────────────────
def _dirty(p: Project):
    """{file: the hash of its content} for each tracked file with edits not committed (the submodule aside)."""
    names = [n for n in out(p.dir, "diff", "--name-only").splitlines() if n and n != SUB]
    hashes = out(p.dir, "hash-object", "--", *names).splitlines() if names else []
    return dict(zip(names, hashes))


def _ready(p: Project, say, dry_run):
    ahead, behind = state(p, fetch=True)
    if ahead:
        raise Stop(f"{p.key}: {p.dir} has {ahead} commit(s) not on {p.remote}/{p.branch}: gb push {p.key}, "
                   "or drop them, first", 2)
    if behind and not dry_run:
        git(p.dir, "merge", "--ff-only", "-q", f"{p.remote}/{p.branch}")
        say(f"{p.key}: fast-forwarded {behind} commit(s) from {p.remote}/{p.branch}")


def _checkout(p: Project, url, commit):
    sub = p.dir / SUB
    if not (sub / ".git").exists():
        git(p.dir, "submodule", "update", "-q", "--init", "--", SUB)
    if git(sub, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode:
        git(sub, "fetch", "-q", url)
        if git(sub, "cat-file", "-e", f"{commit}^{{commit}}", check=False).returncode:
            raise Stop(f"{p.key}: cli-lexicon has no commit {commit} at {url}", 1)
    git(sub, "checkout", "-q", "--detach", commit)


def _pin(p: Project, say):
    """The pinned cli-lexicon's own `cli-lexicon pin` writes the pins (run from the submodule)."""
    env = dict(os.environ, PYTHONPATH=str(p.dir / SUB / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    r = subprocess.run([sys.executable, "-m", "cli_lexicon", "pin", "--repo", str(p.dir)],
                       capture_output=True, text=True, env=env)
    if r.returncode:
        raise Stop(f"{p.key}: cli-lexicon pin failed (a cli-lexicon older than 0.7.0 has none): "
                   f"{(r.stderr or r.stdout).strip()}", 1)
    say(f"{p.key}: {r.stdout.strip().splitlines()[0]}" if r.stdout.strip() else f"{p.key}: pinned")


def _after(p: Project, say):
    if p.lexicon_after:
        say(f"{p.key}: {p.lexicon_after}")
        r = subprocess.run(p.lexicon_after, shell=True, cwd=p.dir)
        if r.returncode:
            raise Stop(f"{p.key}: `{p.lexicon_after}` failed (exit {r.returncode})", 1)


def _missing_tool(p: Project):
    """The program a project's lexicon_after names when it is not on PATH (else "")."""
    if not p.lexicon_after:
        return ""
    try:
        words = shlex.split(p.lexicon_after)
    except ValueError:
        return ""
    return words[0] if words and not shutil.which(words[0]) else ""


def _put_back(p: Project, before_dirty, rec, saved):
    """After a failed step everything goes back as it was: the files the update changed to their
    commit, a file with edits of yours to those edits (`saved`), the submodule to `rec`.  Left half
    done, the next run took the leftovers for edits of yours and committed without them."""
    now = _dirty(p)
    ours = [f for f in now if f not in before_dirty]
    if ours:
        git(p.dir, "checkout", "-q", "--", *ours, check=False)
    for f, data in saved.items():
        if now.get(f) != before_dirty.get(f):
            (p.dir / f).write_bytes(data)
            ours.append(f)
    sub = p.dir / SUB
    if (sub / ".git").exists():
        git(sub, "checkout", "-q", "--detach", rec, check=False)
    return ours


def _commit(p: Project, before_dirty, message):
    changed = _dirty(p)
    clash = sorted(f for f, h in changed.items() if f in before_dirty and before_dirty[f] != h)
    touched = sorted(f for f in changed if f not in before_dirty)
    if clash:
        raise Stop(f"{p.key}: {', '.join(clash)} had edits of yours and was changed by the update too: "
                   "nothing committed; commit or stash your edits, then run it again", 1)
    git(p.dir, "add", "--", SUB, ".gitmodules", *touched)
    git(p.dir, "commit", "-q", "-m", message)
    return touched


def update(projects, chosen, a, say):
    lex = lexicon_project(projects)
    url = source(lex)
    target = a.to or tip(lex)
    if a.to and len(a.to) < 40 and (lex.dir / ".git").exists():
        target = out(lex.dir, "rev-parse", f"{a.to}^{{commit}}")
    # A project's lexicon_after must be there before ANY project is changed: found missing halfway,
    # the projects before it were moved and pushed and the rest were not.
    for p in chosen:
        tool = _missing_tool(p) if p.key != lex.key and recorded(p) not in (None, target) else ""
        if tool:
            raise Stop(f"{p.key}: its lexicon_after, `{p.lexicon_after}`, needs {tool}, which is not on PATH; "
                       f"nothing changed: install {tool}, or name the other projects (gb lexicon update fk ns ...)", 2)
    done = 0
    for p in chosen:
        if p.key == lex.key:
            continue
        rec = recorded(p)
        if rec is None:
            if a.project:
                say(f"{p.key}: no submodule {SUB}: gb lexicon add {p.key}")
            continue
        if rec == target and all(c and rec.startswith(c) for _, c in pins(p)):
            say(f"{p.key}: at {target[:7]} already")
            continue
        _ready(p, say, a.dry_run)
        if a.dry_run:
            say(f"{p.key}: would move {SUB} from {rec[:7]} to {target[:7]}, pin, commit" +
                ("" if a.no_push else " and push"))
            continue
        before = _dirty(p)
        saved = {f: (p.dir / f).read_bytes() for f in before if (p.dir / f).is_file()}
        try:
            _checkout(p, url, target)
            _pin(p, say)
            _after(p, say)
            files = _commit(p, before, f"cli-lexicon {version_at(p)} ({target[:7]})\n\n"
                                       f"{SUB} and the pins move from {rec[:7]} to {target[:7]} (gb lexicon update).")
        except Stop as e:
            back = _put_back(p, before, rec, saved)
            raise Stop(f"{e}; nothing committed, {p.key} put back as it was ({SUB} at {rec[:7]}"
                       + (f", {', '.join(back)}" if back else "") + ")", e.status) from None
        say(f"{p.key}: committed cli-lexicon {version_at(p)} ({target[:7]}): {SUB}"
            + (f", {', '.join(files)}" if files else ""))
        if not a.no_push:
            push(p, say)
        done += 1
    if not done and not a.dry_run:
        say("gb: every project is at " + target[:7])
    return 0


def add(projects, chosen, a, say):
    lex = lexicon_project(projects)
    url = source(lex)
    target = a.to or tip(lex)
    for p in chosen:
        if p.key == lex.key:
            raise Stop("cli-lexicon is the lexicon itself: it has no submodule of itself", 2)
        if recorded(p):
            say(f"{p.key}: has {SUB} already: gb lexicon update {p.key}")
            continue
        _ready(p, say, a.dry_run)
        if a.dry_run:
            say(f"{p.key}: would add {SUB} at {target[:7]}, pin, commit" + ("" if a.no_push else " and push"))
            continue
        before = _dirty(p)
        git(p.dir, "submodule", "add", "-q", "-b", lex.branch, url, SUB)
        _checkout(p, url, target)
        if pins(p):
            _pin(p, say)
        else:
            say(f"{p.key}: no pip pin of cli-lexicon (pyproject.toml): if it installs cli-lexicon, add "
                f"`cli-lexicon @ git+https://github.com/Gravios/cli-lexicon.git` to its dependencies, "
                f"then gb lexicon update {p.key}")
        _after(p, say)
        _commit(p, before, f"cli-lexicon {version_at(p)} as a submodule ({SUB}, {target[:7]})\n\n"
                           "Added by gb lexicon add.")
        say(f"{p.key}: committed {SUB} at {target[:7]}")
        if not a.no_push:
            push(p, say)
    return 0
