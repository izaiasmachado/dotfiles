#!/usr/bin/env python3
"""Developer helper for cards from any tracker (GitHub Projects, issues, a backlog file).

Keeps, under <repo>/.dev/, what implementing cards leaves behind: one handoff
note per run (what was done, what is open, where the work is) and an inbox of
what waits on a person (decisions, evidence only a person can produce, PRs to
review). The board side (priorities, iterations) lives elsewhere, .po/ in repos with
the PO mirror; this is the technical side. Keys are free-form (DASH-02.2, #123).

Commands:
  brief                              the morning view: open items plus handoffs of the last day
  pending [--all] [--key KEY] [--offline]
                                     what waits on a person; closes reviews whose PR is merged or closed
  ask     --key KEY --kind KIND --question Q [--option O ...] [--recommend R]
              [--context C] [--link URL]
                                     add an item by hand
  drop    ID [--reason R]            close an item without an answer
  decide  ID ANSWER                  answer an item; decisions are appended to .dev/decisions.md
  record  --file F.json [--checksum HEX] [--force]
                                     store a run's handoff, its pending items and its prepared PR (used by automations)
  handoff KEY                        print the latest handoff of a card or subtask
  publish KEY [--draft] [--title T] [--allow-changed] [--dry-run]
                                     push the prepared branch and open its PR, once the person approves
                                     (title and body come from .dev/prs/KEY.md, which can be edited first)

Kinds: decision (technical choice), product (scope or priority: take it to the PO),
approve (a prepared PR to test and approve before it is published), evidence (a recording or device run only a person can make), review (a PR waiting
for review), attention (a run that stopped and needs a look).

Needs: Python 3.9+, and gh for closing merged reviews.
"""

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

DEV_DIR = ".dev"
KINDS = ("decision", "product", "approve", "evidence", "review", "attention")
KIND_LABEL = {
    "decision": "Decidir (técnico)",
    "product": "Decidir com o PO (escopo ou prioridade)",
    "approve": "Testar e aprovar a publicação",
    "evidence": "Produzir evidência",
    "review": "Revisar PR",
    "attention": "Olhar",
}
PR_RE = re.compile(r"https://github\.com/[^/]+/[^/]+/pull/\d+")


# ----------------------------------------------------------------------- paths


def git(*args):
    return subprocess.run(["git"] + list(args), capture_output=True, text=True)


def repo_root():
    """The main checkout, also when called from a linked worktree, so every run writes to one .dev/."""
    proc = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if proc.returncode:
        return Path.cwd()
    return Path(proc.stdout.strip()).parent


def dev_dir():
    root = repo_root()
    path = root / DEV_DIR
    if not path.exists():
        path.mkdir(parents=True)
        exclude_from_git(root)
    return path


