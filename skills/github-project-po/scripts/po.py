#!/usr/bin/env python3
"""Product Owner helper for a GitHub Project (v2).

Keeps a local mirror of the Project under <repo>/.po/ so planning reads
local files instead of the API, records what changed between syncs (GitHub
keeps no history of field changes), and closes each iteration with its real
result (committed, done, carried over) on the first sync after it ends.

Commands:
  init    --owner OWNER --number N   write .po/config.json from the Project's fields
  sync                               fetch every item, update the mirror, append changes to log.md
  report  [--iteration current|previous|all|TITLE]
                                     velocity, carry-over, per-person load, aging, blocked items
  show    KEY                        print one item from the mirror (KEY = "BACK-14", title prefix or item id)
  set     KEY [--status S] [--iteration I] [--size Z] [--assignee LOGIN ...]
              [--unassign LOGIN ...] [--field NAME=VALUE ...] [--dry-run]
  add     --title T --body-file F [--status S] [--iteration I] [--size Z]
              [--assignee LOGIN ...] [--field NAME=VALUE ...] [--dry-run]

Only `set` and `add` write to GitHub. They create draft items, never issues,
so nobody gets a notification email.

Needs: gh (authenticated with the `project` scope) and Python 3.9+.
"""

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

PO_DIR = ".po"
DEFAULT_POINTS = {"XS": 1, "S": 2, "M": 3, "L": 5, "XL": 8}
STATUS_HINTS = {
    "done": ("done", "concluído", "concluido", "closed", "fechado"),
    "doing": ("in progress", "in review", "em andamento", "em revisão", "em revisao", "review", "doing"),
    "ready": ("ready", "pronto para começar", "a fazer (pronto)", "todo ready"),
}
KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]*-\d+)\b")


# --------------------------------------------------------------------------- gh


def gql(query, allow_not_found=False, **variables):
    payload = json.dumps({"query": query, "variables": variables})
    proc = subprocess.run(["gh", "api", "graphql", "--input", "-"], input=payload, capture_output=True, text=True)
    out = json.loads(proc.stdout or "{}")
    errors = out.get("errors") or []
    if allow_not_found and errors and all(e.get("type") == "NOT_FOUND" for e in errors):
        return out.get("data") or {}
    if proc.returncode or errors:
        sys.exit("GitHub GraphQL error: %s %s" % (proc.stderr.strip(), errors))
    return out["data"]


# ----------------------------------------------------------------------- paths


def git(*args):
    return subprocess.run(["git"] + list(args), capture_output=True, text=True)


def repo_root():
    proc = git("rev-parse", "--show-toplevel")
    return Path(proc.stdout.strip()) if proc.returncode == 0 else Path.cwd()


def po_dir():
    return repo_root() / PO_DIR


def load_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load_config():
    cfg = load_json(po_dir() / "config.json")
    if not cfg:
        sys.exit("No %s/config.json here. Run: po.py init --owner OWNER --number N" % PO_DIR)
    return cfg


