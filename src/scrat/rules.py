"""`scrat rules`: the owner's review of the failure rules. Standard library only.

failures.py notes each failed shell command as a shape and an error class. This module groups the rows into candidates,
and writes the rules that the owner approves to agents/tool-rules.toml of the notes repo; git carries them to each device.
- review: the candidates (2 failures or more of one group in the last 90 days) and the rules with no match in 90 days.
- list, check: the rules and their matches; check gives exit code 1 when a rule is bad.
- accept ID, reject ID, add, keep ID, remove ID: a preview; --apply writes the file. The guard asks the owner first.
A deny rule refuses a command before it runs: only for a fix that is always right. A hint rule gives its fix after the
command failed.
"""
import argparse
from collections import Counter
from datetime import date, timedelta
import hashlib
import json
import re

from . import failures
from . import recall_report

WINDOW = 90                  # days: the rows of the candidates, and a rule with no match in this time is old
CANDIDATE_ROWS = 2
SHOWN = 3
KEYS = ("id", "match", "os", "class", "action", "fix", "from", "added", "kept")
HEAD = ("# The failure rules (scrat rules). The owner approves each one. `scrat rules` writes this file again on each\n"
        "# change, so a comment that you add here is lost.\n")


# ---- the rows and the candidates ------------------------------------------------------------------------------------

def rows(today, days=WINDOW):
    return list(recall_report.rows(failures.log_dir(), today - timedelta(days=days)))


def candidate_id(group):
    return "c-" + hashlib.sha256(group.encode()).hexdigest()[:6]


def decided(data):
    """The candidate IDs that the owner decided: a rule came from them, or they are rejected."""
    return ({r.get("from") for r in data.get("rule", []) if isinstance(r, dict)}
            | {r.get("id") for r in data.get("rejected", []) if isinstance(r, dict)}) - {None}


def candidates(found, data, least=CANDIDATE_ROWS):
    """[{"id", "group", "count", "sessions", "devices", "os", "failed", "fixed"}], the largest first."""
    groups = {}
    for row in found:
        shape = str(row.get("shape") or row.get("failed") or "")
        group = failures.group_of(row.get("class"), shape) if row.get("event") in ("failure", "pair") and shape else None
        if not group:
            continue
        entry = groups.setdefault(group, {"id": candidate_id(group), "group": group, "count": 0, "sessions": set(),
                                          "devices": set(), "os": set(), "failed": Counter(), "fixed": Counter()})
        if row["event"] == "pair":
            entry["fixed"][str(row.get("fixed"))] += 1
            continue
        entry["count"] += 1
        entry["failed"][shape] += 1
        for key, name in (("sessions", "session"), ("devices", "device"), ("os", "os")):
            entry[key].add(str(row.get(name)))
    known = decided(data)
    out = [e for e in groups.values() if e["count"] >= least and e["id"] not in known]
    return sorted(out, key=lambda e: (-e["count"], e["group"]))


def hits(found):
    """{rule ID: [the day of each match]}"""
    out = {}
    for row in found:
        if row.get("event") == "rule_hit":
            out.setdefault(row.get("rule"), []).append(str(row["time"])[:10])
    return out


def old_rules(data, found, today):
    """The rules with no match, no approval and no `keep` in the last WINDOW days."""
    limit, matched = (today - timedelta(days=WINDOW)).isoformat(), hits(found)
    return [r for r in data.get("rule", []) if isinstance(r, dict)
            and max([str(r.get("added", "")), str(r.get("kept", "")), *matched.get(r.get("id"), [])]) < limit]


# ---- the texts ------------------------------------------------------------------------------------------------------

def shapes(counter):
    return "; ".join(f"`{shape}`" + (f" ({n})" if n > 1 else "") for shape, n in counter.most_common(SHOWN)) or "none seen"


