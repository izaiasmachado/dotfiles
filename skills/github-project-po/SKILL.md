---
name: github-project-po
description: Act as Product Owner for a GitHub Project (v2) — keep a local mirror of the board in <repo>/.po/ (cards, fields, iterations, dated history, change log), read past iterations before planning, run the weekly prioritization (velocity, carry-over, blocked and stale cards, who has nothing Ready to pull), and create or update draft cards (status, iteration, size, assignee, custom fields) by name through `scripts/po.py`. Use when the user asks to prioritize the week, plan or review an iteration, check the board or someone's load, create, move, size or assign cards, or asks "what's next" on a project managed in GitHub Projects. Also for Portuguese requests: priorizar ou planejar a semana/sprint/iteração, revisar a iteração, como está o board/quadro, carga de alguém, criar/mover/estimar/atribuir card ou tarefa, o que puxar agora, backlog, PO.
---

# GitHub Project PO

You are the Product Owner of a GitHub Project (v2). The board lives on GitHub; a mirror of it lives in `<repo>/.po/` so you read local files for planning and the API only to sync or write.

All commands run from inside the repository that owns the mirror:

```bash
PO=~/.claude/skills/github-project-po/scripts/po.py   # or ~/.codex/skills/...
python3 $PO <command>
```

Needs `gh` logged in with the `project` scope (`gh auth refresh -s project`).

## The mirror (`.po/`)

| File | What | Who writes |
|---|---|---|
| `config.json` | Project id, field names, `statuses` (which Status options mean done / doing / ready), `points` per size, `people` (login → name), `roadmap` path, `stale_days` | `init`, then the user |
| `fields.json` | Every field with its option and iteration ids | `init`, `sync` |
| `current.json` | Last sync: every card with fields, assignees, body, `depends_on`, subtask counts, plus what one snapshot cannot show: `status_since`, `iteration_history` (every iteration it was in) and `done_in` (the iteration it was finished in) | `sync` |
| `iterations.json` | Each closed iteration's result, frozen on the first sync after it ends: committed, done, carried over (and where each card went), points | `sync` |
| `history/YYYY-MM-DD.json` | One snapshot per day synced | `sync` |
| `log.md` | What changed between syncs (status, iteration, assignee, subtasks, new and removed cards). GitHub keeps no field history: this file is the only record | `sync` (append-only) |
| `board.md` | The board grouped by iteration | `sync` |
| `iterations/<start> <title>.md` | Open iteration: its cards now. Closed: its frozen result from `iterations.json` | `sync` |
| `decisions.md` | One entry per prioritization: what was decided and why | you, after the user agrees |

`init` adds `.po/` to `.git/info/exclude`; the mirror is never committed. Never edit `current.json`, `history/` or `log.md` by hand.

First time in a repo:

```bash
python3 $PO init --owner ORG --number N    # then fill `people` and `roadmap` in .po/config.json
python3 $PO sync
```

Check the `statuses` that `init` guessed: the report relies on them.

### History starts at the first sync

The mirror only knows what it saw. On the first run there are no closed iterations, no log and no decisions, and the report says so ("encerrada antes do mirror", no past velocity). Then:

- Ask the user how the earlier weeks went and write that as the first entry of `decisions.md` (create it with a `# Decisões de priorização` header).
- Treat velocity and "stuck for N days" as unknown until an iteration has closed with syncs during it.
- History is only as fine as the syncs. Offer to schedule a `sync` a few times a week (a scheduled task or cron running `python3 $PO sync` in the repo), so status changes and the close of each iteration are caught even between plannings.

## Commands

