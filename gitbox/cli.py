"""gb (gitbox): apply the patches, mboxes and bundles in the box to their projects, and push them.

The box is the folder holding them: `gb set box DIR` chooses it (saved in your own config, not in
the repository); else projects.ini's [settings] box (../gitbox, beside the clones).  $GITBOX_BOX and
--box override both.

The files are named by NAMING.md (<project>-<id>[-<last id>]-<what>.<kind>); projects.ini says
where each project's clone is and the order they are applied in.  For each project, in that order:

  1. its clone is checked: on its branch, nothing staged, no git am or rebase under way, not ahead
     of its remote (commits not pushed: `gb push` them first, or drop them);
  2. it is fast-forwarded to its remote branch (`git fetch`, `git merge --ff-only`);
  3. its files are applied in the order of their id: a .patch or .mbox with `git am`, a .bundle by
     fetching it and fast-forwarding (its commits keep their hashes).  A file whose commits are
     already on the branch (same patch-id, or the bundle's tip) is skipped;
  4. the project's `check` command, if it has one, runs;
  5. the branch is pushed, and the files go to applied/<date>/.

At the first failure (a patch that does not apply: `git am --abort` puts the clone back), gitbox
stops: the projects after it may depend on it (they pin cli-lexicon's commits).  The failed file
stays here.

    gb list                 the files here, their project and order; names that do not follow
                                NAMING.md, and why
    gb status               each project: its clone, its branch against the remote, its files
    gb apply [-n] [--no-push] [PROJECT ...]
                                apply (and push); -n: say what would happen, change nothing
    gb push [PROJECT ...]   push projects left ahead of their remote (after apply --no-push)
    gb set box [DIR]        the folder the patches are put in (no DIR: which it is, and why)
    gb register [DIR ...]   find each project's clone by its remote, whatever its folder is called
    gb help [verb]  |  gb version  |  -V

Exit status: 0 done, 1 a file did not apply or a push failed (gitbox stopped there), 2 a usage
error or a project that is not ready.  Python 3.9+, the standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from . import __version__
from . import lexicon as lx
from .core import (
    Item,
    Stop,
    applied,
    apply_one,
    archive,
    box_dir,
    branch_patch_ids,
    bundle_commits,
    clones,
    git,
    items,
    load_projects,
    mail_commits,
    match_clones,
    next_id,
    parse,
    push,
    read_clones,
    record,
    registered,
    root_dir,
    set_box,
    state,
    url_key,
    user_config,
)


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


def as_json(obj):
    print(json.dumps(obj, indent=1))
    return 0


def describe(it: Item, order=None):
    return {"file": str(it.path), "applies": True, "order": order, "project": it.project.key,
            "first": it.first, "last": it.last, "what": it.what, "kind": it.kind[1:],
            "old_prefix": it.alias or None}


def cmd_list(a, projects):
    good, bad = items(projects, a.box)
    if a.json:
        rows = [describe(it, i) for i, it in enumerate((it for p in projects for it in good[p.key]), 1)]
        return as_json(rows + [{"file": str(f), "applies": False, "why": why} for f, why in bad])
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
    rows = []
    for p in chosen(projects, a.project):
        row = {"project": p.key, "dir": str(p.dir), "dir_from": p.dir_from, "branch": p.branch,
               "remote": f"{p.remote}/{p.branch}",
               "ready": True, "problem": None, "ahead": None, "behind": None,
               "files": [it.path.name for it in good[p.key]]}
        try:
            row["ahead"], row["behind"] = state(p, fetch=not a.no_fetch)
        except Stop as e:
            row["ready"], row["problem"] = False, str(e)
        rows.append(row)
    if a.json:
        return as_json(rows)
    for r in rows:
        if r["ready"]:
            line = f"{r['branch']}, " + ("level with" if not (r["ahead"] or r["behind"]) else
                                         f"{r['ahead']} ahead, {r['behind']} behind") + f" {r['remote']}"
        else:
            line = f"not ready: {r['problem']}"
        say(f"{r['project']:12s} {r['dir']}\n{'':12s} {line}\n{'':12s} {', '.join(r['files']) or 'no files'}")
    for f, why in bad:
        say(f"not applied: {f.name}: {why}")
    return 0


def cmd_apply(a, projects):
    good, bad = items(projects, a.box)
    for f, why in bad:
        say(f"gb: not applied: {f.name}: {why}")
    todo = [p for p in chosen(projects, a.project) if good[p.key]]
    if not todo:
        say("gb: nothing to apply" + (f" for {', '.join(a.project)}" if a.project else ""))
        return 0
    for p in todo:
        ahead, behind = state(p, fetch=True)
        if ahead:
            raise Stop(f"{p.key}: {p.dir} has {ahead} commit(s) not on {p.remote}/{p.branch}: "
                       f"gb push {p.key}, or drop them, first", 2)
        if a.dry_run:
            say(f"{p.key}: would fast-forward {behind} commit(s)" if behind else f"{p.key}: level with {p.remote}")
        elif behind:
            git(p.dir, "merge", "--ff-only", "-q", f"{p.remote}/{p.branch}")
            say(f"{p.key}: fast-forwarded {behind} commit(s) from {p.remote}/{p.branch}")
        ref = f"{p.remote}/{p.branch}" if a.dry_run else "HEAD"     # a dry run does not fast-forward
        ids = branch_patch_ids(p, ref)
        done, would = [], 0
        for it in good[p.key]:
            if applied(p, it, ids, ref):
                say(f"{p.key}: {it.path.name}: on {p.branch} already, skipped")
                done.append(it)
                continue
            if a.dry_run:
                say(f"{p.key}: would apply {it.path.name}")
                would += 1
                continue
            apply_one(p, it)
            say(f"{p.key}: applied {it.path.name}")
            done.append(it)
            ids = branch_patch_ids(p)
        if a.dry_run:
            if not would:
                say(f"{p.key}: nothing to apply: its files would go to applied/")
            else:
                say(f"{p.key}: would " + ("not push (--no-push)" if a.no_push else f"push to {p.remote}/{p.branch}"))
            continue
        if p.check:
            say(f"{p.key}: check: {p.check}")
            r = subprocess.run(p.check, shell=True, cwd=p.dir)
            if r.returncode:
                raise Stop(f"{p.key}: the check failed (exit {r.returncode}); the commits are applied, not "
                           f"pushed: gb push {p.key} once it passes", 1)
        ahead, _ = state(p, fetch=False)
        if ahead and not a.no_push:
            push(p, say)
        elif ahead:
            say(f"{p.key}: {ahead} commit(s) applied, not pushed (--no-push): gb push {p.key}")
        dest = archive(done, a.box)
        say(f"{p.key}: {len(done)} file(s) to {dest.relative_to(Path(a.box))}/")
    return 0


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
        push(p, say)
        pushed += 1
    if not pushed and not a.dry_run:
        say("gb: nothing to push")
    return 0


def cmd_info(a, projects):
    """One file: its project, ids and kind, the commits it holds, whether they are on the branch."""
    f = Path(a.file)
    if not f.exists() and (Path(a.box) / a.file).exists():
        f = Path(a.box) / a.file
    if not f.is_file():
        raise Stop(f"no file {a.file} (here or in {a.box})", 2)
    it = parse(f.resolve(), projects)
    if isinstance(it, str):
        raise Stop(f"{f.name} does not follow NAMING.md: {it}", 1)
    d = describe(it)
    p = it.project
    try:
        d["commits"] = bundle_commits(p, it.path) if it.kind == ".bundle" else mail_commits(it.path)
    except Stop as e:
        d["commits"], d["problem"] = [], str(e)
    try:
        state(p, fetch=False)
        ref = f"{p.remote}/{p.branch}"
        d["on_branch"] = applied(p, it, branch_patch_ids(p, ref), ref)
    except Stop as e:
        d["on_branch"], d["problem"] = None, d.get("problem") or str(e)
    if a.json:
        return as_json(d)
    rng = it.first if it.first == it.last else f"{it.first} to {it.last}"
    say(f"{it.path.name}\n  project  {p.key} ({p.dir})\n  id       {rng}\n  kind     {it.kind[1:]}")
    if it.alias:
        say(f"  name     old prefix {it.alias}: {p.key}-... is the standard")
    for i, c in enumerate(d["commits"], 1):
        say(f"  {i:2d}. {c['subject']}  ({c['author']})")
    state_line = {True: f"on {p.remote}/{p.branch} already: gb apply skips it",
                  False: f"not on {p.remote}/{p.branch}: gb apply applies it", None: "unknown"}[d["on_branch"]]
    say(f"  state    {state_line}")
    if d.get("problem"):
        say(f"  note     {d['problem']}")
    return 0


def cmd_next(a, projects):
    """The next id of each project (one past the highest seen), and a file name to fill in."""
    rows = [{"project": p.key, "next": next_id(p, a.box)} for p in chosen(projects, a.project)]
    if a.json:
        return as_json(rows)
    for r in rows:
        say(f"{r['project']:12s} {r['next']:7s} {r['project']}-{r['next']}-<what>.patch")
    return 0


def cmd_lexicon(a, projects):
    """gb lexicon status | add | update: the cli-lexicon submodule of every project."""
    chosen_ = chosen(projects, a.project)
    if a.lexicon_cmd == "status":
        newest, rows = lx.status(projects, chosen_)
        if a.json:
            return as_json(rows)
        say(f"cli-lexicon's newest commit: {newest[:7]}")
        for r in rows:
            pin = ", ".join(f"{x['file']} {(x['commit'] or 'unpinned')[:7]}" for x in r["pins"]) or "no pin"
            sub = r["submodule"][:7] if r["submodule"] else "-"
            hint = {"behind": "   gb lexicon update", "no submodule": "   gb lexicon add",
                    "pins differ": "   gb lexicon update (or cli-lexicon pin)"}.get(r["state"], "")
            say(f"{r['project']:12s} {r['state']:12s} submodule {sub:7s}  {pin}{hint}")
        return 0
    if a.lexicon_cmd == "add":
        return lx.add(projects, chosen_, a, say)
    return lx.update(projects, chosen_, a, say)


def lexicon_module():
    """cli-lexicon: the installed one, else the submodule's (external/cli-lexicon, run from the clone)."""
    try:
        import cli_lexicon
    except ImportError:
        sub = Path(__file__).resolve().parent.parent / "external" / "cli-lexicon" / "src"
        if not (sub / "cli_lexicon").is_dir():
            raise Stop("cli-lexicon is not installed (pip install -e gitbox), and external/cli-lexicon is not "
                       "checked out (git submodule update --init external/cli-lexicon)", 2) from None
        sys.path.insert(0, str(sub))
        import cli_lexicon
    return cli_lexicon