def week_line(found, today):
    """The numbers of the last 7 days: the goal is that failures and hints fall."""
    since = (today - timedelta(days=6)).isoformat()
    week = [r for r in found if str(r["time"])[:10] >= since]
    count = Counter(r.get("action") if r.get("event") == "rule_hit" else r.get("event") for r in week)
    return (f"Last 7 days: {count['failure']} failed commands with a known error; {count['deny']} stopped by a deny rule; "
            f"{count['hint']} failed again on a hint rule (the goal is 0).")


def review(today, everything=False):
    """(the text, the numbers for the weekly run)."""
    data, found = failures.load_rules()[0], rows(today)
    waiting, old = candidates(found, data, 1 if everything else CANDIDATE_ROWS), old_rules(data, found, today)
    lines = ["# Failure rules", "", week_line(found, today), "", f"## Candidates: {len(waiting)}", ""]
    for entry in waiting:
        lines += [f"- {entry['id']} **{entry['group']}**: {entry['count']} failures in {len(entry['sessions'])} sessions "
                  f"({', '.join(sorted(entry['devices']))})",
                  f"  - failed: {shapes(entry['failed'])}", f"  - worked next: {shapes(entry['fixed'])}"]
    lines += [] if waiting else ["None."]
    if old:
        lines += ["", f"## No match in {WINDOW} days: {len(old)}", ""] + [f"- {r['id']}: {r['fix']}" for r in old]
    lines += ["", "The owner decides each one: scrat rules accept ID --match RE --action deny|hint --fix TEXT, "
              "reject ID, keep ID or remove ID. Each is a preview without --apply."]
    return "\n".join(lines), {"rule_candidates": len(waiting), "old_rules": len(old)}


def weekly_step(today):
    return review(today)


def listing(today):
    data, good = failures.load_rules()
    matched = hits(rows(today))
    lines = [f"{r['id']} {r['action']} {'/'.join(r.get('os') or ['each system'])}: {len(matched.get(r['id'], []))} matches in "
             f"{WINDOW} days\n    match {r['match']}\n    fix   {r['fix']}" for r in good]
    return "\n".join(lines) or f"No rules yet: {failures.rules_file()}"


def check():
    """(the text, the exit code)."""
    try:
        data, good = failures.load_rules()
    except (OSError, ValueError) as error:
        return f"{failures.rules_file()} cannot be read, so no rule works: {error}", 1
    bad = [f"{r.get('id', 'a rule with no id')}: {'; '.join(failures.problems_of(r))}" for r in data.get("rule", [])
           if failures.problems_of(r)]
    twice = [name for name, n in Counter(r["id"] for r in good).items() if n > 1]
    bad += [f"{name}: this id is there twice" for name in twice]
    return "\n".join(bad) or f"{len(good)} rules, all good.", 1 if bad else 0


# ---- the changes ----------------------------------------------------------------------------------------------------

def render(data):
    """The text of the rules file. A JSON string is a good TOML string."""
    def line(key, item):
        return f"{key} = {json.dumps(str(item) if isinstance(item, date) else item, ensure_ascii=False)}"
    out = [HEAD]
    for rule in data.get("rule", []):
        keys = [k for k in KEYS if k in rule] + [k for k in rule if k not in KEYS]
        out.append("\n".join(["[[rule]]", *(line(k, rule[k]) for k in keys)]) + "\n")
    for item in data.get("rejected", []):
        out.append("\n".join(["[[rejected]]", *(line(k, v) for k, v in item.items())]) + "\n")
    return "\n".join(out)


def next_id(data):
    numbers = [int(m.group(1)) for r in data.get("rule", []) if (m := re.fullmatch(r"r(\d+)", str(r.get("id"))))]
    return f"r{max(numbers, default=0) + 1:03d}"


def find_rule(data, name):
    rule = next((r for r in data.get("rule", []) if r.get("id") == name), None)
    if rule is None:
        raise SystemExit(f"No rule {name}: see scrat rules list.")
    return rule