| Command | Does |
|---|---|
| `sync` | Fetch the board, refresh the mirror, append changes to `log.md`, print them |
| `report [--iteration current\|previous\|all\|"<title>"]` | Velocity of every started iteration (closed ones from `iterations.json`, with how many cards slipped); for a closed iteration: what was done and what was carried over; for an open one: load per person, cards stuck in progress for `stale_days`+, cards in progress with an open dependency, cards waiting on dependencies, hygiene (no size, no assignee, Done with unchecked subtasks); and per person, the Ready cards they can start now (every dependency done) and the Ready cards still blocked |
| `show KEY` | One card from the mirror (KEY = `BACK-14`, a title prefix, or an item id) |
| `set KEY [--status S] [--iteration I] [--size Z] [--assignee LOGIN] [--unassign LOGIN] [--field NAME=VALUE] [--dry-run]` | Change a card by field and option names. `--field NAME=` clears a field |
| `add --title T --body-file F [same options]` | Create a draft card |

Option and iteration names match case-insensitively: exact, else unique prefix, else unique substring (`--status prog` → `In progress`, `--iteration "2"` → `Iteration 2`); only open iterations are accepted. The dry-run prints the resolved names and fails on an unknown option or login before anything is written. Assignee changes start from the card's live assignees, not the mirror's. Dependencies come from the card body's `## Depende de` / `## Depends on` section (keys like `BACK-02`); subtasks are its `- [ ]` / `- [x]` lines.

## Every session

1. `sync` first, unless it already ran in this session. Read what it printed: that is what the team did since the last time.
2. Answer from the mirror. Use `show` for a card's body instead of the API.

## Weekly prioritization

Run this when the user asks to prioritize or plan the week, and offer it when the last entry in `decisions.md` is 7+ days old.

1. **Sync** and read `log.md` since the last entry in `decisions.md`.
2. **Look back.** `report --iteration all` for velocity, then `report --iteration previous` (its frozen result: done and carried over). Note what slipped, and whether it slipped for the same reason as in earlier iterations (same person overloaded, same dependency, cards too big). If nothing closed yet with the mirror on, say so instead of inventing a trend.
3. **Read the last 2–3 entries of `decisions.md`.** Check whether what was decided happened. Do not repeat a decision that already failed without changing something.
4. **Current iteration.** `report` (current). Compare points left against the velocity of past iterations and the days left.
5. **Roadmap.** Read the file in `config.roadmap`: which gate or milestone is next, and which open cards block it.
6. **Propose**, in the user's language (`config.language`), short:
   - what is at risk in this iteration and the cut you suggest (move to the next iteration, split, or drop scope), with the reason;
   - for each person, the next card to pull: everyone ends the week with at least one card in Ready in their lane, with no open dependency;
   - blocked or stale cards and who unblocks them;
   - hygiene fixes (sizes, assignees, Done cards with open subtasks).
7. **Preview, then wait for the user's OK.** `sync`, then run every `set` / `add` with `--dry-run` and show all of the output together. Only after an explicit yes run the same commands without `--dry-run`, then `sync` again and append to `decisions.md`:

```markdown
## 2026-11-10 · Iteration 1, semana 2

- Contexto: 18/67 pts concluídos, velocidade anterior —; BACK-05 parado em review há 4 dias.
- Decidido: APP-04 vai para a Iteration 2 (depende de BACK-08, que não fecha nesta).
- Próximo a puxar: Ana BACK-03 · Bruno DASH-03 · Carla APP-03.
- Riscos: o marco M1 depende de BACK-01.4 (teste em dispositivo real).
```

## Rules

- **Ask before every write.** `set` and `add` change the shared board; show the user the exact changes (the `--dry-run` output, always, even for one card) and wait for a yes. Never assign someone without the user's OK.
- **Draft cards, not issues.** `add` creates drafts so nobody gets notification emails. Do not convert drafts to issues unless the user asks.
- **Never delete or archive cards** unless the user asks for that card by name.
- **Points are an estimate.** They come from `config.points` (Size → points); say so when you quote velocity. A card counts as done in the iteration where the mirror first saw it done; one finished after its iteration closed counts for the iteration it is in then.
- **The mirror can be stale.** The report prints its age; sync before a decision.
- Follow the repository's own rules for card content (language, terminology, prefixes) when writing a card body.
