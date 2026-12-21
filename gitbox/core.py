"""gitbox's core: the projects (projects.ini), the names (NAMING.md), git, applying one file."""
from __future__ import annotations

import configparser
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from pathlib import Path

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
    last: str = ""             # the last id used when projects.ini was written (a floor for `gb next`)
    lexicon_after: str = ""    # run after `gb lexicon update` pins a new cli-lexicon (e.g. uv lock)
    dir_from: str = "projects.ini"   # or "gb register": where `dir` came from
    lost: str = ""             # a registered clone that is no longer there


def root_dir(ini=None, root=None):
    """The folder holding the clones: --root, else projects.ini's [settings] root (relative to it)."""
    if root:
        return Path(root).expanduser().resolve()
    ini = Path(ini or home() / "projects.ini")
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(ini, encoding="utf-8")
    return (ini.parent / cp.get("settings", "root", fallback="..")).resolve()


def load_projects(ini=None, root=None, config=None):
    """The projects of projects.ini, in its order; a clone recorded by `gb register` (your config)
    takes the place of projects.ini's dir, and its remote if it was found through another one."""
    ini = Path(ini or home() / "projects.ini")
    cp = configparser.ConfigParser(interpolation=None)
    if not cp.read(ini, encoding="utf-8"):
        raise Stop(f"no {ini}", 2)
    top = cp["settings"] if cp.has_section("settings") else {}
    base = root_dir(ini, root)
    remote = top.get("remote", "origin")
    out = []
    for key in cp.sections():
        if key == "settings":
            continue
        s = cp[key]
        out.append(Project(key=key, dir=base / s.get("dir", key), url=s.get("url", ""),
                           branch=s.get("branch", "main"), id_re=s.get("id", "[0-9]{4}"),
                           aliases=s.get("aliases", "").split(), check=s.get("check", ""),
                           remote=s.get("remote", remote), last=s.get("last", ""),
                           lexicon_after=s.get("lexicon_after", "")))
    reg = registered(config)
    for p in out:
        if p.key in reg and p.url and url_key(reg[p.key][2]) == url_key(p.url):   # this project, not a namesake
            d, r, _ = reg[p.key]
            if (d / ".git").exists():
                p.dir, p.dir_from, p.remote = d, "gb register", r or p.remote
            else:
                p.lost = str(d)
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


def files(box):
    if not Path(box).is_dir():
        raise Stop(f"no folder {box} for the patches: make it (mkdir), or choose another with "
                   "gb set box DIR", 2)
    return sorted(p for p in Path(box).iterdir() if p.is_file() and p.suffix in KINDS)


def items(projects, box):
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
    # surrogateescape: a history may hold bytes that are not UTF-8; they pass through unchanged
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, input=input,
                       encoding="utf-8", errors="surrogateescape")
    if check and r.returncode:
        raise Stop(f"git {' '.join(args)} in {repo}: {(r.stderr or r.stdout).strip()}", 1)
    return r


def out(repo, *args):
    return git(repo, *args).stdout.strip()