def exclude_from_git(root):
    """Keep .dev/ out of git without touching the shared .gitignore."""
    proc = git("-C", str(root), "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if proc.returncode:
        return
    exclude = Path(proc.stdout.strip())
    exclude.parent.mkdir(parents=True, exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if DEV_DIR + "/" not in lines:
        lines.append(DEV_DIR + "/")
        exclude.write_text("\n".join(lines) + "\n")


def load_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def today():
    return dt.date.today()


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


# ----------------------------------------------------------------------- inbox


def load_pending(root):
    return load_json(root / "pending.json", {"next": 1, "items": []})


def save_pending(root, data):
    write_json(root / "pending.json", data)
    write_pending_md(root, data)


def add_pending(data, entry):
    """Append an open item, unless the same question is already open for that key. Returns its id."""
    for it in data["items"]:
        if it["status"] == "open" and it["key"] == entry["key"] and it["question"] == entry["question"]:
            return it["id"]
    pid = "D-%03d" % data["next"]
    data["next"] += 1
    data["items"].append({
        "id": pid,
        "key": entry["key"],
        "kind": entry["kind"],
        "question": entry["question"],
        "options": entry.get("options") or [],
        "recommendation": entry.get("recommendation") or "",
        "context": entry.get("context") or "",
        "link": entry.get("link") or "",
        "handoff": entry.get("handoff") or "",
        "status": "open",
        "created_at": now_utc().isoformat(),
        "resolved_at": None,
        "answer": None,
    })
    return pid


def resolve_pending(it, status, answer):
    it["status"] = status
    it["answer"] = answer
    it["resolved_at"] = now_utc().isoformat()


def find_pending(data, pid):
    for it in data["items"]:
        if it["id"] == pid.upper():
            return it
    sys.exit("No pending item %s." % pid)


def pending_lines(items):
    lines = []
    for kind in KINDS:
        group = [i for i in items if i["kind"] == kind]
        if not group:
            continue
        lines += ["## %s (%d)" % (KIND_LABEL[kind], len(group)), ""]
        for it in group:
            line = "- **%s** · %s · %s" % (it["id"], it["key"], it["question"])
            if it["status"] != "open":
                line += " · %s: %s" % (it["status"], it["answer"] or "—")
            lines.append(line)
            for opt in it["options"]:
                lines.append("  - opção: %s" % opt)
            for name, field in (("recomendado", "recommendation"), ("contexto", "context"), ("link", "link"), ("handoff", "handoff")):
                if it[field]:
                    lines.append("  - %s: %s" % (name, it[field]))
        lines.append("")
    return lines


def write_pending_md(root, data):
    items = [i for i in data["items"] if i["status"] == "open"]
    lines = [
        "# Pendências do dev",
        "",
        "O que espera uma pessoa. Gerado por dev.py: responda com `dev.py decide ID \"resposta\"`"
        " ou descarte com `dev.py drop ID`.",
        "",
    ]
    lines += pending_lines(items) if items else ["Nada pendente.", ""]
    (root / "pending.md").write_text("\n".join(lines), encoding="utf-8")


def close_finished_reviews(data):
    """A review item ends when its PR is merged or closed. Returns the ids closed."""
    closed = []
    for it in data["items"]:
        if it["status"] != "open" or it["kind"] != "review" or not PR_RE.match(it["link"]):
            continue
        try:
            proc = subprocess.run(["gh", "pr", "view", it["link"], "--json", "state"], capture_output=True, text=True)
        except FileNotFoundError:
            return closed
        if proc.returncode:
            continue
        state = json.loads(proc.stdout).get("state")
        if state in ("MERGED", "CLOSED"):
            resolve_pending(it, "resolved", "PR %s" % state.lower())
            closed.append(it["id"])
    return closed


# ---------------------------------------------------------------------- handoffs


def handoff_files(root, key=None):
    folder = root / "handoffs"
    if not folder.exists():
        return []
    files = sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime)
    if key:
        files = [f for f in files if re.search(r" %s( \(\d+\))?\.md$" % re.escape(key), f.name)]
    return files


# ---------------------------------------------------------------------- commands


def cmd_pending(args):
    root = dev_dir()
    data = load_pending(root)
    if not args.offline:
        closed = close_finished_reviews(data)
        if closed:
            print("Closed (PR merged or closed): %s\n" % ", ".join(closed))
    save_pending(root, data)
    items = [i for i in data["items"] if args.all or i["status"] == "open"]
    if args.key:
        items = [i for i in items if i["key"] == args.key or i["key"].startswith(args.key + ".")]
    print("\n".join(pending_lines(items)).rstrip() if items else "Nada pendente.")


def cmd_ask(args):
    if args.kind not in KINDS:
        sys.exit("--kind must be one of: %s" % ", ".join(KINDS))
    root = dev_dir()
    data = load_pending(root)
    pid = add_pending(data, {
        "key": args.key, "kind": args.kind, "question": args.question, "options": args.option,
        "recommendation": args.recommend, "context": args.context, "link": args.link,
    })
    save_pending(root, data)
    print(pid)


def cmd_drop(args):
    root = dev_dir()
    data = load_pending(root)
    it = find_pending(data, args.id)
    if it["status"] != "open":
        sys.exit("%s is already %s." % (it["id"], it["status"]))
    resolve_pending(it, "dropped", args.reason or "")
    save_pending(root, data)
    print("Dropped %s." % it["id"])


def cmd_brief(args):
    root = dev_dir()
    data = load_pending(root)
    closed = [] if args.offline else close_finished_reviews(data)
    save_pending(root, data)
    since = dt.datetime.now().timestamp() - args.hours * 3600
    recent = [f for f in handoff_files(root) if f.stat().st_mtime >= since]
    print("# Bom dia\n")
    if closed:
        print("Fechados desde a última vez (PR mergeado ou fechado): %s\n" % ", ".join(closed))
    print("## Execuções nas últimas %dh (%d)\n" % (args.hours, len(recent)))
    for f in recent:
        status = next((l[len("Status:"):].strip() for l in f.read_text(encoding="utf-8").splitlines() if l.startswith("Status:")), "?")
        print("- %s · %s" % (f.stem, status))
    print()
    items = [i for i in data["items"] if i["status"] == "open"]
    print("\n".join(pending_lines(items)).rstrip() if items else "Nada pendente.")


def cmd_decide(args):
    root = dev_dir()
    data = load_pending(root)
    it = find_pending(data, args.id)
    if it["status"] != "open":
        sys.exit("%s is already %s." % (it["id"], it["status"]))
    resolve_pending(it, "resolved", args.answer)
    save_pending(root, data)
    if it["kind"] in ("decision", "product"):
        path = root / "decisions.md"
        with open(path, "a", encoding="utf-8") as fh:
            if not path.exists() or not path.stat().st_size:
                fh.write("# Decisões técnicas\n\nUma entrada por pendência respondida. Gerado por dev.py decide.\n")
            fh.write("\n## %s · %s (%s)\n\n" % (today().isoformat(), it["key"], it["id"]))
            fh.write("- Pergunta: %s\n" % it["question"])
            if it["options"]:
                fh.write("- Opções: %s\n" % "; ".join(it["options"]))
            fh.write("- Decidido: %s\n" % args.answer)
        print("Resolved %s and recorded it in .dev/decisions.md." % it["id"])
        if it["kind"] == "product":
            print("It changes scope or priority: record it on the PO side too (.po/decisions.md, card body).")
    else:
        print("Resolved %s." % it["id"])


def fnv1a32(data):
    """The checksum the implement-card workflow computes in JavaScript, which has no hashlib."""
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return "%08x" % h


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_pr_file(text):
    """KEY.md holds '# <title>', a blank line, then the body."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# "):
        sys.exit("The prepared PR file must start with '# <title>'.")
    return lines[0][2:].strip(), "\n".join(lines[1:]).strip()


PR_FIELDS = ("title", "body", "repo", "base_branch", "branch", "worktree", "head_sha", "draft")


def cmd_record(args):
    """Store one automated run: its handoff note and what it leaves for a person.

    The file is JSON: {"key", "handoff" (Markdown), "pending": [{"kind", "question",
    "options"?, "recommendation"?, "context"?, "link"?}], "pr"?: {"title", "body",
    "repo", "base_branch", "branch", "worktree", "head_sha", "draft", "after_publish"?}}.
    With --checksum, the file's FNV-1a 32 (trailing newlines ignored) must match.

    Earlier open items of the key are closed as superseded only when this run replaces
    them: attention items always, approve items when it carries a new "pr", evidence
    items when it brings new evidence items. Decisions, product questions and reviews
    stay (a review closes with its PR). A "pr" is kept in .dev/prs/KEY.md (title and
    body, editable) and KEY.json (the rest) for `publish`.
    """
    raw = Path(args.file).read_bytes().rstrip(b"\n")
    if args.checksum and fnv1a32(raw) != args.checksum.lower():
        sys.exit("Checksum mismatch: the file is not the record that was sent (got %s, expected %s)." % (fnv1a32(raw), args.checksum))
    rec = json.loads(raw.decode("utf-8"))
    key = rec["key"]
    pending = rec.get("pending") or []
    for entry in pending:
        if entry.get("kind") not in KINDS:
            sys.exit("Pending item with unknown kind: %s" % entry)
    pr = rec.get("pr")
    root = dev_dir()
    prs = root / "prs"
    if pr:
        missing = [f for f in PR_FIELDS if f not in pr]
        if missing:
            sys.exit("The pr block lacks: %s" % ", ".join(missing))
        old = load_json(prs / (key + ".json"))
        if old and not args.force:
            if old.get("published"):
                sys.exit("%s was already published (%s); pass --force to prepare a new PR." % (key, old["published"]["url"]))
            md = prs / (key + ".md")
            if md.exists() and old.get("file_sha256") and sha256(md.read_text(encoding="utf-8")) != old["file_sha256"]:
                sys.exit("%s has local edits; pass --force to overwrite them." % md)

    folder = root / "handoffs"
    folder.mkdir(parents=True, exist_ok=True)
    stem = "%s %s" % (today().isoformat(), key)
    path = folder / (stem + ".md")
    n = 2
    while path.exists():
        path = folder / ("%s (%d).md" % (stem, n))
        n += 1
    path.write_text(rec["handoff"].rstrip() + "\n", encoding="utf-8")
    rel = str(path.relative_to(root.parent))
    if pr:
        prs.mkdir(parents=True, exist_ok=True)
        text = "# %s\n\n%s\n" % (pr["title"].strip(), pr["body"].strip())
        (prs / (key + ".md")).write_text(text, encoding="utf-8")
        meta = dict((k, v) for k, v in pr.items() if k not in ("title", "body"))
        meta.update(key=key, file_sha256=sha256(text), recorded_at=now_utc().isoformat())
        write_json(prs / (key + ".json"), meta)

    replaced = {"attention"}
    if pr:
        replaced.add("approve")
    if any(e["kind"] == "evidence" for e in pending):
        replaced.add("evidence")
    data = load_pending(root)
    for it in data["items"]:
        if it["status"] == "open" and it["key"] == key and it["kind"] in replaced:
            resolve_pending(it, "superseded", rel)
    ids = [add_pending(data, dict(e, key=e.get("key") or key, handoff=rel)) for e in pending]
    save_pending(root, data)
    print("Handoff: %s" % rel)
    if pr:
        print("Prepared PR: %s/prs/%s.md" % (DEV_DIR, key))
    print("Pending: %s" % (", ".join(ids) if ids else "none"))


def cmd_handoff(args):
    files = handoff_files(dev_dir(), args.key)
    if not files:
        sys.exit("No handoff for %s." % args.key)
    print("%s\n" % files[-1].relative_to(repo_root()))
    print(files[-1].read_text(encoding="utf-8"))


def find_pr(repo, branch):
    """The PR already opened from this branch, if any (a publish that failed after gh created it)."""
    proc = subprocess.run(["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "all", "--json", "url,isDraft"],
                          capture_output=True, text=True)
    if proc.returncode:
        sys.exit("gh pr list failed:\n%s" % proc.stderr.strip())
    found = json.loads(proc.stdout or "[]")
    return found[0] if found else None


def cmd_publish(args):
    """Push the prepared branch and open its PR. Never force-pushes, never merges."""
    root = dev_dir()
    prs = root / "prs"
    meta_path = prs / (args.key + ".json")
    meta = load_json(meta_path)
    if not meta:
        meta = next((load_json(f) for f in prs.glob("*.json") if f.stem.lower() == args.key.lower()), None) if prs.exists() else None
    if not meta:
        sys.exit("No prepared PR for %s in %s/prs/." % (args.key, DEV_DIR))
    key = meta["key"]
    meta_path, body_path = prs / (key + ".json"), prs / (key + ".md")
    if meta.get("published"):
        sys.exit("%s was already published: %s" % (key, meta["published"]["url"]))
    wt, branch = meta["worktree"], meta["branch"]
    if branch in (meta["base_branch"], "main", "master"):
        sys.exit("Refusing to publish from %s." % branch)
    if not Path(wt).is_dir():
        sys.exit("The worktree %s is gone." % wt)
    current = git("-C", wt, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if current != branch:
        sys.exit("The worktree is on %s, not %s." % (current, branch))
    dirty = git("-C", wt, "status", "--porcelain").stdout.strip()
    if dirty:
        sys.exit("The worktree has uncommitted changes; commit or discard them first:\n%s" % dirty)

    title, body = split_pr_file(body_path.read_text(encoding="utf-8"))
    title = args.title or title
    draft = bool(meta["draft"] or args.draft)
    head = git("-C", wt, "rev-parse", "HEAD").stdout.strip()
    reviewed = git("-C", wt, "rev-parse", "--verify", "--quiet", "%s^{commit}" % meta["head_sha"]).stdout.strip()
    if head != reviewed:
        log = git("-C", wt, "log", "--oneline", "%s..HEAD" % reviewed).stdout.strip() if reviewed else ""
        what = log or ("the reviewed commit %s is not in this worktree" % meta["head_sha"])
        if not args.allow_changed:
            sys.exit("HEAD moved since the automated review and checks:\n%s\n\nRevert those commits, or pass --allow-changed"
                     " to publish them as a draft that says they were neither reviewed nor checked." % what)
        draft = True
        body += ("\n\n## Commits after the automated review\n\nNeither the blind review nor the local checks above"
                 " cover these:\n\n" + "\n".join("- " + line for line in what.splitlines()))

    push = ["git", "-C", wt, "push", "-u", "origin", branch]
    create = ["gh", "pr", "create", "--repo", meta["repo"], "--base", meta["base_branch"], "--head", branch, "--title", title]
    if draft:
        create.append("--draft")
    if args.dry_run:
        print("Would run:\n  %s\n  %s --body-file <the body below>" % (" ".join(push), " ".join(create)))
        print("\nTitle: %s\nDraft: %s\n\n%s" % (title, draft, body))
        return
    proc = subprocess.run(push, capture_output=True, text=True)
    if proc.returncode:
        sys.exit("git push failed:\n%s" % proc.stderr.strip())
    existing = find_pr(meta["repo"], branch)
    if existing:
        url, draft = existing["url"], existing["isDraft"]
        print("A PR from %s already exists; recording it." % branch)
    else:
        tmp = prs / (key + ".publish.md")
        try:
            tmp.write_text(body + "\n", encoding="utf-8")
            proc = subprocess.run(create + ["--body-file", str(tmp)], capture_output=True, text=True)
        finally:
            if tmp.exists():
                tmp.unlink()
        out = proc.stdout.strip().splitlines()
        url = out[-1] if out and PR_RE.match(out[-1]) else ""
        if proc.returncode or not url:
            sys.exit("gh pr create failed (the branch is pushed; run publish again to record an existing PR):\n%s"
                     % (proc.stderr.strip() or proc.stdout.strip()))

    meta["published"] = {"url": url, "at": now_utc().isoformat(), "head_sha": head, "draft": draft}
    write_json(meta_path, meta)
    data = load_pending(root)
    for it in data["items"]:
        if it["status"] != "open" or it["key"] != key:
            continue
        if it["kind"] == "approve":
            resolve_pending(it, "resolved", "published %s" % url)
        elif it["kind"] == "evidence" and not it["link"]:
            it["link"] = url
    add_pending(data, {"key": key, "kind": "review", "question": "Revisar o PR de %s" % key, "link": url})
    save_pending(root, data)
    print("%s %s" % ("Draft PR" if draft else "PR", url))
    if meta.get("after_publish"):
        print("Board: %s" % meta["after_publish"])


# ------------------------------------------------------------------------ cli


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("brief")
    p.add_argument("--hours", type=int, default=24)
    p.add_argument("--offline", action="store_true", help="do not ask gh about PR states")
    p.set_defaults(fn=cmd_brief)

    p = sub.add_parser("pending")
    p.add_argument("--all", action="store_true", help="include answered, dropped and superseded items")
    p.add_argument("--key")
    p.add_argument("--offline", action="store_true", help="do not ask gh about PR states")
    p.set_defaults(fn=cmd_pending)

    p = sub.add_parser("ask")
    p.add_argument("--key", required=True)
    p.add_argument("--kind", required=True, help=", ".join(KINDS))
    p.add_argument("--question", required=True)
    p.add_argument("--option", action="append")
    p.add_argument("--recommend")
    p.add_argument("--context")
    p.add_argument("--link")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("drop")
    p.add_argument("id")
    p.add_argument("--reason")
    p.set_defaults(fn=cmd_drop)

    p = sub.add_parser("decide")
    p.add_argument("id")
    p.add_argument("answer")
    p.set_defaults(fn=cmd_decide)

    p = sub.add_parser("record")
    p.add_argument("--file", required=True)
    p.add_argument("--checksum", help="FNV-1a 32 hex of the file, as the sender computed it")
    p.add_argument("--force", action="store_true", help="overwrite a published or locally edited prepared PR")
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("handoff")
    p.add_argument("key")
    p.set_defaults(fn=cmd_handoff)

    p = sub.add_parser("publish")
    p.add_argument("key")
    p.add_argument("--draft", action="store_true", help="open it as a draft even if the run was ready")
    p.add_argument("--title", help="override the prepared title")
    p.add_argument("--allow-changed", action="store_true", help="publish commits made after the review as a draft that lists them as unreviewed and unchecked")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_publish)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
