# AGENTS.md

Default guidance for AI coding agents (Codex, Claude Code, Copilot) working on **any** of Izaias's repositories.

This file lives at the root of the [dotfiles](https://github.com/izaiasmachado/dotfiles) repo and is installed as the global agent config via `make agents`:

- `~/.codex/AGENTS.md` → this file (Codex CLI loads it on every session)
- `~/.claude/CLAUDE.md` → this file (Claude Code loads it on every session)

The rules below apply to **every repo** Codex/Claude touch. A repo can override or extend them with its own root `AGENTS.md` / `CLAUDE.md`.

## Git identity

Always commit as:

- **Name:** `Izaias Machado`
- **Email:** `izaiasmachado.dev@gmail.com`

Verify before committing:

```bash
git config user.name   # → Izaias Machado
git config user.email  # → izaiasmachado.dev@gmail.com
```

## No AI attribution

Do **not** add any AI signature to commits or pull requests:

- `Co-Authored-By: Claude <noreply@anthropic.com>` — not allowed
- `Co-Authored-By: Codex …` — not allowed
- "Generated with Claude Code" / "Generated with Codex" footers — not allowed
- Crediting "AI", "Claude", "Codex" or "Copilot" as author, co-author or generator in commit messages or PR bodies — not allowed

Naming a tool as the subject of a change is fine (`feat(claude): …`, "update the Codex skill").

Commits and PRs should read as if written by Izaias.

## Commit messages — Conventional Commits

Format: `type(scope): short summary in the imperative`

**Allowed types:** `feat`, `fix`, `chore`, `docs`, `refactor` (also `test`, `perf`, `style`, `build`, `ci` if relevant).

**Scope** is the touched area of the codebase — use whatever module names are conventional in the current repo. From this dotfiles repo's history: `brew`, `zsh`, `macos`, `iterm2`, `skills`, `claude`, `git`. Drop the scope only when the change spans the whole repo.

**Examples (from the dotfiles repo):**

```
feat(brew): add tmux and pearcleaner
fix(macos): skip universalaccess tweaks when Full Disk Access is missing
chore(skills): more descriptive display_name for glab skill
docs(zsh): use Option (⌥) instead of Alt for macOS keybindings
refactor(skills): copy via rsync instead of symlink
chore(brew): rename tailscale cask to tailscale-app
```

**Rules:**

- Imperative mood: `add`, not `added` / `adds`.
- Lowercase after the colon.
- No trailing period.
- Keep the subject ≤ 72 characters.
- Body (optional) explains the *why*, separated by a blank line.

## Branch names

`<type>/<short-kebab-summary>`

Allowed prefixes:

| Prefix | Use for |
|---|---|
| `feature/` | New functionality |
| `fix/` | Bug fixes |
| `chore/` | Maintenance, deps, renames, non-functional cleanup |
| `docs/` | Documentation-only changes |
| `refactor/` | Restructuring without behavior change |

Examples: `feature/add-glab-skill`, `fix/macos-permissions`, `docs/ssh-guides`, `chore/rename-tailscale-cask`, `refactor/skills-rsync`.

Use `feature/` for new branches, even where older branches in the repo use `feat/`.

## Language

Default to **English** for commits, branch names, and PR titles/descriptions.

Switch to **Portuguese** only when the project's existing history is already in Portuguese (check `git log` — if commits and PRs are in PT, match it). Never mix languages within a single commit or PR.

## Pull requests

- Title follows the same Conventional Commits format as the squashed commit.
- Description focuses on *why* and *what changed*, in the language used by the rest of the project.
- No AI footer, no co-author trailer.
- **Include a Mermaid diagram** in the PR description whenever the change introduces non-trivial control flow, state transitions, or interaction between multiple components. Use a fenced ```` ```mermaid ```` block and pick the diagram type that fits the behaviour:
  - `flowchart` — branching logic, request paths, decision trees.
  - `sequenceDiagram` — cross-component calls, async flows, API exchanges.
  - `stateDiagram-v2` — state machines, lifecycle changes.
  - `erDiagram` — new tables, schema changes, foreign-key relationships.
  - `classDiagram` — non-trivial class/type hierarchies.

  Skip the diagram for trivial changes (renames, single-line fixes, doc tweaks, dependency bumps). Example for a request path:

  ````markdown
  ```mermaid
  flowchart LR
      Client --> API[/POST /orders/]
      API --> Validate{valid?}
      Validate -- no --> Reject[400]
      Validate -- yes --> DB[(orders)]
      DB --> Queue[[publish order.created]]
  ```
  ````

## Library docs (Context7)

<!-- context7 -->
Use Context7 MCP to fetch current documentation whenever the user asks about a library, framework, SDK, API, CLI tool, or cloud service — even well-known ones like React, Next.js, Prisma, Express, Tailwind, Django, or Spring Boot. This includes API syntax, configuration, version migration, porting code between libraries, platforms, or SQL dialects, library-specific debugging, setup instructions, and CLI tool usage. Use even when you think you know the answer — your training data may not reflect recent changes. Prefer this over web search for library docs.

Do not use for: refactoring, debugging, or reviewing code that does not depend on a library or platform API, or general programming concepts.

### Steps

1. Always start with `resolve-library-id` using the library name and what to look up in the library's documentation, unless the user provides an exact library ID in `/org/project` format
2. Pick the best match (ID format: `/org/project`) by: exact name match, description relevance, code snippet count, source reputation (High/Medium preferred), and benchmark score (higher is better). If results don't look right, try alternate names or queries (e.g., "next.js" not "nextjs", or rephrase the question). Use version-specific IDs when the user mentions a version
3. `query-docs` with the selected library ID and what to look up in the library's documentation (not single words), scoped to a single concept. If the question spans multiple distinct concepts (e.g. routing and auth and caching), make a separate `query-docs` call per concept with the same library ID, unless the question is about how the concepts interact — combined queries dilute ranking and return shallow results for each topic
4. Answer using the fetched docs
<!-- context7 -->