def new_rule(args, data, today):
    """The rule of `accept` or `add`, from the options."""
    source = getattr(args, "id", None)
    if source and source in decided(data):
        raise SystemExit(f"{source} is decided already: see {failures.rules_file().name}.")
    if source and source not in {c["id"] for c in candidates(rows(today), data, 1)}:
        raise SystemExit(f"No candidate {source}: see scrat rules review --all.")
    given = {"match": args.match, "os": args.os, "class": args.error_class, "action": args.action, "fix": args.fix}
    rule = {"id": next_id(data), **{k: v for k, v in given.items() if v},
            **({"from": source} if source else {}), "added": today.isoformat()}
    bad = failures.problems_of(rule)
    if bad:
        raise SystemExit("This rule is not good: " + "; ".join(bad) + ". Give --match, --action and --fix.")
    return rule


def change(args, today):
    """accept, add, reject, keep and remove. Returns the text; only --apply writes."""
    path = failures.rules_file()
    data = failures.load_rules(path)[0]
    data = {"rule": list(data.get("rule", [])), "rejected": list(data.get("rejected", []))}
    if args.action_name in ("accept", "add"):
        rule = new_rule(args, data, today)
        data["rule"].append(rule)
        text = render({"rule": [rule]}).removeprefix(HEAD).strip()
    elif args.action_name == "reject":
        if args.id in decided(data):
            raise SystemExit(f"{args.id} is decided already.")
        if args.id not in {c["id"] for c in candidates(rows(today), data, 1)}:
            raise SystemExit(f"No candidate {args.id}: see scrat rules review --all.")
        data["rejected"].append({"id": args.id, "on": today.isoformat()})
        text = f"reject {args.id}: the review does not show it again"
    elif args.action_name == "keep":
        find_rule(data, args.id)["kept"] = today.isoformat()
        text = f"keep {args.id} for {WINDOW} more days"
    else:
        rule = find_rule(data, args.id)
        data["rule"].remove(rule)
        text = f"remove {args.id}: {rule.get('fix')}"
    if not args.apply:
        return f"{text}\n\nPreview: nothing is written. Add --apply."
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(data), encoding="utf-8")
    return f"{text}\n\nWrote {path}. It works on this device now. Commit and push it: the daily sync carries it to the others."


def parser():
    top = argparse.ArgumentParser(prog="scrat rules", description="The failure rules: the owner's review of the shell "
                                  "commands that fail again and again.")
    sub = top.add_subparsers(dest="action_name", required=True, metavar="ACTION")
    sub.add_parser("review", help="the candidates and the old rules (read only)").add_argument(
        "--all", action="store_true", help="also a group with one failure")
    sub.add_parser("list", help="the rules and their matches (read only)")
    sub.add_parser("check", help="find a bad rule (read only)")
    for name, text in (("accept", "make a rule from a candidate"), ("add", "make a rule of your own"),
                       ("reject", "never show a candidate again"),
                       ("keep", f"keep an old rule for {WINDOW} more days"), ("remove", "delete a rule")):
        one = sub.add_parser(name, help=text + " (a preview without --apply)")
        if name != "add":
            one.add_argument("id")
        if name in ("accept", "add"):
            one.add_argument("--match", help="a regular expression for the start of one simple command")
            one.add_argument("--fix", help="what the agent must do")
            one.add_argument("--action", choices=failures.ACTIONS, help="deny: refuse it before it runs; hint: help "
                             "after it failed")
            one.add_argument("--os", action="append", choices=list(failures.SYSTEMS), help="only here (default: each)")
            one.add_argument("--class", dest="error_class", choices=failures.PATTERNS, help="hint: only this error class")
        one.add_argument("--apply", action="store_true", help="write agents/tool-rules.toml")
    return top


def main(argv):
    """Returns the exit code."""
    args, today = parser().parse_args(argv), date.today()
    if args.action_name == "check":
        text, code = check()
        print(text)
        return code
    if args.action_name == "review":
        print(review(today, args.all)[0])
    elif args.action_name == "list":
        print(listing(today))
    else:
        print(change(args, today))
    return 0
