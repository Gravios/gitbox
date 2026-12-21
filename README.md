# gitbox

The box for changes between machines: patches, mboxes and bundles for cli-lexicon, fiber-kit,
neurosuite-3, FreeDLC, mufasa, ns3-sort-bench and gitbox itself, named one way
([NAMING.md](NAMING.md)), and `gb`, which applies them to their projects and pushes them.

## Set up

gitbox's clone (`gb/`) sits in the folder that holds the projects' clones, and the patches go in
a folder of their own, the box (`gitbox/`), so the repository and the patches stay apart:

```
~/code/                      (any name)
├── cli-lexicon/
├── fiber-kit/
├── neurosuite-3/
├── FreeDLC/
├── mufasa/
├── ns3-sort-bench/
├── gb/                      this repository (Gravios/gitbox)
└── gitbox/                  the box: the patches, mboxes and bundles are put here
```

```bash
cd ~/code
git clone --recurse-submodules https://github.com/Gravios/gitbox.git gb
mkdir gitbox
pip install -e gb           # the gb command; editable, so gb finds its clone and follows its updates
gb install completion       # tab completion (bash, zsh or PowerShell)
gb doctor                   # Python, git, cli-lexicon, the box, each project's clone, tab completion
```

The box is projects.ini's `box` (`../gitbox`, beside the clones) unless you choose another:

```bash
gb set box ~/somedir        # this folder from now on (made if missing); saved in your own config,
                            #   ~/.config/gitbox/config.ini (%APPDATA%\gitbox on Windows), not in the repo
gb set box                  # which folder it is, and where that came from
gb set box --reset          # back to projects.ini's
```

`$GITBOX_BOX` and `gb --box DIR ...` override the setting for one shell or one command. After `gb set
box`, run `gb install completion` again so tab completion lists the new box's files. `gb` works with
the clone it was installed from (`GITBOX_HOME=<clone>` points it at another); without installing,
`python3 -m gitbox` in the clone runs it too.

### Where the clones are

A clone's folder need not have the project's name, nor sit where [projects.ini](projects.ini) says
(`root` + `dir`). gb knows a project's clone by its remote: the clone whose remote (any of them) is
the project's `url`. Remotes are compared by owner/repo (`gravios/fiber-kit`), so every way of writing
the address matches: https, ssh, `git@`, a port, a user name or token in it, an ssh host alias
(`github-lab:Gravios/fiber-kit`), a `url.<base>.insteadOf` rewrite.

```bash
gb register                  # look under the clones' folder (projects.ini's root), two levels down
gb register ~/src ~/work     # look there instead
gb register ~/src/my-fk      # this clone, when there are several of a project
gb register -n               # what would be recorded
gb register -n -v            # and every clone seen, with its remotes (when one is not found)
gb register --forget fk      # projects.ini's dir again
```

