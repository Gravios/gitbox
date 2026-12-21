#!/usr/bin/env python3
"""gitbox: apply the patches, mboxes and bundles in this folder to their projects, and push them.

The files are named by NAMING.md (<project>-<id>[-<last id>]-<what>.<kind>); projects.ini says
where each project's clone is and the order they are applied in.  For each project, in that order:

  1. its clone is checked: on its branch, nothing staged, no git am or rebase under way, not ahead
     of its remote (commits not pushed: `gitbox push` them first, or drop them);
  2. it is fast-forwarded to its remote branch (`git fetch`, `git merge --ff-only`);
  3. its files are applied in the order of their id: a .patch or .mbox with `git am`, a .bundle by
     fetching it and fast-forwarding (its commits keep their hashes).  A file whose commits are
     already on the branch (same patch-id, or the bundle's tip) is skipped;
  4. the project's `check` command, if it has one, runs;
  5. the branch is pushed, and the files go to applied/<date>/.

At the first failure (a patch that does not apply: `git am --abort` puts the clone back), gitbox
stops: the projects after it may depend on it (they pin cli-lexicon's commits).  The failed file
stays here.

    gitbox list                 the files here, their project and order; names that do not follow
                                NAMING.md, and why
    gitbox status               each project: its clone, its branch against the remote, its files
    gitbox apply [-n] [--no-push] [PROJECT ...]
                                apply (and push); -n: say what would happen, change nothing
    gitbox push [PROJECT ...]   push projects left ahead of their remote (after apply --no-push)
    gitbox help [verb]  |  gitbox version  |  -V

Exit status: 0 done, 1 a file did not apply or a push failed (gitbox stopped there), 2 a usage
error or a project that is not ready.  Python 3.9+, the standard library only.
"""
from __future__ import annotations

import argparse
import configparser
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

__version__ = "0.1.0"
HERE = Path(__file__).resolve().parent
KINDS = (".patch", ".mbox", ".bundle")
WHAT = r"[a-z0-9]+(?:-[a-z0-9]+)*"
LOG_DEPTH = 2000                # commits of the branch whose patch-ids say "already applied"


class Stop(Exception):
    """A project is not ready, or a step failed: (message, exit status)."""

    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status


# ── the projects ──────────────────────────────────────────────────────────────
@dataclass
class Project:
    key: str
    dir: Path
    url: str
    branch: str
    id_re: str
    aliases: list = field(default_factory=list)
    check: str = ""
    remote: str = "origin"


def load_projects(ini=None, root=None):
    """The projects of projects.ini, in its order."""
    ini = Path(ini or HERE / "projects.ini")
    cp = configparser.ConfigParser(interpolation=None)
    if not cp.read(ini, encoding="utf-8"):
        raise Stop(f"no {ini}", 2)
    top = cp["settings"] if cp.has_section("settings") else {}
    base = Path(root) if root else (ini.parent / top.get("root", "..")).resolve()
    remote = top.get("remote", "origin")
    out = []
    for key in cp.sections():
        if key == "settings":
            continue
        s = cp[key]
        out.append(Project(key=key, dir=base / s.get("dir", key), url=s.get("url", ""),
                           branch=s.get("branch", "main"), id_re=s.get("id", "[0-9]{4}"),
                           aliases=s.get("aliases", "").split(), check=s.get("check", ""),
                           remote=s.get("remote", remote)))
    return out


# ── the names ─────────────────────────────────────────────────────────────────
@dataclass
class Item:
    path: Path
    project: Project
    first: str
    last: str
    what: str
    kind: str
    alias: str = ""            # the old prefix the name used, if any


def parse(path, projects):
    """An Item, or the reason the name does not follow NAMING.md (a str)."""
    name = Path(path).name
    stem, kind = os.path.splitext(name)
    if kind not in KINDS:
        return f"not a {', '.join(KINDS)} file"
    prefixes = sorted(((w, p) for p in projects for w in [p.key, *p.aliases]), key=lambda x: -len(x[0]))
    for word, p in prefixes:
        if not stem.startswith(word + "-"):
            continue
        m = re.fullmatch(rf"({p.id_re})(?:-({p.id_re}))?-({WHAT})", stem[len(word) + 1:])
        if m:
            return Item(Path(path), p, m.group(1), m.group(2) or m.group(1), m.group(3), kind,
                        "" if word == p.key else word)
        rest = stem[len(word) + 1:]
        if not re.match(rf"({p.id_re})(-|$)", rest):
            return f"{p.key}'s id is {p.id_re}, here {rest.split('-')[0]!r}"
        return f"<what> after the id: lowercase words, digits and '-' ({rest!r})"
    if "_" in stem:
        return "'_' instead of '-'"
    keys = ", ".join(p.key for p in projects)
    return f"no project first: it starts with one of {keys}"


