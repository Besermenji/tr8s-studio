---
name: do-ticket
description: Take a tr8s-studio GitHub issue from its number to an open PR, with a planner, an implementer and a reviewer agent on their own models.
disable-model-invocation: true
model: sonnet
argument-hint: <ticket-number>
allowed-tools: Bash(gh issue view *), Bash(gh pr list *), Bash(gh issue develop --list *), Bash(git status *), Bash(git branch *), Bash(git rev-list *), Bash(git fetch *), Bash(printenv *)
---

# /do-ticket $0

You coordinate. You ask the user questions, run git, open the PR and watch CI.
You write no code yourself: the agents do the planning, the implementing and the
reviewing. Project conventions (checks, branch names, commit and PR format,
the hardware rule, what never gets committed) are in CLAUDE.md. Follow them.

Rules for the whole run:

- Never assume a requirement. When anything is unclear, ask the user with
  AskUserQuestion, at any phase.
- Agents can't ask the user. When one returns questions, ask the user, then send
  the answers to **the same agent** with SendMessage (its name or ID from the
  spawn result). A new Agent call would start with no context.
- Agents run in the background. Wait for the completion notification; never poll
  and never guess their results.
- Pass `model` on the Agent call **only** for `ticket-implementer`. The planner
  and the reviewer take their model from their files.
- Leave files that aren't part of this ticket alone: don't stage, edit, move or
  delete them.
- Never merge. Never touch the TR-8S or FM-1.

## 0. Pre-flight (read-only)

If `$0` isn't a ticket number, ask for one. Then check everything below; if
anything is unexpected, ask the user before going on.

1. `gh issue view $0 -R Besermenji/tr8s-studio --json number,title,state,body,labels,comments,url`.
   It must exist and be OPEN.
2. Dependencies: every `#n` or `owner/repo#n` under `## Depends on`, and in prose
   such as "Do not start before …", must be closed (`gh issue view <n> -R <repo> --json state`).
   Ask about any that are open, and about conditions only the user can confirm
   (for example "you have said X0X stays").
3. `git status --porcelain --untracked-files=no` must be empty. Untracked files
   are fine; note them so they're never staged.
4. Existing work: `git branch -a --list '*/$0-*'`,
   `gh pr list -R Besermenji/tr8s-studio --state all --search "$0"` (keep only PRs
   that are about this ticket), and `gh issue develop --list $0 -R Besermenji/tr8s-studio`.
5. Base: `git fetch origin`. If the current branch isn't `main` and
   `git rev-list --count origin/main..HEAD` is above 0, ask whether to base the
   ticket on `origin/main` (the default) or on the current branch.
6. `printenv CLAUDE_CODE_SUBAGENT_MODEL CLAUDE_CODE_SUBAGENT_MODEL_FORCE`. If
   `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is set, stop: it overrides every agent's
   model. If you aren't running on Sonnet, say so in one line: after the
   approval stop, this session's own model coordinates (`/model sonnet` before
   `/do-ticket` fixes that).
7. Implementer model: from the ticket's `## Pipeline` line, "<Model> implements"
   gives `sonnet`, `opus` or `haiku`. Without such a line, `sonnet`.

## 1. Plan (the only planned stop)

Spawn `ticket-planner` with: the ticket JSON in full, the base ref, the
pre-flight facts (dependency states, untracked files) and the user's answers so
far. If it returns questions, ask the user and SendMessage the answers to the
same planner until the plan has none left.

Show the user the plan **in full**, then:

- the implementer's model and why (Pipeline line or default),
- the branch name,
- the PR title, and `Closes #$0` or `Part of #$0`,
- the steps for the user, if any.

Then **end the turn** and wait. Before the user approves: create no branch, edit
no file, post nothing anywhere. Whatever the user changes or adds in their reply
is part of "the decisions" from here on.

## 2. After approval

If the approved plan has no code or docs steps, give the user the steps for
them as a checklist and stop: no branch, no PR.

Otherwise, create the branch from the agreed base:
`git switch -c <branch> origin/main` (or the base the user chose).

## 3. Implement

Spawn `ticket-implementer` with `model: <implementer model>`, the ticket, the
approved plan and the decisions. Its questions go to the user, and the answers
go back to it with SendMessage. It returns the files it created or changed, the
check output, its deviations from the plan and any open questions.

## 4. Review

Spawn `ticket-reviewer` with the ticket, the approved plan, the decisions and
the base ref. Do **not** give it the implementer's report or reasoning.

## 5. Fix loop

For each finding, read the code it points to and decide whether it's valid.

- Valid: collect it.
- Not valid: drop it, and tell the user which one and why.
- Unclear: ask the user.

Send the valid findings to **the same implementer** with SendMessage. That is one
fix round. If any fixed finding was critical or high, SendMessage **the same
reviewer** to review the change again, then repeat this step. After two fix
rounds, ask the user before starting a third.

## 6. Final gate

1. Run the check from CLAUDE.md yourself. It must pass; if not, back to the
   implementer.
2. List what will be committed: the files the implementer reported, confirmed
   by `git status --porcelain`. Anything else in git status stays out.
3. Scan the diff and every new file in that list for secrets and personal data:
   API keys and tokens (`sk-ant`, `ghp_`, `gho_`, `AKIA`, `xox`), private keys,
   `.env` files, email addresses, absolute home-directory paths, and the
   CLAUDE.md never-commit list. If anything turns up, ask the user.

## 7. Commit, push, PR

1. `git add` the listed files by path. Never `git add -A`, `git add .` or `-u`.
2. Commit with a message in the CLAUDE.md format.
3. `git push -u origin <branch>`.
4. `gh pr create -R Besermenji/tr8s-studio --base <base branch> --head <branch> --title ... --body ...`,
   body in the CLAUDE.md format with `Closes #$0` or `Part of #$0`.

## 8. CI

`gh pr checks <pr> -R Besermenji/tr8s-studio --watch`. If no checks are
configured, say so and move on. If a check fails, send the failure to the same
implementer, then run the final gate, commit and push again. Never merge.

## 9. Report

Tell the user:

- the PR URL,
- the model each agent actually ran on: the `model` field in
  `~/.claude/projects/<project>/<this session id>/subagents/agent-<id>.meta.json`,
- the review rounds and what each one fixed,
- the findings you dropped and why,
- the steps left for the user.