def cmd_doctor(a, projects):
    """The machine (Python, git, cli-lexicon), the gitbox folder, each project's clone, tab completion;
    exit 1 when gb cannot work (no git, no projects.ini, a folder it cannot write)."""
    lexicon_module()
    import cli_lexicon
    from cli_lexicon import completion as lc
    from cli_lexicon.report import Report
    head = f"gitbox {__version__} ({a.box})"
    r = Report(as_json=a.json)
    if not a.json:
        say(head)
    r("ok" if sys.version_info >= (3, 9) else "fail", f"python {platform.python_version()}", sys.executable)
    g = subprocess.run(["git", "--version"], capture_output=True, text=True)
    r("ok" if g.returncode == 0 else "fail", "git", g.stdout.strip() or "not found")
    r("ok", f"cli-lexicon {cli_lexicon.__version__}", str(Path(cli_lexicon.__file__).parent))
    box = Path(a.box)
    if not box.is_dir():
        r("fail", "box", f"no folder {box} for the patches (from {a.box_from}): mkdir it, or gb set box DIR")
        good, bad = {p.key: [] for p in projects}, []
    else:
        r("ok" if os.access(box, os.W_OK) else "fail", "box", f"{box} (from {a.box_from})"
          + ("" if os.access(box, os.W_OK) else ": not writable"))
        good, bad = items(projects, a.box)
    for p in projects:
        if not (p.dir / ".git").exists():
            r("warn", p.key, f"no clone at {p.dir}" + (f" (registered: {p.lost}, gone)" if p.lost else "")
              + f": gb register finds it, whatever its folder is called; or clone {p.url or 'it'} there")
            continue
        branch = git(p.dir, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        remote = git(p.dir, "remote", "get-url", p.remote, check=False).stdout.strip()
        if p.url and url_key(remote) != url_key(p.url):
            r("warn", p.key, f"{p.remote} is {remote or 'missing'}, projects.ini says {p.url}")
        elif branch != p.branch:
            r("warn", p.key, f"{p.dir} is on {branch}, gb applies to {p.branch}")
        else:
            waiting = len(good[p.key])
            r("ok", p.key, f"{p.dir}" + (f", {waiting} file(s) waiting" if waiting else ""))
    for f, why in bad:
        r("warn", f.name, f"not applied: {why} (NAMING.md)")
    found = [lc.targets("gb", sh) for sh in lc.SHELLS if lc.targets("gb", sh).is_file()]
    if not found:
        r("warn", "tab completion", "not installed: gb install completion")
    for path in found:
        st = lc.stamp(path)
        made = st[1] if st else None
        r("ok" if made == __version__ else "warn", "tab completion",
          str(path) + ("" if made == __version__ else f" was made by gitbox {made or '?'}: gb install completion"))
    return r.finish(head)


def cmd_completion(a, projects):
    lexicon_module()
    from .completion import script
    sys.stdout.write(script(build_parser(), projects, a.box, a.shell))
    return 0


def cmd_install(a, projects):
    lexicon_module()
    from .completion import install
    try:
        lines = install(build_parser(), projects, a.box, a.install_shell, dry_run=a.dry_run)
    except (ValueError, OSError) as e:
        raise Stop(str(e), 2) from None
    for line in lines:
        say(line)
    return 0


def cmd_version(a, projects):
    v = {"tool": "gb", "package": "gitbox", "version": __version__, "python": platform.python_version(),
         "box": a.box, "box_from": a.box_from, "package_dir": str(Path(__file__).resolve().parent)}
    if a.json:
        return as_json(v)
    say(f"gitbox {__version__} ({v['package_dir']})\n  box     {a.box}  (from {a.box_from})\n"
        f"  python  {v['python']}")
    return 0


def find_missing(a, projects):
    """A project whose clone is not where projects.ini says and that gb register has not recorded: look
    for it under the clones' folder once (by its remote) and record it when there is exactly one.
    Said on stderr, so that --json output stays JSON."""
    missing = [p for p in projects if p.url and not (p.dir / ".git").exists() and not p.lost]
    if not missing:
        return
    root = root_dir(a.projects, a.root)
    if not root.is_dir():
        return
    found = match_clones(missing, clones([root]))
    new = {}
    for p in missing:
        if len(found[p.key]) == 1:
            d, r = found[p.key][0]
            new[p.key] = (d, r, p.url)
            p.dir, p.dir_from, p.remote = d, "gb register", r
            print(f"gb: {p.key} is the clone in {d} (found by its remote, recorded; gb register to review)",
                  file=sys.stderr)
        elif found[p.key]:
            print(f"gb: {p.key}: several clones under {root}: gb register says which", file=sys.stderr)
    if new:
        record(new)


def cmd_register(a, projects):
    """gb register [DIR...] [--depth N] [-n] [--forget PROJECT...]: find the projects' clones by their
    remotes and record where each is (your config); a clone named by its own path wins."""
    if a.forget:
        keys = [p.key for p in chosen(projects, a.forget)]
        path = record({}, forget=keys, dry_run=a.dry_run)
        say(f"{'would forget' if a.dry_run else 'forgot'} {', '.join(keys)} in {path}")
        return 0
    no_url = [p.key for p in projects if not p.url]
    folders = [Path(d).expanduser().resolve() for d in a.dirs] or [root_dir(a.projects, a.root)]
    for f in folders:
        if not f.is_dir():
            raise Stop(f"no folder {f}", 2)
    named = {f for f in folders if (f / ".git").exists()}          # a clone given by its own path
    seen = read_clones(clones(folders, a.depth))
    found = match_clones(projects, seen)
    if a.verbose:
        say(f"looked in {', '.join(map(str, folders))}, {a.depth} level(s) down: {len(seen)} clone(s)")
        for d, rem, why in seen:
            say(f"  {d}")
            for name, urls in rem.items():
                say(f"      {name}  {'  '.join(dict.fromkeys(urls))}")
            if why:
                say(f"      git: {why}")
            elif not rem:
                say("      (no remote)")
    before = registered()
    new, rows, bad = {}, [], 0
    for p in projects:
        cands = found[p.key]
        pick = [c for c in cands if c[0] in named] or cands
        if len(pick) > 1:
            known = [c for c in pick if before.get(p.key, (None,))[0] == c[0]] or [c for c in pick if c[0] == p.dir]
            pick = known[:1] if known else pick
        if not cands:
            where = (f"kept {p.dir} ({p.dir_from})" if (p.dir / ".git").exists() else "no clone found")
            rows.append((p.key, "-", where if p.url else "projects.ini gives no url to look for"))
            continue
        if len(pick) > 1:
            rows.append((p.key, "?", "several clones: " + ", ".join(str(c) for c, _ in pick)
                         + f"; choose one: gb register {pick[0][0]}"))
            bad += 1
            continue
        d, r = pick[0]
        same = before.get(p.key, (None, ""))[0] == d
        new[p.key] = (d, r, p.url)
        via = f"  (remote {r})" if r != "origin" else ""
        others = [str(c) for c, _ in cands if c != d]
        why = "" if not others else ("  (the one recorded before" if before.get(p.key, (None,))[0] == d
                                      else "  (projects.ini's dir" if d == p.dir else "  (the one named") \
            + "; also: " + ", ".join(others) + ")"
        rows.append((p.key, "=" if same else "+", f"{d}{via}{why}"))
    path = record(new, dry_run=a.dry_run)
    w = max(len(k) for k, _, _ in rows)
    for k, mark, text in rows:
        say(f"  {mark} {k:<{w}}  {text}")
    changed = sum(1 for _, m, _ in rows if m == "+")
    say(f"{'would record' if a.dry_run else 'recorded'} {len(new)} clone(s), {changed} new or moved, in {path}"
        + ("" if not no_url else f"; no url in projects.ini: {', '.join(no_url)}"))
    refused = [(d, why) for d, _, why in seen if why]
    if refused:
        say(f"git could not read {len(refused)} clone(s), e.g. {refused[0][0]}: {refused[0][1]}")
        if any("dubious ownership" in w or "safe.directory" in w for _, w in refused):
            say("  they belong to another user: git config --global --add safe.directory <clone> (or '*')")
    if not new and seen and not a.verbose:
        say(f"{len(seen)} clone(s) seen, none with a project's url: gb register -n -v shows their remotes")
    return 1 if bad else 0


def cmd_set(a, projects):
    """gb set box [DIR] [--reset] [-n]: the folder the patches are put in, saved in your own config."""
    cfg = user_config()
    if a.reset:
        set_box(None, cfg, dry_run=a.dry_run)
        now, came = box_dir(a.projects, None)
        say(f"{'would remove' if a.dry_run else 'removed'} gb set box from {cfg}; the box: {now} (from {came})")
        return 0
    if not a.dir:
        say(f"{a.box}  (from {a.box_from})")
        return 0
    folder = Path(a.dir).expanduser().resolve()
    if folder.exists() and not folder.is_dir():
        raise Stop(f"{folder} is a file, not a folder", 2)
    if a.dry_run:
        say(f"would set the box to {folder} in {cfg}" + ("" if folder.is_dir() else ", and make the folder"))
        return 0
    made = not folder.is_dir()
    folder.mkdir(parents=True, exist_ok=True)
    set_box(folder, cfg)
    say(f"the box: {folder}" + (" (made)" if made else "") + f"; saved in {cfg}")
    env = os.environ.get("GITBOX_BOX")
    if env:
        say(f"note: $GITBOX_BOX ({env}) is set, and wins over this until you unset it")
    say("tab completion lists the old box's files until you run gb install completion again")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="gb", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-V", "--version", action="store_true", help="the version (= gb version)")
    ap.add_argument("--box", default=None, metavar="DIR",
                    help="the folder holding the files (default: $GITBOX_BOX, else projects.ini's [settings] box)")
    ap.add_argument("--projects", default=None, metavar="INI", help="the project table (default: projects.ini)")
    ap.add_argument("--root", default=None, metavar="DIR",
                    help="the folder holding the clones (default: projects.ini's [settings] root)")
    sub = ap.add_subparsers(dest="cmd", metavar="<verb>")
    p = sub.add_parser("list", help="the files here, their project and order; names not following NAMING.md")
    p.add_argument("--json", action="store_true", help="a JSON list on stdout")
    p = sub.add_parser("info", help="one file: its project and id, the commits it holds, whether they are applied")
    p.add_argument("file", help="a file in the box (its name) or anywhere (its path)")
    p.add_argument("--json", action="store_true", help="as JSON on stdout")
    p = sub.add_parser("next", help="the next id of a project (one past the highest seen)")
    p.add_argument("project", nargs="*", help="a project's key (default: all)")
    p.add_argument("--json", action="store_true", help="a JSON list on stdout")
    p = sub.add_parser("status", help="each project: its clone, its branch against the remote, its files")
    p.add_argument("project", nargs="*", help="a project's key (default: all)")
    p.add_argument("--no-fetch", action="store_true", help="do not fetch the remotes first")
    p.add_argument("--json", action="store_true", help="a JSON list on stdout")
    p = sub.add_parser("apply", help="apply the files to their projects, then push")
    p.add_argument("project", nargs="*", help="only these projects (default: every one with files)")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would happen, change nothing")
    p.add_argument("--no-push", action="store_true", help="apply, but leave the pushing to `gb push`")
    p = sub.add_parser("push", help="push projects left ahead of their remote")
    p.add_argument("project", nargs="*", help="only these projects (default: all)")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would be pushed, push nothing")
    lp = sub.add_parser("lexicon", help="cli-lexicon, the submodule external/cli-lexicon of every project: "
                                        "status, add, update")
    lsub = lp.add_subparsers(dest="lexicon_cmd", metavar="<what>", required=True)
    p = lsub.add_parser("status", help="each project's submodule and pins against cli-lexicon's newest commit")
    p.add_argument("project", nargs="*", help="a project's key (default: all)")
    p.add_argument("--json", action="store_true", help="a JSON list on stdout")
    for name, help_ in (("add", "add the submodule to a project, pin it, commit, push"),
                        ("update", "move the submodule to cli-lexicon's newest commit, pin it, commit, push")):
        p = lsub.add_parser(name, help=help_)
        p.add_argument("project", nargs="+" if name == "add" else "*",
                       help="a project's key" + ("" if name == "add" else " (default: every one with the submodule)"))
        p.add_argument("--to", metavar="COMMIT", help="this commit of cli-lexicon instead of its newest")
        p.add_argument("-n", "--dry-run", action="store_true", help="say what would happen, change nothing")
        p.add_argument("--no-push", action="store_true", help="commit, but leave the pushing to `gb push`")
    p = sub.add_parser("doctor", help="Python, git, cli-lexicon, the box, each project's clone, "
                                      "tab completion (exit 1 when gb cannot work)")
    p.add_argument("--json", action="store_true", help="the checks as JSON on stdout")
    p = sub.add_parser("completion", help="tab completion for bash, zsh or PowerShell: print the script "
                                          "(gb install completion sets it up)")
    p.add_argument("shell", choices=("bash", "zsh", "powershell"), help="the shell")
    p = sub.add_parser("install", help="install completion: tab completion for your shell")
    p.add_argument("what", choices=("completion",), help="what to install")
    p.add_argument("--shell", dest="install_shell", choices=("bash", "zsh", "powershell"), default=None,
                   help="the shell to set up (default: your login shell, from $SHELL; PowerShell on Windows)")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would be written, write nothing")
    p = sub.add_parser("set", help="set box [DIR]: the folder the patches are put in, saved in your own config "
                                   "(no DIR: which it is, and why; --reset: back to projects.ini's)")
    p.add_argument("what", choices=("box",), help="the setting")
    p.add_argument("dir", nargs="?", default=None, metavar="DIR", help="the folder (made if missing)")
    p.add_argument("--reset", action="store_true", help="remove the setting: projects.ini's box again")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would be set, change nothing")
    p = sub.add_parser("register", help="find each project's clone by its remote (whatever its folder is called) "
                                        "under the clones' folder or DIR..., and record where it is (your config)")
    p.add_argument("dirs", nargs="*", metavar="DIR", help="folders to look in, or a clone itself (default: the "
                                                         "folder holding the clones, projects.ini's root)")
    p.add_argument("--depth", type=int, default=2, help="how many folders down to look (default 2)")
    p.add_argument("--forget", nargs="+", metavar="PROJECT", default=None,
                   help="drop these projects' records: projects.ini's dir again")
    p.add_argument("-n", "--dry-run", action="store_true", help="say what would be recorded, record nothing")
    p.add_argument("-v", "--verbose", action="store_true", help="every clone seen, with its remotes")
    p = sub.add_parser("help", help="the verbs, or one verb's help")
    p.add_argument("topic", nargs="?", help="a verb")
    p = sub.add_parser("version", help="the version, the box (and where it came from), Python's")
    p.add_argument("--json", action="store_true", help="as JSON on stdout")
    return ap


def _verbs(ap):
    """The parser's sub-parsers (argparse keeps no public list of them)."""
    return next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))