def files(box=HERE):
    return sorted(p for p in Path(box).iterdir() if p.is_file() and p.suffix in KINDS)


def items(projects, box=HERE):
    """(the items by project, in projects.ini's order and then by id; [(path, why)] not following)"""
    good, bad = {p.key: [] for p in projects}, []
    for f in files(box):
        it = parse(f, projects)
        if isinstance(it, str):
            bad.append((f, it))
        else:
            good[it.project.key].append(it)
    for v in good.values():
        v.sort(key=lambda i: (i.first, i.last, i.path.name))
    return good, bad


# ── git ───────────────────────────────────────────────────────────────────────
def git(repo, *args, check=True, input=None):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=input)
    if check and r.returncode:
        raise Stop(f"git {' '.join(args)} in {repo}: {(r.stderr or r.stdout).strip()}", 1)
    return r


def out(repo, *args):
    return git(repo, *args).stdout.strip()


def state(p: Project, fetch=True):
    """(ahead, behind) of the branch against the remote; Stop when the clone is not ready."""
    if not (p.dir / ".git").exists():
        raise Stop(f"{p.key}: no clone at {p.dir} (projects.ini: dir, [settings] root)", 2)
    gd = Path(out(p.dir, "rev-parse", "--absolute-git-dir"))
    if (gd / "rebase-apply").exists() or (gd / "rebase-merge").exists():
        raise Stop(f"{p.key}: a git am or rebase is under way in {p.dir}: finish or abort it", 2)
    branch = out(p.dir, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != p.branch:
        raise Stop(f"{p.key}: {p.dir} is on {branch}, not {p.branch}: git -C {p.dir} switch {p.branch}", 2)
    if git(p.dir, "diff", "--cached", "--quiet", check=False).returncode:
        raise Stop(f"{p.key}: changes staged in {p.dir}: commit or unstage them", 2)
    if fetch:
        git(p.dir, "fetch", "-q", p.remote, p.branch)
    up = f"{p.remote}/{p.branch}"
    ahead, behind = (int(x) for x in out(p.dir, "rev-list", "--left-right", "--count", f"HEAD...{up}").split())
    return ahead, behind


def patch_ids(repo, text):
    """{patch-id} of the patches in a diff or mbox text."""
    r = git(repo, "patch-id", "--stable", input=text)
    return {line.split()[0] for line in r.stdout.splitlines() if line.strip()}


def split_mbox(path):
    """The patches of a .patch or .mbox file, one text each."""
    text = Path(path).read_text(encoding="utf-8", errors="surrogateescape")
    parts = re.split(r"(?m)^(?=From [0-9a-f]{40} )", text)
    return [p for p in parts if p.strip()]


def applied(p: Project, it: Item, branch_ids, ref="HEAD"):
    """True: every commit of the file is on the branch (`ref`) already; False: none is; Stop: some are."""
    if it.kind == ".bundle":
        heads = out(p.dir, "bundle", "list-heads", str(it.path)).split()
        tip = heads[0] if heads else ""
        if not tip or git(p.dir, "cat-file", "-e", f"{tip}^{{commit}}", check=False).returncode:
            return False                                    # its commits are not in the clone yet
        return git(p.dir, "merge-base", "--is-ancestor", tip, ref, check=False).returncode == 0
    ids = [next(iter(patch_ids(p.dir, part)), None) for part in split_mbox(it.path)]
    on = [i in branch_ids for i in ids if i]
    if on and all(on):
        return True
    if any(on):
        raise Stop(f"{it.path.name}: {sum(on)} of its {len(on)} commits are on {p.branch} already, "
                   "the others not: apply the rest by hand", 1)
    return False


def branch_patch_ids(p: Project, ref="HEAD"):
    log = git(p.dir, "log", "-p", "--no-color", "--format=commit %H", f"-n{LOG_DEPTH}", ref).stdout
    return patch_ids(p.dir, log) if log else set()


def apply_one(p: Project, it: Item):
    if it.kind == ".bundle":
        git(p.dir, "bundle", "verify", "-q", str(it.path))
        git(p.dir, "fetch", "-q", str(it.path), f"{p.branch}:refs/gitbox/incoming")
        r = git(p.dir, "merge", "--ff-only", "-q", "refs/gitbox/incoming", check=False)
        git(p.dir, "update-ref", "-d", "refs/gitbox/incoming", check=False)
        if r.returncode:
            raise Stop(f"{it.path.name}: does not fast-forward {p.branch}: {r.stderr.strip()}", 1)
        return
    r = git(p.dir, "am", "-q", str(it.path), check=False)
    if r.returncode:
        git(p.dir, "am", "--abort", check=False)
        raise Stop(f"{it.path.name}: git am failed in {p.dir}, aborted (the clone is as it was):\n"
                   f"    {(r.stdout + r.stderr).strip().splitlines()[0] if (r.stdout + r.stderr).strip() else ''}", 1)


def archive(its, box=HERE, today=None):
    dest = Path(box) / "applied" / (today or dt.date.today().isoformat())
    dest.mkdir(parents=True, exist_ok=True)
    for it in its:
        target = dest / it.path.name
        if target.exists():
            target = dest / f"{it.path.stem}.{dt.datetime.now():%H%M%S}{it.path.suffix}"
        shutil.move(str(it.path), str(target))
    return dest


# ── the verbs ─────────────────────────────────────────────────────────────────
def say(msg=""):
    print(msg, flush=True)


def chosen(projects, names):
    if not names:
        return projects
    by = {w.lower(): p for p in projects for w in [p.key, *p.aliases, p.dir.name]}
    unknown = [n for n in names if n.lower() not in by]
    if unknown:
        raise Stop(f"no project {', '.join(unknown)}: one of {', '.join(p.key for p in projects)}", 2)
    want = {by[n.lower()].key for n in names}
    return [p for p in projects if p.key in want]


def cmd_list(a, projects):
    good, bad = items(projects, a.box)
    n = 0
    for p in projects:
        for it in good[p.key]:
            n += 1
            rng = it.first if it.first == it.last else f"{it.first}-{it.last}"
            note = f"   (old prefix {it.alias}: use {p.key})" if it.alias else ""
            say(f"{n:3d}  {p.key:12s} {rng:11s} {it.kind[1:]:6s} {it.path.name}{note}")
    for f, why in bad:
        say(f"  -  not applied: {f.name}: {why}")
    if not n and not bad:
        say(f"nothing here ({a.box})")
    return 0


def cmd_status(a, projects):
    good, bad = items(projects, a.box)
    for p in chosen(projects, a.project):
        try:
            ahead, behind = state(p, fetch=not a.no_fetch)
            line = f"{p.branch}, " + ("level with" if not (ahead or behind) else
                                      f"{ahead} ahead, {behind} behind") + f" {p.remote}/{p.branch}"
        except Stop as e:
            line = f"not ready: {e}"
        waiting = ", ".join(it.path.name for it in good[p.key]) or "no files"
        say(f"{p.key:12s} {p.dir}\n{'':12s} {line}\n{'':12s} {waiting}")
    for f, why in bad:
        say(f"not applied: {f.name}: {why}")
    return 0


def cmd_apply(a, projects):
    good, bad = items(projects, a.box)
    for f, why in bad:
        say(f"gitbox: not applied: {f.name}: {why}")
    todo = [p for p in chosen(projects, a.project) if good[p.key]]
    if not todo:
        say("gitbox: nothing to apply" + (f" for {', '.join(a.project)}" if a.project else ""))
        return 0
    for p in todo:
        ahead, behind = state(p, fetch=True)
        if ahead:
            raise Stop(f"{p.key}: {p.dir} has {ahead} commit(s) not on {p.remote}/{p.branch}: "
                       f"gitbox push {p.key}, or drop them, first", 2)
        if a.dry_run:
            say(f"{p.key}: would fast-forward {behind} commit(s)" if behind else f"{p.key}: level with {p.remote}")
        elif behind:
            git(p.dir, "merge", "--ff-only", "-q", f"{p.remote}/{p.branch}")
            say(f"{p.key}: fast-forwarded {behind} commit(s) from {p.remote}/{p.branch}")
        ref = f"{p.remote}/{p.branch}" if a.dry_run else "HEAD"     # a dry run does not fast-forward
        ids = branch_patch_ids(p, ref)
        done = []
        for it in good[p.key]:
            if applied(p, it, ids, ref):
                say(f"{p.key}: {it.path.name}: on {p.branch} already, skipped")
                done.append(it)
                continue
            if a.dry_run:
                say(f"{p.key}: would apply {it.path.name}")
                continue
            apply_one(p, it)
            say(f"{p.key}: applied {it.path.name}")
            done.append(it)
            ids = branch_patch_ids(p)
        if a.dry_run:
            say(f"{p.key}: would " + ("not push (--no-push)" if a.no_push else f"push to {p.remote}/{p.branch}"))
            continue
        if p.check:
            say(f"{p.key}: check: {p.check}")
            r = subprocess.run(p.check, shell=True, cwd=p.dir)
            if r.returncode:
                raise Stop(f"{p.key}: the check failed (exit {r.returncode}); the commits are applied, not "
                           f"pushed: gitbox push {p.key} once it passes", 1)
        ahead, _ = state(p, fetch=False)
        if ahead and not a.no_push:
            push(p)
        elif ahead:
            say(f"{p.key}: {ahead} commit(s) applied, not pushed (--no-push): gitbox push {p.key}")
        dest = archive(done, a.box)
        say(f"{p.key}: {len(done)} file(s) to {dest.relative_to(Path(a.box))}/")
    return 0


def push(p: Project):
    r = git(p.dir, "push", p.remote, f"HEAD:{p.branch}", check=False)
    if r.returncode:
        raise Stop(f"{p.key}: git push failed: {r.stderr.strip()}", 1)
    say(f"{p.key}: pushed to {p.remote}/{p.branch}")


def cmd_push(a, projects):
    pushed = 0
    for p in chosen(projects, a.project):
        ahead, behind = state(p, fetch=True)
        if behind:
            raise Stop(f"{p.key}: {behind} commit(s) on {p.remote}/{p.branch} that the clone has not: "
                       f"pull them first (git -C {p.dir} pull --rebase)", 2)
        if not ahead:
            continue
        if a.dry_run:
            say(f"{p.key}: would push {ahead} commit(s) to {p.remote}/{p.branch}")
            continue
        push(p)
        pushed += 1
    if not pushed and not a.dry_run:
        say("gitbox: nothing to push")
    return 0


def cmd_version(a, projects):
    say(f"gitbox {__version__} ({Path(__file__).resolve()})")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="gitbox", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-V", "--version", action="store_true", help="the version (= gitbox version)")
    ap.add_argument("--box", default=str(HERE), metavar="DIR",
                    help="the folder holding the files (default: gitbox's own)")
    ap.add_argument("--projects", default=None, metavar="INI", help="the project table (default: projects.ini)")
    ap.add_argument("--root", default=None, metavar="DIR",
                    help="the folder holding the clones (default: projects.ini's [settings] root)")
    sub = ap.add_subparsers(dest="cmd", metavar="<verb>")
    sub.add_parser("list", help="the files here, their project and order; names not following NAMING.md")
    p = sub.add_parser("status", help="each project: its clone, its branch against the remote, its files")
    p.add_argument("project", nargs="*", help="a project's key (default: all)")
    p.add_argument("--no-fetch", action="store_true", help="do not fetch the remotes first")
    p = sub.add_parser("apply", help="apply the files to their projects, then push")
    p.add_argument("project", nargs="*", help="only these projects (default: every one with files)")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would happen, change nothing")
    p.add_argument("--no-push", action="store_true", help="apply, but leave the pushing to `gitbox push`")
    p = sub.add_parser("push", help="push projects left ahead of their remote")
    p.add_argument("project", nargs="*", help="only these projects (default: all)")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would be pushed, push nothing")
    p = sub.add_parser("help", help="the verbs, or one verb's help")
    p.add_argument("topic", nargs="?", help="a verb")
    sub.add_parser("version", help="the version")
    return ap, sub


def main(argv=None):
    ap, sub = build_parser()
    a = ap.parse_args(argv)
    if a.version:
        a.cmd = "version"
    if a.cmd in (None, "help"):
        topic = getattr(a, "topic", None)
        if topic and topic not in sub.choices:
            print(f"gitbox: no verb {topic!r}: gitbox help", file=sys.stderr)
            return 2
        (sub.choices[topic] if topic else ap).print_help()
        return 0
    try:
        projects = load_projects(a.projects, a.root)
        return {"list": cmd_list, "status": cmd_status, "apply": cmd_apply, "push": cmd_push,
                "version": cmd_version}[a.cmd](a, projects)
    except Stop as e:
        print(f"gitbox: {e}", file=sys.stderr)
        return e.status


if __name__ == "__main__":
    sys.exit(main())