It records each project's clone (and its remote, if not `origin`) in your own config,
`~/.config/gitbox/config.ini`, not in projects.ini. It follows linked folders, does not look inside a
clone below the folders given, and skips a submodule's checkout (not a project of its own). A clone git
refuses to read (another user's: "dubious ownership") is reported with the fix. A project with several clones: projects.ini's dir, or the one recorded
before, if it is among them; else gb names them and records none (exit 1) until you name one. When a
project's clone is not where gb expects and nothing is recorded, every gb command looks for it once
by itself, records it if there is exactly one, and says so on stderr. A record applies only to a
project with the same url, so another projects.ini with the same keys keeps its own folders.

Each clone pushes to its `origin` (or the remote it was found through). Python 3.9
or newer; its one dependency is cli-lexicon (the command-line vocabulary gb shares with fk, ndm, fdlc,
mufasa and ns3sb), installed at the commit of its submodule `external/cli-lexicon`, like the other
projects; in a clone you already have, `git pull` and `git submodule update --init
external/cli-lexicon`.

## Use

Put the files in the box (`gitbox/`), then:

```bash
gb list          # what is here, in the order it would be applied; names that do not follow NAMING.md
gb apply -n      # what would happen: nothing changes
gb apply         # apply and push
```

`gb apply` takes the projects in the order of `projects.ini` (cli-lexicon first: the others
pin its commits), and within a project the files in the order of their id. For each project:

1. the clone must be on its branch (`main`), with nothing staged and no `git am` or rebase under
   way, and with no commits its remote lacks; edits not yet committed stay untouched, unless a
   patch changes the same file (then `git am` refuses);
2. it is fast-forwarded to its remote;
3. a `.patch` or `.mbox` is applied with `git am`, a `.bundle` fetched and fast-forwarded (its
   commits keep their hashes); a file whose commits are on the branch already is skipped;
4. the project's `check` command runs, if projects.ini gives one;
5. the branch is pushed and the files go to `applied/<date>/`.

At the first file that does not apply, `git am --abort` puts the clone back and gitbox stops: the
projects after it may depend on it. The file stays in the box; fix it, or apply it by hand, and
run `gb apply` again.

| | |
|---|---|
| `gb apply fk ns` | only these projects |
| `gb apply --no-push` | apply, push later with `gb push` |
| `gb status` | each clone: its branch against the remote, the files waiting for it |
| `gb info FILE` | what a file holds (its commits) and whether it is on its project's branch already |
| `gb next [PROJECT]` | the next id of a project, for naming a new file |
| `gb push [PROJECT]` | push clones left ahead of their remote |
| `gb set box [DIR] [--reset] [-n]` | the folder the patches are put in (no DIR: which it is and why) |
| `gb register [DIR...] [-n] [--forget P]` | find each project's clone by its remote, whatever its folder is called |
| `gb doctor [--json]` | whether gb can work here: Python, git, cli-lexicon, the box, each project's clone |
| `gb completion SHELL`, `gb install completion [--shell S] [-n]` | tab completion |
| `gb help [verb]`, `gb version` | |

### cli-lexicon in every project

Each project keeps [cli-lexicon](https://github.com/Gravios/cli-lexicon) as a submodule in
`external/cli-lexicon`, and pins its pip dependency to the same commit. `gb lexicon` keeps them all
in step:

```bash
gb lexicon status          # each project's submodule and pins against cli-lexicon's newest commit
gb lexicon update -n       # what would change
gb lexicon update          # every project to cli-lexicon's newest commit: submodule, pins, commit, push
gb lexicon update --to 95b3b07 fk     # one project, a chosen commit
gb lexicon add PROJECT     # a project without the submodule yet
```

For each project, `update` checks the clone as `apply` does, checks the submodule out at the commit,
lets that cli-lexicon's own `cli-lexicon pin` write the pins, runs the project's `lexicon_after`
(FreeDLC: `uv lock`; its program must be on PATH, which is checked for every project before any
is changed; a step that fails puts the project back as it was), and commits the submodule with the files these steps changed: your own edits
stay out of the commit, and an edited file that the update changes too stops it, nothing committed.
cli-lexicon itself is pushed first, by `gb apply` (a `.bundle`, its commits keep their hashes), so
the commit the projects name is on GitHub.

`list`, `status`, `info`, `next`, `lexicon status` and `version` take `--json` (a JSON list or object on stdout, nothing
else there).

Exit status: 0 done; 1 a file did not apply, a check failed or a push failed; 2 a usage error or a
clone that is not ready.

The box is not part of this repository: its patches, mboxes and bundles, and `applied/`, stay out
of it (and `.gitignore` keeps them out if the box is ever the clone itself).

## What gb trusts

- **The files in the box.** `gb apply` applies them and pushes at once, so a file you have not read is
  on GitHub a moment later. `gb info FILE` lists its commits; `gb apply -n` shows the plan. A patch or
  a bundle cannot run anything by itself, but what it changes runs later: code, `.gitmodules` (whose
  cli-lexicon `gb lexicon update` runs), or this repository's `projects.ini`.
- **projects.ini.** A project's `check` and `lexicon_after` are shell commands (`sh` on Linux and
  macOS, `cmd` on Windows): read a patch that changes them as you would read a script.
- **The clones.** `git am` runs a clone's own hooks (`.git/hooks`), as it does without gb.

## Platforms

Linux, macOS and Windows, with Python 3.9 to 3.13 and git on the PATH (Git for Windows on
Windows); `gb install completion` writes bash, zsh (macOS's default) or PowerShell completion.
On Windows a project's `check` and `lexicon_after` run in `cmd`, so write them for it (`uv lock`
runs in both). A commit subject the console cannot show (a pipe on Windows is cp1252) is written as
`\uXXXX`, not an error.

## Test

```bash
python3 tests/run_all.py
```

The tests run on Linux and macOS (they use bash); Python 3.9 and 3.10 need `tomli`, which
installing gitbox brings.

- `test_gitbox.py`: throwaway remotes and clones; list, info, next, apply (-n, --no-push, a conflict, a
  check that fails), push and the naming rules.
- `test_lexicon.py`: gb lexicon status, add, update (--to, -n, an edit of yours) on a throwaway remote of
  the real cli-lexicon (`../cli-lexicon` or the submodule).
- `test_cli.py`: gb keeps the lexicon (`cli-lexicon check`), the pin is the submodule's commit, tab
  completion, install completion -n, doctor --json.
