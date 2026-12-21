# Naming patches, mboxes and bundles

One name for every change sent between machines, in every project: `gitbox` reads the name to
know where a file goes and in which order it is applied, so a file named otherwise is not applied.

```
<project>-<id>[-<last id>]-<what>.<kind>
```

| part | what it is | examples |
|---|---|---|
| `<project>` | the project's key in [projects.ini](projects.ini) | `cli-lexicon` `fk` `ns` `freedlc` `mufasa` `ns3sb` |
| `<id>` | the project's own number for the change, counting on from the last one | `0221`; mufasa: `122ml` |
| `-<last id>` | an mbox of several commits: the number of its last one | `ns-0452-0463-...` |
| `<what>` | what it does: lowercase words, digits and `-`, a few words | `knob-switches`, `cli-lexicon-submodule` |
| `<kind>` | `.patch`, `.mbox` or `.bundle` (below) | |

The keys, and the names each project's own files may still carry (accepted, not to be used for new
files):

| key | project (GitHub `Gravios/…`) | old prefixes accepted | id |
|---|---|---|---|
| `cli-lexicon` | cli-lexicon | — | 4 digits |
| `fk` | fiber-kit | `fiber-kit` | 4 digits |
| `ns` | neurosuite-3 | `neurosuite-3` | 4 digits |
| `freedlc` | FreeDLC | `fdlc` | 4 digits |
| `mufasa` | mufasa | — | `122` + two letters (`122ml`, the project's own series) |
| `ns3sb` | ns3-sort-bench | `ns3-sort-bench` | 4 digits |
| `gitbox` | gitbox (this) | — | 4 digits |

## The id

Each project counts its own changes; the next id is one past the highest one used, whoever made the
change: `gb next PROJECT` says it (from projects.ini's `last` and the files here and in `applied/`). Ids are not reused, also when a change was dropped. On 2026-12-21 the last ones were:
cli-lexicon 0014, fk 0220, ns 0466, freedlc 0006, mufasa 122mk, ns3sb 0007, gitbox 0001 (this
repository's first commit).

A file applies in the order of its id within its project; the projects apply in the order of
[projects.ini](projects.ini): cli-lexicon first, because the others pin a commit of it.

## The kind

| kind | holds | made with | when |
|---|---|---|---|
| `.patch` | one commit | `git format-patch -1 <commit>` | the usual case |
| `.mbox` | one or more commits, in order | `git format-patch --stdout <from>..<to>` | a series that only makes sense whole |
| `.bundle` | commits with their hashes | `git bundle create <file> origin/main..main` | when another project names one of its commits (a submodule, a pin): `git am` would give it a new hash |

Every commit says who wrote it (`Author:`) and has a message whose first line says what it does; a
patch made by Claude also carries `Co-Authored-By:` and the session's `Claude-Session:` line.

## Examples

```
cli-lexicon-0015-pin-check-all.patch
fk-0221-drift-knobs.patch
ns-0467-0469-ndm-step-help.mbox        # three commits, 0467 to 0469
mufasa-122ml-frame-export.patch
ns3sb-0008-scorer-cache.patch
cli-lexicon-0016-submodule-tip.bundle  # the others pin its commit: keep the hash
```

Not applied, and why (`gitbox list` says so too):

```
fk_0221_drift.patch              # '_' instead of '-'
fk-221-drift.patch               # fk's id has 4 digits
fiber-kit-0221-Drift.patch       # old prefix accepted, but capitals in <what>
patch-fk-0221.patch              # the project comes first
```
