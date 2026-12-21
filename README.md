# gitbox

The box for changes between machines: patches, mboxes and bundles for cli-lexicon, fiber-kit,
neurosuite-3, FreeDLC, mufasa, ns3-sort-bench and gitbox itself, named one way
([NAMING.md](NAMING.md)), and `gb`, which applies them to their projects and pushes them.

## Set up

gitbox sits in the folder that holds the projects' clones:

```
~/code/                      (any name)
├── cli-lexicon/
├── fiber-kit/
├── neurosuite-3/
├── FreeDLC/
├── mufasa/
├── ns3-sort-bench/
└── gitbox/                  this repository; the patches are put here
```

```bash
cd ~/code
git clone https://github.com/Gravios/gitbox.git
pip install -e gitbox       # the gb command; editable, so gb finds this folder and follows its updates
```

`gb` works on the folder it was installed from; `GITBOX_HOME=<folder>` points it at another one.
Without installing, `python3 -m gitbox` in the folder runs it too.

If a clone's folder has another name, set its `dir` in [projects.ini](projects.ini); if the clones
are elsewhere, set `root` there (or pass `--root`). Each clone pushes to its `origin`. Python 3.9
or newer; gitbox has no dependencies.

## Use

Put the files in `gitbox/`, then:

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
projects after it may depend on it. The file stays in `gitbox/`; fix it, or apply it by hand, and
run `gb apply` again.

| | |
|---|---|
| `gb apply fk ns` | only these projects |
| `gb apply --no-push` | apply, push later with `gb push` |
| `gb status` | each clone: its branch against the remote, the files waiting for it |
| `gb info FILE` | what a file holds (its commits) and whether it is on its project's branch already |
| `gb next [PROJECT]` | the next id of a project, for naming a new file |
| `gb push [PROJECT]` | push clones left ahead of their remote |
| `gb help [verb]`, `gb version` | |

`list`, `status`, `info`, `next` and `version` take `--json` (a JSON list or object on stdout, nothing
else there).

Exit status: 0 done; 1 a file did not apply, a check failed or a push failed; 2 a usage error or a
clone that is not ready.

The patches, mboxes and bundles in `gitbox/`, and `applied/`, are not part of this repository
(`.gitignore`).

## Test

```bash
python3 tests/test_gitbox.py
```

It builds throwaway remotes and clones, and runs list, apply (-n, --no-push, a conflict, a check
that fails), push and the naming rules against them.