def _safe_streams():
    """A character the console cannot show (a Windows pipe is cp1252) or a byte that is not
    UTF-8 in a commit message is written as \\uXXXX or \\xNN instead of stopping gb."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="backslashreplace")


def main(argv=None):
    _safe_streams()
    ap = build_parser()
    sub = _verbs(ap)
    a = ap.parse_args(argv)
    if a.version:
        a.cmd, a.json = "version", False
    if a.cmd in (None, "help"):
        topic = getattr(a, "topic", None)
        if topic and topic not in sub.choices:
            print(f"gb: no verb {topic!r}: gb help", file=sys.stderr)
            return 2
        (sub.choices[topic] if topic else ap).print_help()
        return 0
    try:
        box, a.box_from = box_dir(a.projects, a.box)
        a.box = str(box)
        projects = load_projects(a.projects, a.root)
        if a.cmd not in ("register", "set", "completion", "install", "version"):
            find_missing(a, projects)
        return {"list": cmd_list, "info": cmd_info, "next": cmd_next, "status": cmd_status, "apply": cmd_apply,
                "push": cmd_push, "lexicon": cmd_lexicon, "doctor": cmd_doctor, "completion": cmd_completion,
                "install": cmd_install, "version": cmd_version, "set": cmd_set,
                "register": cmd_register}[a.cmd](a, projects)
    except Stop as e:
        print(f"gb: {e}", file=sys.stderr)
        return e.status


if __name__ == "__main__":
    sys.exit(main())
