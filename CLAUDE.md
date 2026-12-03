# tr8s-studio

Drives a Roland TR-8S over USB: a reverse-engineered SysEx layer that reads and
writes patterns and kits, a web studio that mirrors the machine, an LLM tool
surface, and the tooling for a live rig with an FM-1 running X0X. Python
package in `src/tr8s`, tests in `tests`, generated demo tracks in `library`,
notes and protocol docs in `docs`.

## Checks

- `.venv/bin/python -m pytest tests/`: the only check. The hardware is faked
  in tests (`tests/fake.py`), so the suite runs without a machine.
- There is no linter, formatter, pre-commit or CI.

## Music

Sets, cue sheets and music issues live in a private repo and are never committed
or described here: not in files, commits, issues or PRs. `TR8S_SETS` points the
tools at that repo (`library/README.md`). Test fixtures use made-up sets.

## Hardware

Never run anything that reaches the TR-8S or the FM-1 without asking first:
`tr8s` commands that read from or write to the machine, `scripts/restart.sh`,
`tr8s-card.sh`, any flashing. Agents never do it at all. Hands-on steps
(listening, panel settings, writes, flashing) go to the user as a checklist.

## GitHub

- The repo is `Besermenji/tr8s-studio`. Pass `-R Besermenji/tr8s-studio` to
  every `gh` command: the `upstream` remote points at another repo, and `gh`
  may pick it.
- Never read, push to, open anything on, or mention `ideaCompany/tr8s-studio`.

## Tickets

- GitHub issues on `Besermenji/tr8s-studio`.
- Dependencies are under `## Depends on`, and sometimes in prose ("Do not start
  before …"). Conditions only the user can confirm count as dependencies.
- `## Pipeline` names the models, e.g. "Sonnet implements; Opus reviews."

## Branches, commits, PRs

- Branch: `<feat|fix|docs>/<issue>-<short-slug>` off `main`, e.g.
  `fix/23-follow-waiting-wording`.
- Commit: a plain-English subject that says what changed (no `feat:` prefix);
  a body with what and why; `Closes #<n>` when the commit finishes the ticket,
  `Part of #<n>` otherwise; a `Co-Authored-By:` line naming the Claude model
  that wrote the change.
- PR: base `main`; a plain-English title ending in `(issue #<n>)`. Body:
  - `## What`: the change, in bullets.
  - `## Not in this PR`: when part of the ticket is left out.
  - `## Check`: the pytest result, e.g. `pytest tests/: 832 passed, 5 skipped`.
  - `Closes #<n>` or `Part of #<n>`.
  - The Claude Code line last.
- Never merge a PR; the user does.

## Never commit

`*.wav`, `*.syx`, any other audio, `backups/`, `tones.json`, `.run/`,
`fm1-spike.jsonl`, `.claude/settings*.json`, `.env`, tokens or keys, email
addresses, or absolute home-directory paths.