def state(p: Project, fetch=True):
    """(ahead, behind) of the branch against the remote; Stop when the clone is not ready."""
    if not (p.dir / ".git").exists():
        gone = f"; the clone gb register recorded, {p.lost}, is gone" if p.lost else ""
        raise Stop(f"{p.key}: no clone at {p.dir}{gone}: gb register finds the clones whatever their "
                   "folders are called", 2)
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
    """{patch-id} of the branch's last LOG_DEPTH commits: git log -p piped into git patch-id, as bytes."""
    log = subprocess.Popen(["git", "-C", str(p.dir), "log", "-p", "--no-color", "--format=commit %H",
                            f"-n{LOG_DEPTH}", ref], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    pid = subprocess.run(["git", "-C", str(p.dir), "patch-id", "--stable"], stdin=log.stdout,
                         capture_output=True)
    log.stdout.close()
    if log.wait() or pid.returncode:
        raise Stop(f"{p.key}: git log | git patch-id failed in {p.dir}", 1)
    return {line.split()[0] for line in pid.stdout.decode("ascii", "replace").splitlines() if line.strip()}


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


def archive(its, box, today=None):
    dest = Path(box) / "applied" / (today or dt.date.today().isoformat())
    dest.mkdir(parents=True, exist_ok=True)
    for it in its:
        target = dest / it.path.name
        if target.exists():
            target = dest / f"{it.path.stem}.{dt.datetime.now():%H%M%S}{it.path.suffix}"
        shutil.move(str(it.path), str(target))
    return dest




def user_config(environ=None, platform=None):
    """Your own gb settings (`gb set box`), outside every repository: %APPDATA%\\gitbox\\config.ini on
    Windows, else $XDG_CONFIG_HOME/gitbox/config.ini (~/.config/gitbox/config.ini)."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        base = Path(environ["APPDATA"]) if environ.get("APPDATA") else Path.home() / "AppData" / "Roaming"
    else:
        base = Path(environ["XDG_CONFIG_HOME"]) if environ.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / "gitbox" / "config.ini"


def _read_user(path):
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    return cp


def set_box(folder, path=None, dry_run=False):
    """Write `box = FOLDER` (absolute; None removes it) to your config; returns the config's path."""
    path = Path(path or user_config())
    cp = _read_user(path)
    if not cp.has_section("gb"):
        cp.add_section("gb")
    if folder is None:
        cp.remove_option("gb", "box")
    else:
        cp.set("gb", "box", str(folder))
    if not dry_run:
        _write_user(cp, path)
    return path


def _write_user(cp, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# gb's settings for you (gb set box DIR, gb register); not part of any repository\n")
        cp.write(fh)
    os.replace(tmp, path)


# ── where the clones are: gb register ─────────────────────────────────────────
def url_key(url):
    """owner/repo of a remote address, lower case: gravios/fiber-kit for https://github.com/Gravios/
    fiber-kit.git, git@github.com:Gravios/fiber-kit, ssh://git@github.com:22/Gravios/fiber-kit, an
    address with a user name or token in it (https://graboski@github.com/...), or an ssh host alias
    (github-lab:Gravios/fiber-kit); a local path: its last two folders."""
    u = url.strip().rstrip("/")
    u = u[:-4] if u.endswith(".git") else u
    if "://" in u:
        u = u.split("://", 1)[1]
        u = u.split("/", 1)[1] if "/" in u else ""               # host[:port] (and user@) go
    elif ":" in u.split("/", 1)[0] and not (len(u) > 1 and u[1] == ":"):   # scp form host:path, not C:\
        u = u.split(":", 1)[1]
    parts = [x for x in u.replace("\\", "/").split("/") if x]
    return "/".join(parts[-2:]).lower()


def remotes(d):
    """({remote name: [its addresses]}, git's complaint or "") of the clone at d: the address as
    written and as git uses it (url.<base>.insteadOf applied)."""
    r = git(d, "config", "--get-regexp", r"^remote\..*\.url$", check=False)
    if r.returncode not in (0, 1):                    # 1: no remote at all
        return {}, (r.stderr.strip().splitlines() or ["git failed"])[0]
    out = {}
    for line in r.stdout.splitlines():
        k, _, v = line.partition(" ")
        out.setdefault(k[len("remote."):-len(".url")], []).append(v.strip())
    for name in out:
        g = git(d, "remote", "get-url", "--all", name, check=False)
        out[name] += [x.strip() for x in g.stdout.splitlines() if x.strip() and x.strip() not in out[name]]
    return out, ""


def _submodule(d):
    """A submodule's checkout: its .git is a file pointing into another repository's .git/modules."""
    g = d / ".git"
    if not g.is_file():
        return False
    try:
        return "/modules/" in g.read_text(encoding="utf-8", errors="replace").replace("\\", "/")
    except OSError:
        return False


def clones(folders, depth=2):
    """The git clones in `folders` (one given that is itself a clone counts) and up to `depth` levels
    below them.  The folders given are always looked into, even when they are a repository themselves
    (~/software tracked by git); below them gb does not look inside a clone, nor at a submodule's
    checkout (not a project of its own), nor into hidden folders.  Linked folders are followed, each
    once."""
    found, seen = [], set()

    def walk(d, left, top):
        try:
            real = d.resolve()
        except OSError:
            return
        if real in seen:
            return
        seen.add(real)
        if (d / ".git").exists() and not _submodule(d):
            found.append(real)
            if not top:
                return
        if left <= 0:
            return
        try:
            subs = sorted(x for x in d.iterdir() if x.is_dir() and not x.name.startswith("."))
        except OSError:
            return
        for x in subs:
            walk(x, left - 1, False)
    for f in folders:
        walk(Path(f).expanduser(), depth, True)
    return found


def read_clones(found):
    """[(clone, {remote: [addresses]}, git's complaint)] of the clones found."""
    return [(d, *remotes(d)) for d in found]


def match_clones(projects, found):
    """{project key: [(clone, remote name)]}: the clones one of whose remotes is the project's url
    (same owner/repo).  `found`: clones, or read_clones' list."""
    want = {}
    for p in projects:
        if p.url:
            want.setdefault(url_key(p.url), []).append(p)
    out = {p.key: [] for p in projects}
    rows = found if found and isinstance(found[0], tuple) else read_clones(found)
    for d, rem, _ in rows:
        for name, urls in rem.items():
            for p in {id(q): q for u in urls for q in want.get(url_key(u), [])}.values():
                if all(c != d for c, _ in out[p.key]):
                    out[p.key].append((d, name))
    return out


def registered(config=None):
    """{project key: (its clone, its remote or "", the project's url)} recorded by gb register in your
    config.  A record applies only to a project of the same url (another projects.ini's namesake keeps
    its own dir)."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(Path(config or user_config()), encoding="utf-8")
    return {s[len("project "):]: (Path(cp[s]["dir"]), cp[s].get("remote", ""), cp[s].get("url", ""))
            for s in cp.sections() if s.startswith("project ") and cp[s].get("dir")}


def record(entries, forget=(), config=None, dry_run=False):
    """Write {key: (clone, remote, url)} as [project KEY] sections of your config, and drop `forget`."""
    path = Path(config or user_config())
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    for k in forget:
        cp.remove_section(f"project {k}")
    for k, (d, r, url) in entries.items():
        s = f"project {k}"
        if not cp.has_section(s):
            cp.add_section(s)
        cp.set(s, "url", url)
        cp.set(s, "dir", str(d))
        if r and r != "origin":
            cp.set(s, "remote", r)
        else:
            cp.remove_option(s, "remote")
    if not dry_run:
        _write_user(cp, path)
    return path


def box_dir(ini=None, box=None, environ=None, config=None):
    """(the folder holding the patches, mboxes and bundles -- the box --, where that came from):
    --box, else $GITBOX_BOX, else `gb set box` (your config), else projects.ini's [settings] box
    (relative to projects.ini's folder), else the gitbox clone itself."""
    environ = os.environ if environ is None else environ
    if box:
        return Path(box).expanduser().resolve(), "--box"
    if environ.get("GITBOX_BOX"):
        return Path(environ["GITBOX_BOX"]).expanduser().resolve(), "$GITBOX_BOX"
    config = Path(config or user_config(environ))
    b = _read_user(config).get("gb", "box", fallback="").strip()
    if b:
        return Path(b).expanduser().resolve(), f"gb set box ({config})"
    ini = Path(ini or home() / "projects.ini")
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(ini, encoding="utf-8")
    b = cp.get("settings", "box", fallback="").strip()
    if b:
        return (ini.parent / Path(b).expanduser()).resolve(), f"projects.ini ({ini})"
    return ini.parent.resolve(), "the gitbox clone"


def home():
    """The gitbox clone (projects.ini, NAMING.md): $GITBOX_HOME, else the folder this package sits in
    (an editable install, `pip install -e`, or a run from the clone)."""
    env = os.environ.get("GITBOX_HOME")
    if env:
        return Path(env).expanduser().resolve()
    here = Path(__file__).resolve().parent.parent
    if (here / "projects.ini").is_file():
        return here
    raise Stop("no gitbox clone: install gitbox from its clone with pip install -e, or set GITBOX_HOME to it", 2)


def push(p: Project, say=print):
    r = git(p.dir, "push", p.remote, f"HEAD:{p.branch}", check=False)
    if r.returncode:
        raise Stop(f"{p.key}: git push failed: {r.stderr.strip()}", 1)
    say(f"{p.key}: pushed to {p.remote}/{p.branch}")


# ── ids ───────────────────────────────────────────────────────────────────────
def bump(ident):
    """The id after `ident`: 0220 -> 0221; 122mk -> 122ml, 122mz -> 122na (letters count on, a-z)."""
    if ident.isdigit():
        return str(int(ident) + 1).zfill(len(ident))
    head = ident.rstrip("abcdefghijklmnopqrstuvwxyz")
    letters = list(ident[len(head):])
    i = len(letters) - 1
    while i >= 0:
        if letters[i] != "z":
            letters[i] = chr(ord(letters[i]) + 1)
            break
        letters[i] = "a"
        i -= 1
    else:
        letters.insert(0, "a")
    return head + "".join(letters)


def _id_key(ident):
    return (len(ident), ident)       # 0999 < 1000; 122mz < 122na (same length)


def used_ids(p: Project, box):
    """Every id of the project seen: projects.ini's `last`, the files waiting and those in applied/."""
    seen = [p.last] if p.last else []
    paths = list(files(box))
    if (Path(box) / "applied").is_dir():
        paths += [f for f in (Path(box) / "applied").rglob("*") if f.suffix in KINDS]
    for f in paths:
        it = parse(f, [p])
        if isinstance(it, Item):
            seen += [it.first, it.last]
    return sorted(set(seen), key=_id_key)


def next_id(p: Project, box):
    seen = used_ids(p, box)
    if not seen:
        raise Stop(f"{p.key}: no id seen yet: set `last` in projects.ini", 2)
    return bump(seen[-1])


# ── what a file holds ─────────────────────────────────────────────────────────
def _header(v):
    """A mail header as text: git format-patch writes a name or subject that is not ASCII as
    =?UTF-8?q?...?= (RFC 2047)."""
    try:
        return str(make_header(decode_header(v)))
    except (ValueError, LookupError, UnicodeDecodeError):
        return v


def mail_commits(path):
    """[{subject, author, date}] of a .patch or .mbox, from its mail headers."""
    out = []
    for part in split_mbox(path):
        head = part.split("\n\n", 1)[0]
        h = {}
        for line in re.sub(r"\n[ \t]+", " ", head).splitlines():
            k, _, v = line.partition(":")
            if k in ("From", "Date", "Subject") and k not in h:
                h[k] = _header(v.strip())
        out.append({"subject": re.sub(r"^\[PATCH[^\]]*\]\s*", "", h.get("Subject", "")),
                    "author": h.get("From", ""), "date": h.get("Date", "")})
    return out


def bundle_commits(p: Project, path):
    """[{subject, author, date, commit}] of a bundle, read through the project's clone (its
    prerequisites are there); the temporary ref is removed."""
    git(p.dir, "bundle", "verify", "-q", str(path))
    ref = "refs/gitbox/info"
    git(p.dir, "fetch", "-q", str(path), f"{p.branch}:{ref}")
    try:
        log = out(p.dir, "log", "--reverse", "--format=%H%x00%s%x00%an <%ae>%x00%aD", f"HEAD..{ref}")
    finally:
        git(p.dir, "update-ref", "-d", ref, check=False)
    return [dict(zip(("commit", "subject", "author", "date"), ln.split("\0"))) for ln in log.splitlines() if ln]

