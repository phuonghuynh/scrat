"""The weekly command of the memory quality loop: `scrat quality weekly`.

The owner starts it by hand (no hook, no scheduler), with the credentials of the judge and of Langfuse:
`scrat creds run JUDGE,LANGFUSE -- scrat quality weekly` (the names of [judge] and [trace] credential).
The steps run in order; a failed step does not stop the next ones.
1. pull: `git pull --ff-only` of the notes repo on main, for the logs of all devices.
2. export: `trace export` of the settled sessions.
3. eval: the search tests. The summary compares recall@5 with the last row of eval/results.md.
4. report: the recall report up to its table of all paths (Fix first, remove, review, add).
5. judge: the judge sample of the week. With the judge channel off (judge_channel.py), the step
   state is `off`: not a failed step, so the streak goes on.
6. clean: the plans of `scrat trace clean` and `scrat trace prune`. Nothing is deleted: the owner applies a plan
   with --apply.
7. notes: `scrat notes build --apply`: the missing index notes and the Proposals blocks (notes build D12).
8. retire: the counts of `scrat notes retire-plan` (notes retire D7).
9. rules: the candidates of the failure rules and the old rules (rules.py).
10. worklog: closes the open "Quality weekly" task of today or before, adds the next one in 7 days, and adds the
   "Langfuse quarterly upgrade" task for the next quarter when none is open. The tasks belong to the notes
   repo, in the calendar of its org.
Then one `weekly` row in the quality log: the state of each step and the numbers. The goal: 4 runs in a
row with no failed step. `--dry-run`: no pull, no send, no row in eval/results.md or the quality log, no worklog change.
"""
from datetime import date, datetime, timedelta
import re
import subprocess

from . import calendar_md
from . import judge_channel
from . import recall_report
from . import repo_map
from . import trace_export

WEEKLY = "Quality weekly"
WEEKLY_TASK = f"{WEEKLY}: run scrat quality weekly (memory quality loop)"
UPGRADE = "Langfuse quarterly upgrade"
UPGRADE_TASK = f"{UPGRADE}: new image tags, scrat trace up, then scrat eval (memory quality loop)"
STREAK_GOAL = 4
RESULTS = repo_map.ROOT / "eval" / "results.md"


# ---- the steps ------------------------------------------------------------------------------------------------------

def pull(root, dry_run=False):
    """git pull --ff-only of the notes repo, on main only."""
    if dry_run:
        return "Dry run: no pull."
    branch = subprocess.run(["git", "-C", str(root), "branch", "--show-current"], capture_output=True,
                            text=True).stdout.strip()
    if branch != "main":
        raise SystemExit(f"The notes repo is on '{branch}', not main: no pull.")
    out = subprocess.run(["git", "-C", str(root), "pull", "--ff-only"], capture_output=True, text=True)
    if out.returncode:
        last = (out.stderr.strip().splitlines() or ["no message"])[-1]
        raise SystemExit(f"git pull --ff-only did not work: {last}")
    return out.stdout.strip() or "Up to date."


def last_recall(path=None):
    """recall@5 of the last row of eval/results.md, or None."""
    path = path or RESULTS
    rows = [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("| 20")] \
        if path.is_file() else []
    try:
        return float(rows[-1].split("|")[5]) if rows else None
    except (IndexError, ValueError):
        return None


def eval_step(run_eval, before):
    """(the search test report, numbers). recall_drop names a fall against the last row."""
    text = run_eval()
    found = re.search(r"recall@5 ([0-9.]+), MRR ([0-9.]+)", text)
    if not found:
        return text, {}
    facts = {"recall_at_5": float(found.group(1)), "mrr": float(found.group(2))}
    if before is not None and facts["recall_at_5"] < before:
        facts["recall_drop"] = f"{before} to {facts['recall_at_5']}"
        text += (f"\nrecall@5 fell from {before} to {facts['recall_at_5']}: the cases above lost their notes. Check "
                 "the notes that they name, or the last change of the memory server.")
    return text, facts


def report_step(text):
    """(the recall report up to its table of all paths, the number of Fix first items)."""
    head = text.split("\n## All paths", 1)[0].rstrip()
    fix = re.search(r"## Fix first\n\n(.*?)(?:\n\n## |\Z)", head, re.S)
    items = [line for line in (fix.group(1).splitlines() if fix else []) if line.startswith("- ")]
    return head + "\n\nThe table of all paths: scrat recall-report.", {"fix_first": len(items)}


class Off(Exception):
    """A step that is turned off: its state is `off`, which is not a failed step."""


def judge_step(text):
    if text == judge_channel.OFF_TEXT:
        raise Off(text)
    found = re.search(r"agrees with the agents on (\d+) of (\d+) verdicts", text)
    facts = {"judge_agree": int(found.group(1)), "judge_sample": int(found.group(2))} if found else {}
    facts["judge_counted"] = "the number counts" in text
    return text, facts


def clean_step(clean_text, prune_text):
    text = clean_text + "\n\n" + prune_text
    return text, {"clean_plan": "Plan only" in text}


def next_quarter(today):
    """The first day of the next quarter."""
    month = (today.month - 1) // 3 * 3 + 4
    return date(today.year + (month > 12), (month - 1) % 12 + 1, 1)