def exclude_from_git(root):
    """Keep the mirror out of git without touching the shared .gitignore (works in worktrees too)."""
    proc = git("-C", str(root), "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if proc.returncode:
        return
    exclude = Path(proc.stdout.strip())
    exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if PO_DIR + "/" not in lines:
        lines.append(PO_DIR + "/")
        exclude.write_text("\n".join(lines) + "\n")


def today():
    """One notion of "today" for every date comparison: the local calendar date."""
    return dt.date.today()


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def parse_ts(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


# ------------------------------------------------------------------------ init

PROJECT_FIELDS = """
  id title url
  fields(first:50) { nodes {
    __typename
    ... on ProjectV2FieldCommon { id name dataType }
    ... on ProjectV2SingleSelectField { options { id name } }
    ... on ProjectV2IterationField { configuration {
      iterations { id title startDate duration }
      completedIterations { id title startDate duration }
    } }
  } }
"""
PROJECT_QUERY = (
    "query($owner:String!, $number:Int!) { repositoryOwner(login:$owner) {"
    " ... on ProjectV2Owner { projectV2(number:$number) {" + PROJECT_FIELDS + "} } } }"
)


def fetch_project(owner, number):
    data = gql(PROJECT_QUERY, allow_not_found=True, owner=owner, number=number)
    project = ((data.get("repositoryOwner") or {}).get("projectV2"))
    if project is None:
        sys.exit("Project %s/%s not found (does gh have the `project` scope?)" % (owner, number))
    return project


def describe_fields(project):
    fields = {}
    for f in project["fields"]["nodes"]:
        if not f.get("id"):
            continue
        entry = {"id": f["id"], "type": f["dataType"]}
        if "options" in f:
            entry["options"] = {o["name"]: o["id"] for o in f["options"]}
        if "configuration" in f:
            conf = f["configuration"]
            its = [dict(i, completed=False) for i in conf["iterations"]]
            its += [dict(i, completed=True) for i in conf["completedIterations"]]
            entry["iterations"] = sorted(its, key=lambda i: i["startDate"])
        fields[f["name"]] = entry
    return fields


def guess_statuses(options):
    found = {kind: [] for kind in STATUS_HINTS}
    for name in options:
        low = name.lower()
        for kind, hints in STATUS_HINTS.items():
            if low in hints:
                found[kind].append(name)
    return found


def cmd_init(args):
    root = repo_root()
    project = fetch_project(args.owner, args.number)
    fields = describe_fields(project)
    status_field = next((n for n in fields if n.lower() == "status"), "Status")
    size_field = next((n for n in fields if n.lower() in ("size", "tamanho")), None)
    points = DEFAULT_POINTS
    if size_field and "options" in fields[size_field]:
        points = {name: DEFAULT_POINTS.get(name, 1) for name in fields[size_field]["options"]}
    cfg = load_json(root / PO_DIR / "config.json", {}) or {}
    cfg.update(
        {
            "owner": args.owner,
            "number": args.number,
            "project_id": project["id"],
            "title": project["title"],
            "url": project["url"],
            "status_field": status_field,
            "size_field": size_field,
            "iteration_field": next((n for n, f in fields.items() if f["type"] == "ITERATION"), None),
        }
    )
    cfg.setdefault("statuses", guess_statuses(fields.get(status_field, {}).get("options", {})))
    cfg.setdefault("points", points)
    cfg.setdefault("language", "pt-BR")
    cfg.setdefault("people", {})
    cfg.setdefault("roadmap", None)
    cfg.setdefault("stale_days", 3)
    write_json(root / PO_DIR / "config.json", cfg)
    write_json(root / PO_DIR / "fields.json", fields)
    exclude_from_git(root)
    print("Wrote %s/config.json for '%s' (%s)" % (PO_DIR, project["title"], project["url"]))
    print("Statuses: %s" % json.dumps(cfg["statuses"], ensure_ascii=False))
    print("Check `statuses`, then fill `people` (login -> name) and `roadmap` (path) by hand.")


# ------------------------------------------------------------------------ sync

ITEMS_QUERY = """
query($id:ID!, $after:String) {
  node(id:$id) { ... on ProjectV2 {
    items(first:100, after:$after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id type isArchived createdAt updatedAt
        content {
          __typename
          ... on DraftIssue { id title body assignees(first:20) { nodes { login } } }
          ... on Issue { id number url title body state stateReason assignees(first:20) { nodes { login } } }
          ... on PullRequest { id number url title body state assignees(first:20) { nodes { login } } }
        }
        fieldValues(first:30) { nodes {
          __typename
          ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldIterationValue { title field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2FieldCommon { name } } }
          ... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2FieldCommon { name } } }
        } }
      }
    }
  } }
}
"""

SKIP_FIELDS = {"Title", "Assignees", "Labels", "Linked pull requests", "Milestone", "Repository", "Reviewers", "Parent issue", "Sub-issues progress"}


def item_key(title):
    m = KEY_RE.match(title or "")
    return m.group(1) if m else None


def normalize_item(node):
    content = node.get("content") or {}
    fields = {}
    for v in node["fieldValues"]["nodes"]:
        name = ((v or {}).get("field") or {}).get("name")
        if not name or name in SKIP_FIELDS:
            continue
        for attr in ("name", "title", "text", "number", "date"):
            if attr in v:
                fields[name] = v[attr]
                break
    title = content.get("title", "")
    body = content.get("body") or ""
    key = item_key(title)
    section = re.search(r"##\s*(Depende de|Depends on)\s*\n(.*?)(\n##|\Z)", body, re.S | re.I)
    deps = sorted(set(KEY_RE.findall(section.group(2)))) if section else []
    if key:
        deps = [d for d in deps if d != key]
    return {
        "id": node["id"],
        "key": key,
        "type": node["type"],
        "title": title,
        "url": content.get("url"),
        "state": content.get("state"),
        "state_reason": content.get("stateReason"),
        "archived": node["isArchived"],
        "assignees": sorted(a["login"] for a in (content.get("assignees") or {}).get("nodes", [])),
        "fields": fields,
        "depends_on": deps,
        "subtasks_total": len(re.findall(r"^\s*- \[[ xX]\]", body, re.M)),
        "subtasks_done": len(re.findall(r"^\s*- \[[xX]\]", body, re.M)),
        "body": body,
        "created_at": node["createdAt"],
        "updated_at": node["updatedAt"],
    }


def fetch_items(project_id):
    items, after = [], None
    while True:
        page = gql(ITEMS_QUERY, id=project_id, after=after)["node"]["items"]
        items.extend(normalize_item(n) for n in page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return items
        after = page["pageInfo"]["endCursor"]


def status_kind(item, cfg):
    st = item["fields"].get(cfg["status_field"]) or ""
    for kind in ("done", "doing", "ready"):
        if st in cfg.get("statuses", {}).get(kind, []) or st.lower() in STATUS_HINTS[kind]:
            return kind
    if item.get("state") == "MERGED" or (item.get("state") == "CLOSED" and item.get("state_reason") in (None, "COMPLETED")):
        return "done"
    return "todo"


def is_done(item, cfg):
    return status_kind(item, cfg) == "done"


def carry_tracking(old, new, cfg):
    """Keep, per item, what one snapshot cannot show: when it entered its status,
    every iteration it belonged to, and in which iteration it was finished."""
    it_field = cfg.get("iteration_field")
    prev = {i["id"]: i for i in (old or {}).get("items", [])}
    for it in new["items"]:
        p = prev.get(it["id"])
        cur_status = it["fields"].get(cfg["status_field"])
        cur_iter = it["fields"].get(it_field)
        if p and p["fields"].get(cfg["status_field"]) == cur_status and p.get("status_since"):
            it["status_since"] = p["status_since"]
        else:
            it["status_since"] = new["synced_at"] if old else it["updated_at"]
        hist = list(p.get("iteration_history", [])) if p else []
        if cur_iter and cur_iter not in hist:
            hist.append(cur_iter)
        it["iteration_history"] = hist
        if is_done(it, cfg):
            # Finished where it sat when we first saw it done; kept even if moved later.
            it["done_in"] = (p or {}).get("done_in") if p and is_done(p, cfg) else cur_iter
            it["done_at"] = (p or {}).get("done_at") if p and is_done(p, cfg) else (new["synced_at"] if old else it["updated_at"])
        else:
            it["done_in"], it["done_at"] = None, None


def label(item):
    return item["key"] or item["title"][:50]


def diff_snapshots(old, new):
    """What changed between two syncs, one line per change."""
    if not old:
        return []
    changes = []
    old_items = {i["id"]: i for i in old.get("items", [])}
    new_items = {i["id"]: i for i in new["items"]}
    for iid, it in new_items.items():
        prev = old_items.get(iid)
        if prev is None:
            changes.append("+ %s" % it["title"])
            continue
        for name in sorted(set(prev["fields"]) | set(it["fields"])):
            a, b = prev["fields"].get(name), it["fields"].get(name)
            if a != b:
                changes.append("~ %s · %s: %s → %s" % (label(it), name, a or "—", b or "—"))
        if prev["assignees"] != it["assignees"]:
            changes.append("~ %s · responsáveis: %s → %s" % (label(it), ", ".join(prev["assignees"]) or "—", ", ".join(it["assignees"]) or "—"))
        if prev["title"] != it["title"]:
            changes.append("~ %s · título: %s → %s" % (label(it), prev["title"], it["title"]))
        if (prev["subtasks_done"], prev["subtasks_total"]) != (it["subtasks_done"], it["subtasks_total"]):
            changes.append("~ %s · subtarefas: %d/%d → %d/%d" % (label(it), prev["subtasks_done"], prev["subtasks_total"], it["subtasks_done"], it["subtasks_total"]))
        if prev["archived"] != it["archived"]:
            changes.append("~ %s · %s" % (label(it), "arquivado" if it["archived"] else "desarquivado"))
    for iid, it in old_items.items():
        if iid not in new_items:
            changes.append("- %s (removido do Project)" % it["title"])
    return changes


def iteration_end(itn):
    return dt.date.fromisoformat(itn["startDate"]) + dt.timedelta(days=itn["duration"])


def iteration_result(snap, cfg, title):
    """Committed = every item that was ever in the iteration (archived included);
    done = finished while in it; carried = committed, not finished there."""
    committed = [i for i in snap["items"] if title in i.get("iteration_history", [])]
    done = [i for i in committed if i.get("done_in") == title]
    carried = [i for i in committed if i.get("done_in") != title]
    pts = lambda items: sum(points_of(i, cfg) for i in items)
    return {
        "committed": [label(i) for i in committed],
        "done": [label(i) for i in done],
        "carried": [{"item": label(i), "now": i["fields"].get(cfg.get("iteration_field")) or "sem iteração", "status": i["fields"].get(cfg["status_field"]) or "—"} for i in carried],
        "points": pts(committed),
        "done_points": pts(done),
    }


def close_iterations(root, snap, cfg, closed):
    """Freeze each completed iteration once, on the first sync that sees it completed."""
    notes = []
    for itn in snap["iterations"]:
        if not itn["completed"] or itn["title"] in closed:
            continue
        res = iteration_result(snap, cfg, itn["title"])
        res.update({"start": itn["startDate"], "end": (iteration_end(itn) - dt.timedelta(days=1)).isoformat(), "closed_at": snap["synced_at"]})
        closed[itn["title"]] = res
        notes.append("Iteração encerrada: %s · %d de %d pts concluídos · %d item(ns) ficaram para trás" % (itn["title"], res["done_points"], res["points"], len(res["carried"])))
    write_json(root / "iterations.json", closed)
    return notes


def cmd_sync(args):
    cfg = load_config()
    root = po_dir()
    project = fetch_project(cfg["owner"], cfg["number"])
    fields = describe_fields(project)
    snap = {
        "synced_at": now_utc().isoformat(),
        "project": {"title": project["title"], "url": project["url"]},
        "iterations": fields.get(cfg.get("iteration_field") or "", {}).get("iterations", []),
        "items": fetch_items(cfg["project_id"]),
    }
    old = load_json(root / "current.json")
    carry_tracking(old, snap, cfg)
    changes = diff_snapshots(old, snap)
    closed = load_json(root / "iterations.json", {}) or {}
    changes += close_iterations(root, snap, cfg, closed)

    write_json(root / "fields.json", fields)
    write_json(root / "current.json", snap)
    write_json(root / "history" / ("%s.json" % snap["synced_at"][:10]), snap)
    if changes or not old:
        log = root / "log.md"
        with open(log, "a", encoding="utf-8") as fh:
            if not log.stat().st_size:
                fh.write("# Log de mudanças do Project\n\nUma seção por sync que encontrou mudanças. Gerado por po.py sync.\n")
            fh.write("\n## %s\n\n" % snap["synced_at"].replace("T", " ")[:16])
            fh.write("\n".join("- " + c for c in changes) if changes else "- Primeiro sync: %d itens. O histórico começa aqui." % len(snap["items"]))
            fh.write("\n")
    write_board(root, snap, cfg)
    write_iteration_files(root, snap, cfg, closed)
    print("Synced %d items from '%s' at %s." % (len(snap["items"]), project["title"], snap["synced_at"]))
    if old:
        print("%d change(s) since %s%s" % (len(changes), old["synced_at"], ":" if changes else "."))
        for c in changes:
            print("  " + c)


# ---------------------------------------------------------------------- views


def points_of(item, cfg):
    size = item["fields"].get(cfg.get("size_field") or "")
    return cfg.get("points", {}).get(size, 0) if size else 0


def person(login, cfg):
    return cfg.get("people", {}).get(login, login)


def item_line(it, cfg):
    st = it["fields"].get(cfg["status_field"]) or "—"
    size = it["fields"].get(cfg.get("size_field") or "") or "—"
    who = ", ".join(person(a, cfg) for a in it["assignees"]) or "sem responsável"
    sub = " · %d/%d subtarefas" % (it["subtasks_done"], it["subtasks_total"]) if it["subtasks_total"] else ""
    arch = " (arquivado)" if it["archived"] else ""
    return "| %s%s | %s | %s | %s%s |" % (it["title"], arch, st, size, who, sub)


def write_board(root, snap, cfg):
    status = cfg["status_field"]
    it_field = cfg.get("iteration_field")
    lines = ["# Board · %s" % snap["project"]["title"], "", "Sync: %s · %s" % (snap["synced_at"], snap["project"]["url"]), ""]
    groups = {}
    for it in snap["items"]:
        if not it["archived"]:
            groups.setdefault(it["fields"].get(it_field) or "Sem iteração", []).append(it)
    order = [i["title"] for i in snap["iterations"]] + ["Sem iteração"]
    for name in sorted(groups, key=lambda n: order.index(n) if n in order else len(order)):
        items = sorted(groups[name], key=lambda i: (i["fields"].get(status) or "", i["title"]))
        lines += ["## %s (%d itens)" % (name, len(items)), "", "| Item | Status | Tamanho | Responsável |", "|---|---|---|---|"]
        lines += [item_line(it, cfg) for it in items]
        lines.append("")
    (root / "board.md").write_text("\n".join(lines), encoding="utf-8")


def open_iteration_items(snap, cfg, title):
    field = cfg.get("iteration_field")
    return [i for i in snap["items"] if i["fields"].get(field) == title]


def write_iteration_files(root, snap, cfg, closed):
    """Open iterations are rewritten every sync; a closed one is written once, from its frozen result."""
    folder = root / "iterations"
    folder.mkdir(exist_ok=True)
    by_label = {label(i): i for i in snap["items"]}
    for itn in snap["iterations"]:
        path = folder / ("%s %s.md" % (itn["startDate"], itn["title"]))
        end = (iteration_end(itn) - dt.timedelta(days=1)).isoformat()
        if itn["title"] in closed:
            res = closed[itn["title"]]
            if path.exists() and "(encerrada)" in path.read_text(encoding="utf-8"):
                continue
            lines = [
                "# %s · %s a %s (encerrada)" % (itn["title"], itn["startDate"], end),
                "",
                "Fechada no sync de %s. Concluído: %d de %d itens, %d de %d pontos." % (res["closed_at"], len(res["done"]), len(res["committed"]), res["done_points"], res["points"]),
                "",
                "## Concluído",
                "",
            ]
            lines += ["- %s" % by_label[k]["title"] if k in by_label else "- %s" % k for k in res["done"]] or ["- nada"]
            lines += ["", "## Ficou para trás", ""]
            lines += ["- %s · %s · agora em %s" % (c["item"], c["status"], c["now"]) for c in res["carried"]] or ["- nada"]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            continue
        items = open_iteration_items(snap, cfg, itn["title"])
        done = [i for i in items if is_done(i, cfg)]
        lines = [
            "# %s · %s a %s" % (itn["title"], itn["startDate"], end),
            "",
            "Estado em %s. Concluído: %d de %d itens, %d de %d pontos." % (snap["synced_at"], len(done), len(items), sum(points_of(i, cfg) for i in done), sum(points_of(i, cfg) for i in items)),
            "",
            "| Item | Status | Tamanho | Responsável |",
            "|---|---|---|---|",
        ]
        lines += [item_line(i, cfg) for i in sorted(items, key=lambda i: i["title"])]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- report


def current_iteration(snap):
    d = today()
    return next((i for i in snap["iterations"] if dt.date.fromisoformat(i["startDate"]) <= d < iteration_end(i)), None)


def pick_iterations(snap, which):
    its = snap["iterations"]
    cur = current_iteration(snap)
    if which == "all":
        return [i for i in its if dt.date.fromisoformat(i["startDate"]) <= today()]
    if which == "current":
        return [cur] if cur else []
    if which == "previous":
        past = [i for i in its if iteration_end(i) <= today()]
        return past[-1:]
    return [i for i in its if i["title"].lower() == which.lower()]


def cmd_report(args):
    cfg = load_config()
    root = po_dir()
    snap = load_json(root / "current.json")
    if not snap:
        sys.exit("No mirror yet. Run: po.py sync")
    closed = load_json(root / "iterations.json", {}) or {}
    status = cfg["status_field"]
    age = now_utc() - parse_ts(snap["synced_at"])
    print("# Relatório PO · %s" % snap["project"]["title"])
    print("Mirror de %s (%s atrás). Rode `po.py sync` antes se precisar do estado de agora." % (snap["synced_at"], str(age).split(".")[0]))
    first = min((i.get("status_since") or snap["synced_at"] for i in snap["items"]), default=snap["synced_at"])
    print("Pontos vêm do tamanho (%s): são estimativa.\n" % ", ".join("%s=%s" % kv for kv in cfg.get("points", {}).items()))

    print("## Velocidade por iteração\n")
    print("| Iteração | Início | Itens | Pontos | Concluído (pts) | % | Ficaram para trás |")
    print("|---|---|---|---|---|---|---|")
    for itn in snap["iterations"]:
        if dt.date.fromisoformat(itn["startDate"]) > today():
            continue
        if itn["title"] in closed:
            r = closed[itn["title"]]
            n, pts, done, carried, tag = len(r["committed"]), r["points"], r["done_points"], str(len(r["carried"])), " (encerrada)"
        else:
            r = iteration_result(snap, cfg, itn["title"])
            n, pts, done, carried, tag = len(r["committed"]), r["points"], r["done_points"], "—", " (em curso)" if not itn["completed"] else " (encerrada antes do mirror)"
        pct = "%d%%" % (100 * done / pts) if pts else "—"
        print("| %s%s | %s | %d | %d | %d | %s | %s |" % (itn["title"], tag, itn["startDate"], n, pts, done, pct, carried))
    if not closed:
        print("\nAinda nenhuma iteração encerrada com o mirror ativo: não há velocidade passada confiável.")
    print()

    targets = pick_iterations(snap, args.iteration)
    if not targets:
        print("Nenhuma iteração encontrada para '%s'.\n" % args.iteration)
    by_key = {i["key"]: i for i in snap["items"] if i["key"]}
    for itn in targets:
        if itn["title"] in closed:
            r = closed[itn["title"]]
            print("## %s · %s a %s (encerrada)\n" % (itn["title"], r["start"], r["end"]))
            print("Concluído: %d de %d itens, %d de %d pontos.\n" % (len(r["done"]), len(r["committed"]), r["done_points"], r["points"]))
            print("### Ficou para trás\n")
            for c in r["carried"] or []:
                print("- %s · %s · agora em %s" % (c["item"], c["status"], c["now"]))
            if not r["carried"]:
                print("- nada")
            print()
            continue
        items = [i for i in open_iteration_items(snap, cfg, itn["title"]) if not i["archived"] or is_done(i, cfg)]
        left = (iteration_end(itn) - today()).days
        print("## %s · %s (%d dia(s) restantes)\n" % (itn["title"], itn["startDate"], max(left, 0)))

        print("### Por pessoa\n")
        print("| Pessoa | Itens | Pontos | Concluído | Em andamento | Ready | A fazer |")
        print("|---|---|---|---|---|---|---|")
        logins = sorted(set(cfg.get("people", {})) | {a for i in items for a in i["assignees"]})
        for login in logins + [""]:
            mine = [i for i in items if (login in i["assignees"]) or (not login and not i["assignees"])]
            if not mine and not login:
                continue
            kinds = [status_kind(i, cfg) for i in mine]
            print("| %s | %d | %d | %d | %d | %d | %d |" % (person(login, cfg) if login else "sem responsável", len(mine), sum(points_of(i, cfg) for i in mine), kinds.count("done"), kinds.count("doing"), kinds.count("ready"), kinds.count("todo")))
        print()

        open_items = [i for i in items if not is_done(i, cfg)]
        stale = []
        for i in open_items:
            days = (now_utc() - parse_ts(i["status_since"])).days
            if status_kind(i, cfg) == "doing" and days >= cfg.get("stale_days", 3):
                stale.append((days, i))
        if stale:
            print("### Parado no mesmo status há %d+ dias\n" % cfg.get("stale_days", 3))
            if parse_ts(first) >= parse_ts(snap["synced_at"]) - dt.timedelta(days=cfg.get("stale_days", 3)):
                print("(o mirror é recente: a idade usa a última edição do card, não a entrada no status)\n")
            for days, i in sorted(stale, key=lambda x: -x[0]):
                print("- %s · %s há %d dia(s)" % (i["title"], i["fields"].get(status), days))
            print()

        blocked, waiting = [], []
        for i in open_items:
            pending = [d for d in i["depends_on"] if d in by_key and not is_done(by_key[d], cfg)]
            if pending:
                (blocked if status_kind(i, cfg) == "doing" else waiting).append((i, pending))
        if blocked:
            print("### Atenção: em andamento com dependência aberta\n")
            for i, pending in blocked:
                print("- %s (%s) ← %s" % (i["title"], i["fields"].get(status), ", ".join(pending)))
            print()
        if waiting:
            print("### Esperando dependências (%d)\n" % len(waiting))
            for i, pending in waiting:
                print("- %s (%s) ← %s" % (i["key"] or i["title"], i["fields"].get(status) or "—", ", ".join(pending)))
            print()

        no_size = [i for i in items if not i["fields"].get(cfg.get("size_field") or "")]
        unassigned = [i for i in items if not i["assignees"]]
        done_open = [i for i in items if is_done(i, cfg) and i["subtasks_done"] < i["subtasks_total"]]
        if no_size or unassigned or done_open:
            print("### Higiene\n")
            for i in no_size:
                print("- sem tamanho: %s" % i["title"])
            for i in unassigned:
                print("- sem responsável: %s" % i["title"])
            for i in done_open:
                print("- concluído com subtarefas abertas (%d/%d): %s" % (i["subtasks_done"], i["subtasks_total"], i["title"]))
            print()

    # Pull model: what each person can start next, with every dependency done.
    print("## Próximo a puxar (Ready sem dependência aberta)\n")
    ready = [i for i in snap["items"] if not i["archived"] and status_kind(i, cfg) == "ready"]
    pending = lambda i: [d for d in i["depends_on"] if d in by_key and not is_done(by_key[d], cfg)]
    logins = sorted(set(cfg.get("people", {})) | {a for i in snap["items"] for a in i["assignees"]})
    for login in logins:
        mine = [i for i in ready if login in i["assignees"]]
        free = [i["title"] for i in mine if not pending(i)]
        stuck = ["%s (espera %s)" % (i["key"] or i["title"], ", ".join(pending(i))) for i in mine if pending(i)]
        line = "; ".join(free) if free else "NADA puxável"
        if stuck:
            line += " · Ready mas bloqueado: " + "; ".join(stuck)
        print("- %s: %s" % (person(login, cfg), line))
    nobody = [i["title"] for i in ready if not i["assignees"]]
    if nobody:
        print("- sem responsável: %s" % "; ".join(nobody))


def find_item(snap, key):
    items = snap["items"]
    exact = [i for i in items if i["id"] == key or i["key"] == key]
    if exact:
        return exact[0]
    pref = [i for i in items if i["title"].lower().startswith(key.lower())]
    if len(pref) == 1:
        return pref[0]
    sys.exit("No single item matches '%s' (%d matches)." % (key, len(pref)))


def cmd_show(args):
    snap = load_json(po_dir() / "current.json")
    if not snap:
        sys.exit("No mirror yet. Run: po.py sync")
    it = find_item(snap, args.key)
    print(json.dumps(dict((k, v) for k, v in it.items() if k != "body"), ensure_ascii=False, indent=1))
    print("\n" + it["body"])


# ---------------------------------------------------------------------- write

SET_VALUE = """
mutation($p:ID!, $i:ID!, $f:ID!, $v:ProjectV2FieldValue!) {
  updateProjectV2ItemFieldValue(input:{projectId:$p, itemId:$i, fieldId:$f, value:$v}) { projectV2Item { id } }
}
"""
CLEAR_VALUE = """
mutation($p:ID!, $i:ID!, $f:ID!) {
  clearProjectV2ItemFieldValue(input:{projectId:$p, itemId:$i, fieldId:$f}) { projectV2Item { id } }
}
"""


def unique_match(names, value):
    low = value.lower()
    for test in (lambda n: n.lower() == low, lambda n: n.lower().startswith(low), lambda n: low in n.lower()):
        match = [n for n in names if test(n)]
        if match:
            return match if len(match) == 1 else match
    return []


def resolve_value(fields, name, value):
    """Return (field id, GraphQL value or None to clear, resolved display name)."""
    if not name or name not in fields:
        sys.exit("Unknown field '%s'. Fields: %s" % (name, ", ".join(sorted(fields))))
    f = fields[name]
    if value == "":
        return f["id"], None, "(limpar)"
    if "options" in f or "iterations" in f:
        names = list(f["options"]) if "options" in f else [i["title"] for i in f["iterations"] if not i["completed"]]
        match = unique_match(names, value)
        if len(match) != 1:
            sys.exit("'%s' does not match exactly one option of %s: %s" % (value, name, ", ".join(names)))
        if "options" in f:
            return f["id"], {"singleSelectOptionId": f["options"][match[0]]}, match[0]
        it = next(i for i in f["iterations"] if i["title"] == match[0])
        return f["id"], {"iterationId": it["id"]}, match[0]
    if f["type"] == "NUMBER":
        return f["id"], {"number": float(value)}, value
    if f["type"] == "DATE":
        return f["id"], {"date": value}, value
    return f["id"], {"text": value}, value


def user_ids(logins):
    ids = {}
    for login in logins:
        data = gql("query($l:String!){ user(login:$l){ id } }", allow_not_found=True, l=login)
        if not data.get("user"):
            sys.exit("GitHub user '%s' not found." % login)
        ids[login] = data["user"]["id"]
    return ids


def planned_changes(args, cfg, fields):
    """Resolve every field change up front so a bad name fails before any write."""
    raw = []
    if args.status:
        raw.append((cfg["status_field"], args.status))
    if args.iteration:
        raw.append((cfg["iteration_field"], args.iteration))
    if args.size:
        raw.append((cfg["size_field"], args.size))
    for pair in args.field or []:
        if "=" not in pair:
            sys.exit("--field takes NAME=VALUE, got '%s'" % pair)
        raw.append(tuple(pair.split("=", 1)))
    return [(name,) + resolve_value(fields, name, value) for name, value in raw]


def write_fields(cfg, item_id, changes):
    for _name, fid, val, _shown in changes:
        if val is None:
            gql(CLEAR_VALUE, p=cfg["project_id"], i=item_id, f=fid)
        else:
            gql(SET_VALUE, p=cfg["project_id"], i=item_id, f=fid, v=val)


def print_plan(changes, assignees_line):
    for name, _fid, _val, shown in changes:
        print("  %s = %s" % (name, shown))
    if assignees_line is not None:
        print("  responsáveis = %s" % assignees_line)


CONTENT_QUERY = """
query($i:ID!){ node(id:$i){ ... on ProjectV2Item { content {
  __typename
  ... on DraftIssue { id assignees(first:20){ nodes { login } } }
  ... on Issue { id assignees(first:20){ nodes { login } } }
  ... on PullRequest { id assignees(first:20){ nodes { login } } }
} } } }
"""


def cmd_set(args):
    cfg = load_config()
    snap = load_json(po_dir() / "current.json")
    fields = load_json(po_dir() / "fields.json")
    it = find_item(snap, args.key)
    changes = planned_changes(args, cfg, fields)
    content = None
    new = None
    if args.assignee or args.unassign:
        # Live assignees, not the mirror's: someone may have changed them since the last sync.
        content = gql(CONTENT_QUERY, i=it["id"])["node"]["content"]
        live = sorted(a["login"] for a in content["assignees"]["nodes"])
        new = sorted((set(live) | set(args.assignee or [])) - set(args.unassign or []))
        ids = user_ids(sorted(set(new) | set(live)))
    print("%s%s" % ("[dry-run] " if args.dry_run else "", it["title"]))
    print_plan(changes, ", ".join(new) if new is not None else None)
    if args.dry_run:
        return
    write_fields(cfg, it["id"], changes)
    if new is not None:
        if content["__typename"] == "DraftIssue":
            gql("mutation($d:ID!,$a:[ID!]){ updateProjectV2DraftIssue(input:{draftIssueId:$d, assigneeIds:$a}){ draftIssue { id } } }", d=content["id"], a=[ids[l] for l in new])
        else:
            add = [ids[l] for l in new if l not in live]
            rem = [ids[l] for l in live if l not in new]
            if add:
                gql("mutation($i:ID!,$a:[ID!]!){ addAssigneesToAssignable(input:{assignableId:$i, assigneeIds:$a}){ clientMutationId } }", i=content["id"], a=add)
            if rem:
                gql("mutation($i:ID!,$a:[ID!]!){ removeAssigneesFromAssignable(input:{assignableId:$i, assigneeIds:$a}){ clientMutationId } }", i=content["id"], a=rem)
    print("Done. Run `po.py sync` to refresh the mirror.")


def cmd_add(args):
    cfg = load_config()
    fields = load_json(po_dir() / "fields.json")
    body = Path(args.body_file).read_text(encoding="utf-8")
    changes = planned_changes(args, cfg, fields)
    ids = user_ids(args.assignee or [])
    print("%sdraft: %s" % ("[dry-run] " if args.dry_run else "", args.title))
    print_plan(changes, ", ".join(args.assignee or []) or "—")
    if args.dry_run:
        return
    item = gql(
        "mutation($p:ID!,$t:String!,$b:String!,$a:[ID!]){ addProjectV2DraftIssue(input:{projectId:$p, title:$t, body:$b, assigneeIds:$a}){ projectItem { id } } }",
        p=cfg["project_id"], t=args.title, b=body, a=list(ids.values()),
    )["addProjectV2DraftIssue"]["projectItem"]["id"]
    write_fields(cfg, item, changes)
    print("Created %s. Run `po.py sync` to refresh the mirror." % item)


# ------------------------------------------------------------------------ cli


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--owner", required=True)
    p.add_argument("--number", required=True, type=int)
    p.set_defaults(fn=cmd_init)

    sub.add_parser("sync").set_defaults(fn=cmd_sync)

    p = sub.add_parser("report")
    p.add_argument("--iteration", default="current", help="current (default), previous, all, or an iteration title")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("show")
    p.add_argument("key")
    p.set_defaults(fn=cmd_show)

    for name, fn in (("set", cmd_set), ("add", cmd_add)):
        p = sub.add_parser(name)
        if name == "set":
            p.add_argument("key")
            p.add_argument("--unassign", action="append")
        else:
            p.add_argument("--title", required=True)
            p.add_argument("--body-file", required=True)
        p.add_argument("--status")
        p.add_argument("--iteration")
        p.add_argument("--size")
        p.add_argument("--assignee", action="append")
        p.add_argument("--field", action="append", help="NAME=VALUE, e.g. Fase='Fase 1'; NAME= clears the field")
        p.add_argument("--dry-run", action="store_true")
        p.set_defaults(fn=fn)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
