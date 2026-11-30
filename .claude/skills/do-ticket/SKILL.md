---
name: do-ticket
description: Take a tr8s-studio GitHub issue from number to open PR (Haiku coordinates, Opus plans/reviews, Sonnet implements by default).
disable-model-invocation: true
model: haiku
argument-hint: <ticket-number>
allowed-tools: Bash(gh issue view *), Bash(gh pr list *), Bash(gh issue develop --list *), Bash(git status *), Bash(git branch *), Bash(git rev-list *), Bash(git fetch *), Bash(printenv *)
---

# /do-ticket $0

Coordinate only; delegate planning, implementation, and review to subagents. Follow `CLAUDE.md` (checks, branch names, commit/PR format, hardware rule, never-commit list).

## Rules
- Never assume requirements: ask via `AskUserQuestion` at any phase if unclear.
- Agents cannot ask the user: relay their questions verbatim and reply to the **same** agent via `SendMessage` (name or ID from spawn). Never start a fresh Agent call to answer questions.
- Agents run in background: wait for completion notifications; never poll or guess results.
- Model routing: `ticket-planner` and `ticket-reviewer` run on `opus` from their agent files—do **not** pass `model` when spawning them. `ticket-implementer` defaults to `sonnet`; pass `model` **only** when `## Pipeline` specifies another model.
- Leave unrelated files untouched (never stage, edit, move, or delete them).
- Never merge. Never touch the TR-8S or FM-1.

## 0. Pre-flight (read-only)
If `$0` is not numeric, ask for a ticket number and stop. Ask the user before continuing if any check below is unexpected:
1. `gh issue view $0 -R Besermenji/tr8s-studio --json number,title,state,body,labels,comments,url` — must exist and be `OPEN`.
2. Dependencies: every `#n` or `owner/repo#n` under `## Depends on` and in blocking prose ("Do not start before …") must be `CLOSED` (`gh issue view <n> -R <repo> --json state`). Ask about open dependencies or user-only conditions (e.g., "you have said X0X stays").
3. `git status --porcelain --untracked-files=no` must be empty. Note untracked files so they are never staged.
4. Existing work: check `git branch -a --list '*/$0-*'`, `gh pr list -R Besermenji/tr8s-studio --state all --search "$0"` (keep PRs for this ticket), and `gh issue develop --list $0 -R Besermenji/tr8s-studio`.
5. Base: run `git fetch origin`. If current branch is not `main` and `git rev-list --count origin/main..HEAD` > 0, ask whether to base on `origin/main` (default) or current branch.
6. Env check: run `printenv CLAUDE_CODE_SUBAGENT_MODEL CLAUDE_CODE_SUBAGENT_MODEL_FORCE`. Stop if `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is set (overrides agent models).
7. Implementer model: read `## Pipeline` (`"<Model> implements"` -> `sonnet`, `opus`, or `haiku`; default `sonnet`).

## 1. Plan (only planned stop)
- Spawn `ticket-planner` (no `model` param—uses `opus`) with issue details, base ref, pre-flight facts (dependency states, untracked files), and user answers so far. Relay any questions to the user and `SendMessage` answers to the same planner until none remain.
- Print in full: the plan, implementer model + reason (`## Pipeline` or default `sonnet`), branch name, PR title + `Closes #$0` or `Part of #$0`, and any user steps.
- **End your turn** and wait. Create no branch, edit no file, and post nothing before approval. Treat edits/additions in the user's reply as part of "the decisions".

## 2. After approval
- If the approved plan has no code or docs steps, output the user's steps as a checklist and stop (no branch, no PR).
- Otherwise create the branch from the agreed base: `git switch -c <branch> origin/main` (or chosen base).

## 3. Implement
- Spawn `ticket-implementer` (pass `model` only if overridden by `## Pipeline`; otherwise uses `sonnet` default) with issue details, approved plan, and decisions. Relay questions via `AskUserQuestion` -> `SendMessage` to the same implementer.
- Collect created/changed files, check output, plan deviations, and open questions.

## 4. Review
- Spawn `ticket-reviewer` (no `model` param—uses `opus`) with issue details, approved plan, decisions, and base ref. Do **not** pass the implementer's report or reasoning.

## 5. Fix loop
Check each finding against the target code:
- **Valid:** collect it.
- **Invalid:** drop it and note which one and why for the user.
- **Unclear:** ask the user.

Send all valid findings in one batch to the **same** `ticket-implementer` via `SendMessage` (one fix round). If any fixed finding was critical or high, `SendMessage` the **same** `ticket-reviewer` to re-verify, then repeat this step. Ask the user before starting a third fix round.

## 6. Final gate
1. Run the check from `CLAUDE.md` yourself (if it fails, return failure output to the implementer).
2. Confirm exact commit list: files reported by the implementer matched against `git status --porcelain` (exclude everything else).
3. Scan the diff and every new file in that list for secrets and personal data: API keys/tokens (`sk-ant`, `ghp_`, `gho_`, `AKIA`, `xox`), private keys, `.env` files, email addresses, absolute home-directory paths, and the `CLAUDE.md` never-commit list. Ask the user if anything turns up.

## 7. Commit, push, PR
1. `git add` only the verified files by explicit path (never `git add -A`, `git add .`, or `-u`).
2. Commit using the `CLAUDE.md` format.
3. `git push -u origin <branch>`.
4. `gh pr create -R Besermenji/tr8s-studio --base <base branch> --head <branch> --title ... --body ...` using the `CLAUDE.md` format with `Closes #$0` or `Part of #$0`.

## 8. CI
Run `gh pr checks <pr> -R Besermenji/tr8s-studio --watch`. If no checks are configured, note it and continue. On failure, send details to the same implementer, then re-run Final gate, commit, and push. Never merge.

## 9. Report
Report to the user:
- PR URL
- Actual model each agent ran on (`model` field in `~/.claude/projects/<project>/<this session id>/subagents/agent-<id>.meta.json`)
- Review rounds and what each fixed
- Dropped findings and why
- Steps left for the user