def worklog(tasks_cmd, folder, today, dry_run=False, repo="notes"):
    """Close the open weekly tasks of today or before, add the next one, keep one quarterly upgrade task open.
    tasks_cmd(*args) runs `scrat tasks`; repo is the repo name of the notes repo. Returns (report, numbers)."""
    if not dry_run:
        tasks_cmd("pull")                                                     # the read copy from GitHub
    tasks = [t for t in calendar_md.load(folder)[0] if not t.done and t.repo == repo]
    weekly = [t for t in tasks if t.text.startswith(WEEKLY)]
    plan = [("done", t.id) for t in weekly if t.day is None or t.day <= today]
    if not any(t.day and t.day > today for t in weekly):
        plan.append(("add", WEEKLY_TASK, "--date", (today + timedelta(days=7)).isoformat(), "--repo", repo))
    if not any(t.text.startswith(UPGRADE) for t in tasks):
        plan.append(("add", UPGRADE_TASK, "--date", next_quarter(today).isoformat(), "--repo", repo))
    lines = []
    for args in plan:
        shown = " ".join(f'"{a}"' if " " in a else a for a in args)
        lines.append(f"{'Would run' if dry_run else 'Ran'}: scrat tasks {shown}")
        if not dry_run:
            tasks_cmd(*args)
    return "\n".join(lines) or "The weekly task and the quarterly upgrade task are in place.", {"tasks": len(plan)}


# ---- the run --------------------------------------------------------------------------------------------------------

def weekly_rows():
    return [r for _, r in trace_export.read_rows(recall_report.quality_dir()) if r.get("event") == "weekly"]


def streak(rows):
    """The number of the last weekly runs in a row with no failed step."""
    count = 0
    for row in sorted(rows, key=lambda r: str(r.get("time")), reverse=True):
        if row.get("failed"):
            break
        count += 1
    return count


def failed_steps(states):
    return [name for name, state in states.items() if state not in ("ok", "off")]


def summary(day, states, facts, runs):
    failed = failed_steps(states)
    lines = [f"# Quality weekly, {day}: {len(states)} steps, {len(failed)} failed", "", "| Step | State |",
             "| --- | --- |"] + [f"| {name} | {state} |" for name, state in states.items()]
    numbers = []
    if "recall_at_5" in facts:
        numbers.append(f"recall@5 {facts['recall_at_5']}, MRR {facts['mrr']}"
                       + (f" (fell from {facts['recall_drop']})" if "recall_drop" in facts else ""))
    if "fix_first" in facts:
        numbers.append(f"Fix first {facts['fix_first']}")
    if "judge_sample" in facts:
        numbers.append(f"judge agrees on {facts['judge_agree']} of {facts['judge_sample']} "
                       + ("(counts)" if facts.get("judge_counted") else "(does not count yet)"))
    lines += ["", "Numbers: " + ("; ".join(numbers) or "none") + "."]
    if runs is not None:
        lines.append(f"Weekly runs in a row with no failed step: {runs} (the goal is {STREAK_GOAL}).")
    todo = []
    if facts.get("fix_first"):
        todo.append(f"ask an agent to fix the {facts['fix_first']} Fix first items (skill scrat-fix-notes)")
    if facts.get("clean_plan"):
        todo.append("read the clean-up plan, then run trace clean --apply or trace prune --apply")
    if failed:
        todo.append("fix the failed steps: " + ", ".join(failed))
    if facts.get("notes_changed"):
        todo.append(f"read the {facts['notes_changed']} index notes that notes build wrote, then scrat publish")
    if facts.get("retire_candidates"):
        todo.append(f"decide {facts['retire_candidates']} notes that are likely outdated (skill scrat-fix-notes)")
    if facts.get("rule_candidates") or facts.get("old_rules"):
        todo.append(f"decide {facts.get('rule_candidates', 0)} failure rule candidates and {facts.get('old_rules', 0)} old "
                    "rules (scrat rules review)")
    todo.append("commit eval/results.md and logs/quality")
    return "\n".join(lines + ["Next: " + "; ".join(todo) + "."])


def run(steps, dry_run=False, local=None, out=print, now=None):
    """Run the steps in order; each returns its text, or (text, numbers). Returns (summary, failed steps)."""
    now = now or datetime.now().astimezone()
    states, facts = {}, {}
    for name, step in steps:
        out(f"\n## {name}\n")
        try:
            result = step()
            text, more = result if isinstance(result, tuple) else (result, {})
            states[name] = "ok"
            facts.update(more)
        except Off as off:
            text, states[name] = str(off), "off"
        except SystemExit as error:
            text, states[name] = f"Failed: {error}", "failed"
        except Exception as error:                                       # noqa: BLE001: the next steps still run
            text, states[name] = f"Failed: {type(error).__name__}: {error}", "failed"
        out(text)
    failed = failed_steps(states)
    day = now.date().isoformat()
    if dry_run:
        return summary(day, states, facts, None) + "\nDry run: no quality log row.", failed
    from . import judge
    judge.write_quality({"event": "weekly", "steps": states, "failed": failed, **facts}, local)
    return summary(day, states, facts, streak(weekly_rows())) + "\nOne row added to the quality log.", failed
