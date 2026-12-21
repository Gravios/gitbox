"""Tab completion for `gb`: `gb completion bash|zsh|powershell` prints a script, `gb install completion`
puts it where the shell finds it.  The engine is cli-lexicon's (shared with fk, ndm, fdlc, mufasa and
ns3sb): the script is made from gb's parser, so it knows every verb and option of the gitbox that made it.

What a value completes to: a project (apply, push, status, next, lexicon ...) the keys of projects.ini;
`gb info` the patches, mboxes and bundles in the gitbox folder (and files here); --box and --root folders.
The project keys and the gitbox folder are kept in the script; completing runs no Python in bash and zsh.
PowerShell's script runs `values` below in the Python that made it, this file loaded alone.
"""
from __future__ import annotations

import glob
import os

PROJECTS, BOXFILES, DIRS, FILES, NOTHING = "projects", "boxfiles", "dirs", "files", ""
_KINDS = {"project": PROJECTS, "file": BOXFILES, "box": DIRS, "root": DIRS, "projects": FILES}


def _kind_of(prog, dest, help_text, metavar, positional):
    return _KINDS.get(dest, NOTHING)


def spec(parser, projects, box):
    from cli_lexicon import completion as lc

    from . import __version__
    command = lc.describe(parser, ["gb"], _kind_of, parser.description or "")
    verbs = [n for names, _ in command.subcommands for n in names]
    for names, sub in command.subcommands:
        if names[0] == "help" and sub.positionals:
            sub.positionals[0].kind = lc.words(verbs)
    return lc.Spec(tool="gb", display="gitbox", version=__version__, commands=[command],
                   bash_helpers=_BASH, zsh_helpers=_ZSH,
                   variables={"_gb_projects": " ".join(p.key for p in projects), "_gb_box": str(box)},
                   values=f"{os.path.abspath(__file__)}:values")


def script(parser, projects, box, shell):
    from cli_lexicon import completion as lc
    return lc.script(spec(parser, projects, box), shell)


def install(parser, projects, box, shell=None, *, home=None, environ=None, platform=None, dry_run=False):
    from cli_lexicon import completion as lc
    shell = shell or lc.detect_shell(environ, platform)
    text = script(parser, projects, box, shell) if shell in lc.SHELLS else ""
    return lc.install("gb", text, ["gb"], shell, home=home, environ=environ, platform=platform, dry_run=dry_run)


def values(kind, cur, words, cword, variables=None):
    """PowerShell: the values of a kind (this file is loaded alone)."""
    variables = variables or {}
    if kind == PROJECTS:
        names = variables.get("_gb_projects", "").split()
    elif kind == BOXFILES:
        box = variables.get("_gb_box", "")
        names = sorted(os.path.basename(f) for k in ("patch", "mbox", "bundle")
                       for f in glob.glob(os.path.join(glob.escape(box), f"*.{k}")))
    else:
        return []
    return [n for n in names if n.startswith(cur)]


_BASH = r'''
_gb_kind_projects() { COMPREPLY+=( $(compgen -W "$_gb_projects" -- "$1") ); }

_gb_kind_boxfiles() {  # the patches, mboxes and bundles in the gitbox folder, and files here
  local f names=""
  for f in "$_gb_box"/*.patch "$_gb_box"/*.mbox "$_gb_box"/*.bundle; do
    [[ -e $f ]] && names+=" ${f##*/}"
  done
  COMPREPLY+=( $(compgen -W "$names" -- "$1") $(compgen -f -- "$1") )
}
'''

_ZSH = r'''
_gb_zkind_projects() { compadd -- ${=_gb_projects} }

_gb_zkind_boxfiles() {  # the patches, mboxes and bundles in the gitbox folder, and files here
  local -a names
  names=( $_gb_box/*.(patch|mbox|bundle)(N:t) )
  compadd -a names
  _files
}
'''
