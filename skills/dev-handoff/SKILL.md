---
name: dev-handoff
description: Act as the developer of cards from any tracker (GitHub Projects through the github-project-po mirror, issues, or a backlog file) — implement a card or subtask end to end (in a repo that ships the implement-card workflow, through it), keep in <repo>/.dev/ one handoff note per run and an inbox of what waits on a person (technical decisions, product questions for the PO, evidence only a person can produce, PRs to review), and answer those items through `scripts/dev.py`. Use when the user asks to implement or pick up a card, asks what is pending, what they need to decide or review, for the morning brief of the automated runs, for a card's handoff, or answers a pending decision. Also for Portuguese requests: implementar o card, o que está pendente, o que preciso decidir, pendências, handoff, resumo da manhã, o que os agentes fizeram, responder/decidir a pendência.
---

# Dev handoff

The board belongs to whoever plans the work (in a repo with `.po/`, the `github-project-po` skill): priorities, iterations, who pulls what. This skill owns the technical side of each card: how it was built, what is still open, and what a person has to decide before an agent can go on. Its files live in `<repo>/.dev/`, kept out of git through `.git/info/exclude`, always in the main checkout (also when called from a worktree).

```bash
DEV=~/.claude/skills/dev-handoff/scripts/dev.py   # or ~/.codex/skills/...
python3 $DEV <command>
```

Nothing here depends on the tracker: items carry a card key (`DASH-02.2`, `#123`, any id) and, for reviews, a GitHub PR link. Read a card from where the repository keeps it: `po.py show KEY` when `.po/` exists, `gh issue view` for issues, the backlog file otherwise. This skill never edits the board.

## `.dev/`

| File | What | Who writes |
|---|---|---|
| `handoffs/YYYY-MM-DD KEY.md` | One note per run on a card: status, what changed, criteria and evidence, review rounds, open findings, findings the skeptics refuted (to contest), deviations from the card, worktree and branch, cleanup | `record` (the implement-card workflow, or you after a manual run) |
| `pending.json` / `pending.md` | The inbox: items `D-001`… with key, kind, question, options, recommendation, link, handoff | `record`, `ask`, `decide`, `drop` |
| `decisions.md` | Every technical or product question answered through `decide`, dated | `decide` (append-only) |
| `prs/KEY.md` / `prs/KEY.json` | A prepared PR: `# <title>`, a blank line and the body (editable before publishing); branch, worktree, reviewed HEAD, draft flag. `record` refuses to overwrite a published or locally edited one without `--force` | `record`; `publish` marks it published |

Kinds of pending items:

| Kind | Means | Closed by |
|---|---|---|
| `decision` | A technical choice the agent must not make alone (library, provider, contract shape) | `decide` |
| `product` | Scope or priority: take it to the PO too | `decide`, then record it on the PO side |
| `approve` | A prepared PR: test it in its worktree, then publish | `publish` (or superseded by a later run that prepares a new PR) |
| `evidence` | A recording, device run or visual check only a person can produce for an acceptance criterion | `decide ID "feito"` |
| `review` | A PR waiting for human review | automatically once the PR is merged or closed (`pending`, `brief`); never by a later run |
| `attention` | A run that stopped (draft PR, failure, incomplete) and needs a look | `decide` or `drop`, or superseded by any later run of the same key |

## Commands

| Command | Does |
|---|---|
| `brief [--hours 24]` | Morning view: runs of the last hours with their status, then every open item by kind |
| `pending [--all] [--key KEY] [--offline]` | The inbox (closes reviews whose PR is merged or closed; `--offline` skips gh) |
| `ask --key KEY --kind KIND --question Q [--option O …] [--recommend R] [--context C] [--link URL]` | Add one item by hand |
| `drop ID [--reason R]` | Close without an answer |
| `decide ID ANSWER` | Answer; decisions and product questions are appended to `.dev/decisions.md` |
| `record --file F.json [--checksum HEX] [--force]` | Store a run: `{"key", "handoff": "<markdown>", "pending": [{"kind", "question", …}], "pr"?: {"title", "body", "repo", "base_branch", "branch", "worktree", "head_sha", "draft", "after_publish"?}}`. `--checksum` (FNV-1a 32 of the file) refuses a record that was not copied byte for byte. Supersedes earlier `attention` items of the key, `approve` when it brings a new `pr`, `evidence` when it brings new evidence |
| `handoff KEY` | Print the latest handoff of a card or subtask |
| `publish KEY [--draft] [--title T] [--allow-changed] [--dry-run]` | Push the prepared branch and open its PR with the title and body from `prs/KEY.md`. Refuses a dirty worktree, a wrong branch, or a HEAD that moved since the automated review and checks; `--allow-changed` publishes those commits as a **draft** that lists them as neither reviewed nor checked. If the branch already has a PR (a publish that failed halfway), records that one instead of creating another. Never force-pushes, never merges. Closes the `approve` item, links the PR on open `evidence` items, opens a `review` item |

## Implementing a card

When the repository has `.claude/workflows/implement-card.js`, use it: it gates the card, implements it in its own worktree, reviews it blind until no blocker or major is left, runs the checks, and **prepares** the PR without publishing it: the title and body go to `.dev/prs/KEY.md` and an `approve` item lands in the inbox. The user has to opt into running a workflow; offer it with the key (`publish: true` only if they want the PR opened at the end of the run).

Publishing is the person's call, after they test:

1. Show the `approve` item, the worktree path and the handoff (`handoff KEY`).
2. They test in the worktree and may edit `.dev/prs/KEY.md` (first line `# <title>`, then the body).
3. On their explicit go-ahead ("publique o KEY"): `publish KEY --dry-run`, show it, then `publish KEY`. If they committed in the worktree after the run, publish refuses: say which commits, and that `--allow-changed` opens a draft marking them as unreviewed and unchecked (there is no review-only re-run yet).
4. The output ends with a `Board:` line when the card should move; do that with the PO skill (it asks before writing).

Without the workflow, or when the user wants to do it in the session: read the card from its tracker, follow the repository's AGENTS.md, and at the end write a handoff with `record` the same way, so the morning brief stays complete.

## Every session

- When the user asks what is pending, or starts the day: `brief`. Show the items grouped as printed; for each decision, give your recommendation in one line.
- When the user answers ("D-003: option B"): `decide D-003 "option B"`. If the item was `product`, offer to record it where the board's decisions live too (`.po/decisions.md` with the PO skill).
- Before implementing a card, check its open items: `pending --key KEY`. An open `decision` or `product` item for that key means it is not ready.

## Rules

- Never answer a pending item for the user: recommend, then wait for their words.
- Never publish without the user's go-ahead for that key in this conversation.
- Never edit `pending.json` or `decisions.md` by hand; use the commands.
- A handoff describes what happened, with evidence; it never claims a check passed without its exit code.
- Write the items in the repository's on-screen language for people; keys, paths and commands stay as they are.
