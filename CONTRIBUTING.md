# Contributing

## Versioning

This project uses [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`):

- **MAJOR** — incompatible changes (e.g. a session/metrics format that old
  versions can't read).
- **MINOR** — new functionality, backwards compatible.
- **PATCH** — backwards-compatible bug fixes.

The version lives in [`version.py`](version.py) (`__version__`) — the single
source of truth. Bump it as part of the release, never mid-feature.

## Commit messages — Conventional Commits

Commits follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):

```
<type>[optional scope][!]: <description>

[optional body]

[optional footer(s)]
```

**Types:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`,
`build`, `ci`, `chore`, `revert`.

- A `feat` maps to a MINOR bump, a `fix` to a PATCH bump.
- A breaking change is marked with `!` after the type/scope **and/or** a
  `BREAKING CHANGE:` footer — it maps to a MAJOR bump.
- Scope is optional and names the area, e.g. `feat(viewer):`, `fix(capture):`.

Examples:

```
feat(viewer): add a timeline colour key
fix(analysis): scope tear detection to the content region
refactor(capture)!: change the session metadata schema
```

A `commit-msg` hook validates the format. Enable the repo's hooks once:

```bash
git config core.hooksPath .githooks
```

You can also use the shared template for the message layout:

```bash
git config commit.template .gitmessage
```

## Changelog

Every user-facing change adds a bullet under **[Unreleased]** in
[`CHANGELOG.md`](CHANGELOG.md), grouped by _Added / Changed / Deprecated /
Removed / Fixed / Security_. On release, rename the section to the new version
with the date.

## Branching model

| Branch | Purpose |
| --- | --- |
| `main` | Stable, released code. Only release and hotfix merges land here; every commit is a tagged release. |
| `develop` | Integration branch — day-to-day work targets here. |
| `release` | Release staging: cut from `develop` to stabilise a version, then merged into `main` (tagged) and back into `develop`. |

Typical flow: branch a feature off `develop` → merge back to `develop` →
when ready, promote `develop` to `release` → finalise version + changelog →
merge `release` into `main` and tag `vX.Y.Z` → merge back to `develop`.

## Releasing

1. Ensure `develop` is green and the changelog's Unreleased section is complete.
2. Move work to `release`, bump `__version__` in `version.py`, and rename the
   changelog's **[Unreleased]** section to `[X.Y.Z] - YYYY-MM-DD`.
3. Merge `release` into `main` and tag: `git tag -a vX.Y.Z -m "vX.Y.Z"`.
4. Merge `release` back into `develop`.
