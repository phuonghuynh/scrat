"""The verdict judge (the memory quality loop).

A second model checks the agents' verdicts: an agent that judges its own context tends to say `ok`.
- `scrat judge`: the weekly sample, all path verdicts (ok, stale, wrong) of the last 7 days, up to 20. For each:
  the judge's answer, and whether it agrees with the agent (ok against stale or wrong). One row to the quality log.
  With the Langfuse keys ([trace] credential), the scores `judge` (CATEGORICAL) and `judge_agrees` (NUMERIC) go to
  the read of that path in the session trace. The number counts only when the gate passed for this model and prompt.
- `scrat judge candidates`: adds gate candidates to eval/judge-gate.toml: the verdicts whose version git still
  has, and old versions of the memory notes that changed later. The owner gives each a label once.
- `scrat judge gate`: the first 10 labeled `ok` and the first 10 labeled `stale` or `wrong`. The gate passes when
  the judge is right on 8 or more of 10 in each half. One row to the quality log; a model, prompt or rule change
  needs a new gate run. A passed gate counts for one channel, model and prompt version.
Judge v2 (2026-12-18): a rule first, then the model of the judge channel only where the rule cannot decide. The
channel (judge_channel.py) is off by default: `judge` and `judge gate` then print one line. The [judge] table of
scrat.toml turns it on.
- The page changed later: the rule drops added lines, lines that only got more words, changed dates and lines that
  are only removed. No line left: `ok`, with no model call. Else the model gets only the pairs (the old line, the line
  that replaced it) and names the pair that replaces a fact.
- The page did not change, or it is gone: the model gets the page and its linked pages as they are today (at most 5).
  It must quote the fact of the page and the sentence of a linked page that contradicts it; the script finds both
  quotes in the texts, else the answer is `ok`. No linked page: `ok`, with no model call.
Note text goes to Anthropic only, through the API or Claude Code. The quality
log and Langfuse get paths, versions, labels, scores and the one-line reason only.
"""
from datetime import date, datetime, timedelta
import difflib
import hashlib
import json
import re
import tomllib

from . import freshness
from . import judge_channel
from . import recall_report
from . import reads
from . import repo_map
from . import trace_export

ROOT = repo_map.ROOT
GATE_FILE = ROOT / "eval" / "judge-gate.toml"
CHOICES = ("ok", "stale", "wrong")
SAMPLE, SAMPLE_DAYS = 20, 7
GATE_HALF, GATE_RIGHT = 10, 8
OLD_PER_NOTE, OLD_MAX = 3, 20
LIMIT = {"item": 24000, "page": 8000, "pages": 5, "pairs": 30, "line": 500}
MD_LINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
EDGE = ".,;:()[]`'\"*_"
SYSTEM_CHANGES = """You check the later changes of one page of a software team's memory: a note or a docs page. You get
numbered pairs. Each pair is a line of the page at the judged version, and the line that replaced it later. Lines that
were only added, lines that only got more words, changed dates and lines that were only removed are already left out.
Answer in JSON with "verdict", "pair" and "reason".
- stale: a pair replaces a fact of the old line with another value: a number, a name, a file path, a link target, a
  command, a rule or a status. "pair": its number.
- ok: each pair only rewords the line or changes its form, and the facts of the old line still hold. "pair": 0.
The reason is one line of 200 characters or less: the old fact and its new value. Do not copy names of people, IDs or
secrets into it."""
SYSTEM_PAGES = """You check one page of a software team's memory: a note or a docs page, at one version. You also get the
pages that it links to, as they are today. Answer in JSON with "verdict", "fact", "source" and "reason".
Look for one fact of the page (a number, a name, a path, a rule, a status) that a linked page contradicts: the linked
page gives another value for the same thing.
- stale or wrong: you found such a fact. "fact": copy the sentence of the page with the fact, word for word. "source":
  copy the sentence of the linked page that contradicts it, word for word. stale: the linked page shows a newer value.
  wrong: the page was never right.
- ok: you found no such fact. A linked page that only gives more facts, or facts about other things, does not
  contradict the page. "fact" and "source": empty.
The reason is one line of 200 characters or less. Do not copy names of people, IDs or secrets into it."""
RULE = ("rule-1: no model call for added lines, extended lines, changed dates and removed lines; the quotes of a "
        "page answer must be in the texts")
PAIR_SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["ok", "stale"]},
                                                "pair": {"type": "integer"}, "reason": {"type": "string"}},
               "required": ["verdict", "pair", "reason"], "additionalProperties": False}
PAGE_SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string", "enum": list(CHOICES)},
                                                "fact": {"type": "string"}, "source": {"type": "string"},
                                                "reason": {"type": "string"}},
               "required": ["verdict", "fact", "source", "reason"], "additionalProperties": False}


def prompt_version(effort=judge_channel.EFFORT):
    """judge-v2-<hash of the effort, the two prompts and the rule>: a change of one of them needs a new gate run."""
    text = "\n".join((effort, SYSTEM_CHANGES, SYSTEM_PAGES, RULE))
    return "judge-v2-" + hashlib.sha256(text.encode()).hexdigest()[:8]


# ---- the items: where their text is -------------------------------------------------------------------------------

def checkout(repo, cfg):
    """(git checkout, path prefix): the notes repo and knowledge/ for a memory note, else the docs checkout."""
    if repo == reads.MEMORY:
        return ROOT, "knowledge/"
    root = dict(reads.docs_roots(cfg)).get(repo)
    return (root, "") if root else (None, "")


def git_text(root, *args):
    out = freshness.git(root, *args)
    return out if out is not None else None


def item_texts(item, cfg, repos):
    """(text at the version, text today or None, [(label, text)] of the linked pages). None when git lacks it."""
    root, prefix = checkout(item["repo"], cfg)
    if root is None:
        return None
    old = git_text(root, "cat-file", "-p", item["version"])
    if old is None:
        return None
    file = root / (prefix + item["path"])
    today = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None
    pages = []
    if item["repo"] == reads.MEMORY:
        for page_root, key, page in freshness.note_roots(item["path"], old, repos)[1]:
            pages.append((f"{key}:{page}", page_root / page))
    else:
        base = (root / (prefix + item["path"])).parent
        for link in MD_LINK.findall(old):
            target = (base / link).resolve()
            if target.is_relative_to(root.resolve()):
                pages.append((f"{item['repo']}:{target.relative_to(root.resolve()).as_posix()}", target))
    linked = []
    for label, path in list(dict.fromkeys(pages))[:LIMIT["pages"]]:
        if path.is_file():
            linked.append((label, path.read_text(encoding="utf-8", errors="replace")[:LIMIT["page"]]))
    return old, today, linked


# ---- the rule -------------------------------------------------------------------------------------------------------

def words(line):
    """The words of a line for the rule: no dates, no punctuation at the word ends, lower case."""
    return [w for w in (t.strip(EDGE).lower() for t in DATE.sub(" ", line).split()) if w]


def extends(old, new):
    """True when the new line only adds words to the old line (dates and punctuation aside)."""
    ops = difflib.SequenceMatcher(None, words(old), words(new), autojunk=False).get_opcodes()
    return all(tag in ("equal", "insert") for tag, *_ in ops)


def replaced_lines(old, today):
    """[(old line, new line)]: the later changes that may replace a fact. Added lines, extended lines, changed dates
    and lines that are only removed are left out. A moved line is looked for in the whole new text."""
    a, b = old.splitlines(), today.splitlines()
    found = []
    for tag, a1, a2, b1, b2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("equal", "insert"):
            continue
        for k, line in enumerate(a[a1:a2]):
            if not words(line) or line in b:
                continue
            same_size = tag == "replace" and a2 - a1 == b2 - b1                # line k became line k
            near = ([b[b1 + k]] if same_size else difflib.get_close_matches(line, b[b1:b2], n=1, cutoff=0.5)
                    or difflib.get_close_matches(line, b, n=1, cutoff=0.8))
            if near and not extends(line, near[0]):
                found.append((line, near[0]))
    return found


def plain(text):
    """Text for the quote check: a Markdown link becomes its text; no marks, one space, lower case."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return " ".join(re.sub(r"[`*_>#|]", " ", text).split()).lower()


def quoted(part, text):
    """True when the quote is in the text (case, spaces and Markdown marks aside) and has 12 characters or more."""
    part = plain(part or "")
    return len(part) >= 12 and part in plain(text)


# ---- the model ----------------------------------------------------------------------------------------------------

def pairs_prompt(item, found):
    lines = [f"Page {item['repo']}:{item['path']} at version {item['version']}. Its later changes:"]
    for n, (old, new) in enumerate(found[:LIMIT["pairs"]], 1):
        lines += [f"{n}. before: {old[:LIMIT['line']]}", f"   after: {new[:LIMIT['line']]}"]
    return "\n".join(lines)


def pages_prompt(item, old, gone, linked):
    state = "The page is gone today." if gone else "The page has no later change."
    parts = [f"# The page {item['repo']}:{item['path']} at version {item['version']}. {state}\n\n{old[:LIMIT['item']]}"]
    parts += [f"# Linked page {label}, today\n\n{text}" for label, text in linked]
    return "\n\n".join(parts)


def one_line(text):
    return " ".join(str(text or "").split())[:reads.REASON_MAX]


def judge_one(item, texts, ask):
    """(verdict, reason, by) of one item; by is "rule" or "model". ask(system, schema, text) is the channel's call."""
    old, today, linked = texts
    if today is not None and today != old:
        found = replaced_lines(old, today)
        if not found:
            return "ok", "later changes only add lines, add words to lines, change dates or remove lines", "rule"
        data = ask(SYSTEM_CHANGES, PAIR_SCHEMA, pairs_prompt(item, found))
        if data is None or data.get("verdict") not in ("ok", "stale"):
            return "error", "no answer (a refusal, a cut answer or a bad answer)", "model"
        reason = one_line(data.get("reason"))
        if data["verdict"] == "stale" and not 1 <= int(data.get("pair") or 0) <= min(len(found), LIMIT["pairs"]):
            return "ok", one_line(f"no valid pair number; the model said: {reason}"), "model"
        return data["verdict"], reason, "model"
    if not linked:
        return "ok", "nothing to compare: no later change and no linked page", "rule"
    data = ask(SYSTEM_PAGES, PAGE_SCHEMA, pages_prompt(item, old, today is None, linked))
    if data is None or data.get("verdict") not in CHOICES:
        return "error", "no answer (a refusal, a cut answer or a bad answer)", "model"
    reason = one_line(data.get("reason"))
    if bad(data["verdict"]) and not (quoted(data.get("fact"), old)
                                     and any(quoted(data.get("source"), text) for _, text in linked)):
        return "ok", one_line(f"no quoted evidence in the texts; the model said: {reason}"), "model"
    return data["verdict"], reason, "model"


def judge_items(items, cfg, channel):
    """Each item gets judge, why and by; an item that git no longer has gets judge 'missing'. `channel` is an open
    judge channel (judge_channel.open_channel)."""
    repos = freshness.Repos(cfg)
    for item in items:
        texts = item_texts(item, cfg, repos)
        if texts is None:
            item["judge"], item["why"], item["by"] = "missing", "git has no such version", "rule"
            continue
        item["judge"], item["why"], item["by"] = judge_one(item, texts, channel.ask)
    return items


def bad(verdict):
    return verdict in ("stale", "wrong")


def agrees(one, other):
    return (one == "ok" and other == "ok") or (bad(one) and bad(other))


# ---- the quality log ----------------------------------------------------------------------------------------------

def write_quality(row, local):
    folder = recall_report.quality_dir() / repo_map.device_name(local)
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    row = {"time": now.isoformat(timespec="seconds"), "device": repo_map.device_name(local), "session": None, **row}
    with open(folder / f"{now:%Y}.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def gate_passed(setup):
    """True when the last gate run of this channel, model and prompt version passed. A row with no channel is from
    the time when claude-api was the only channel."""
    prompt = prompt_version(setup.effort)
    runs = [r for _, r in trace_export.read_rows(recall_report.quality_dir())
            if r.get("event") == "judge-gate" and r.get("channel", judge_channel.API) == setup.channel
            and r.get("model") == setup.model and r.get("prompt") == prompt]
    return bool(runs) and bool(sorted(runs, key=lambda r: str(r.get("time")))[-1].get("passed"))


def row_head(setup):
    """The keys of each judge-run and judge-gate row of the quality log."""
    return {"channel": setup.channel, "model": setup.model, "prompt": prompt_version(setup.effort)}


def title(setup):
    return f"{setup.channel}, {setup.model}, prompt {prompt_version(setup.effort)}"


# ---- the weekly sample ----------------------------------------------------------------------------------------------

def sample(since, limit=SAMPLE):
    """The path verdicts (ok, stale, wrong) from `since`, newest first, one for each path and version."""
    rows = [(where, r) for where, r in trace_export.read_rows(recall_report.log_dir(), since.isoformat())
            if r.get("event") == "verdict" and r.get("path") and r.get("version") and r.get("verdict") in CHOICES]
    out, seen = [], set()
    for where, r in sorted(rows, key=lambda x: str(x[1]["time"]), reverse=True):
        key = (r.get("repo"), r["path"], r["version"])
        if key not in seen:
            seen.add(key)
            out.append({"where": where, "device": r.get("device"), "session": r.get("session"), "repo": r.get("repo"),
                        "path": r["path"], "version": r["version"], "agent": r["verdict"], "time": r["time"]})
    return out[:limit]


def observation(item):
    """The span ID of the read of the item's path before its verdict (as the export makes it), else the verdict's."""
    rows = [(w, r) for w, r in trace_export.read_rows(recall_report.log_dir())       # a session can span days
            if r.get("device") == item["device"] and r.get("session") == item["session"]]
    reads_before = [w for w, r in sorted(rows, key=trace_export.position)
                    if r.get("event") == "read" and (r.get("repo"), r.get("path")) == (item["repo"], item["path"])
                    and str(r["time"]) <= str(item["time"])]
    where = reads_before[-1] if reads_before else item["where"]
    return trace_export.hex_id(f"row:{item['device']}:{where}", 16)


def send_scores(items, env, setup):
    state = trace_export.load_state()
    scores = []
    head = row_head(setup)
    for item in items:
        if item["judge"] not in CHOICES or f"{item['device']}:{item['session']}" not in state:
            continue
        tid, obs = trace_export.trace_id(item["device"], item["session"]), observation(item)
        key = f"judge:{item['device']}:{item['where']}:{head['prompt']}:{setup.model}"
        if setup.channel != judge_channel.API:                  # claude-api keeps the score IDs of before the channels
            key += f":{setup.channel}"
        meta = {**head, "agent": item["agent"], "by": item["by"]}
        scores.append({"id": trace_export.hex_id(key + ":judge", 32), "traceId": tid, "observationId": obs,
                       "name": "judge", "dataType": "CATEGORICAL", "value": item["judge"], "comment": item["why"],
                       "metadata": meta})
        scores.append({"id": trace_export.hex_id(key + ":agrees", 32), "traceId": tid, "observationId": obs,
                       "name": "judge_agrees", "dataType": "NUMERIC",
                       "value": int(agrees(item["judge"], item["agent"])),
                       "metadata": meta})
    if not scores:
        return "Langfuse: no score (no judged session is in Langfuse yet; run trace export first)."
    base, auth = trace_export.connect(env)
    for first in range(0, len(scores), trace_export.SCORES_PER_POST):
        trace_export.post(base, trace_export.SCORES_PATH, scores[first:first + trace_export.SCORES_PER_POST], auth)
    return f"Langfuse: {len(scores)} scores (judge, judge_agrees) on {len(scores) // 2} reads."


def table(items, other, title):
    lines = [f"| Item | {title} | Judge | By | Reason |", "| --- | --- | --- | --- | --- |"]
    lines += [f"| {i['repo']}:{i['path']} @{i['version'][:7]} | {i[other]} | {i['judge']} | {i['by']} | "
              f"{i['why'][:150]} |" for i in items]
    return "\n".join(lines)


def run_sample(cfg, env, today=None, limit=SAMPLE, dry_run=False, channel=None):
    """The weekly sample. `channel` is the --channel flag (None: the environment variable, else the config)."""
    setup = judge_channel.settings(cfg, env, channel)
    if setup.channel == judge_channel.OFF:
        return judge_channel.OFF_TEXT
    today = today or date.today()
    items = judge_items(sample(today - timedelta(days=SAMPLE_DAYS), limit), cfg,
                        judge_channel.open_channel(setup, env))
    judged = [i for i in items if i["judge"] in CHOICES]
    agree = sum(agrees(i["judge"], i["agent"]) for i in judged)
    by_rule = sum(i["by"] == "rule" for i in judged)
    counted = gate_passed(setup)
    head = (f"# Judge sample, {today.isoformat()}: {title(setup)}\n"
            f"The judge agrees with the agents on {agree} of {len(judged)} verdicts"
            + (f" ({len(items) - len(judged)} not judged)" if len(items) > len(judged) else "")
            + f"; the rule decided {by_rule}. "
            + ("The gate passed for this channel, model and prompt: the number counts." if counted else
               "No passed gate for this channel, model and prompt: the number does not count yet "
               "(scrat judge gate)."))
    text = head + "\n\n" + table(items, "agent", "Agent")
    if dry_run:
        return text + "\n\nDry run: no quality log row, no score."
    write_quality({"event": "judge-run", **row_head(setup), "sample": len(judged), "agree": agree,
                   "by_rule": by_rule, "counted": counted}, repo_map.load_maps()[1])
    text += "\n\nOne row added to the quality log."
    if env.get(trace_export.PUBLIC) and env.get(trace_export.SECRET):
        return text + "\n" + send_scores(items, env, setup)
    names = ",".join(n for n in (setup.credential if setup.channel == judge_channel.API else "",
                                 trace_export.credential(cfg)) if n)
    return text + f"\nLangfuse: not sent (no keys). To send, run it under {trace_export.under('judge', names)}"


# ---- the gate -------------------------------------------------------------------------------------------------------

GATE_HEAD = """# Gate set of the verdict judge. `scrat judge candidates` adds items.
# The owner gives each item a label once: "ok", "stale" or "wrong", after reading it at its version:
#   `read`: the item at that version. `later`: its changes up to today (empty when it is the page of today).
# The gate takes the first 10 items labeled "ok" and the first 10 labeled "stale" or "wrong". Leave the label
# empty to skip an item. An item is never deleted: its id stays, so old gate runs stay comparable.
"""


def gate_items(path=None):
    path = path or GATE_FILE
    if not path.is_file():
        return []
    return tomllib.loads(path.read_text(encoding="utf-8")).get("item", [])


def toml_item(item):
    keys = ("id", "repo", "path", "version", "source", "read", "later", "label")
    return "[[item]]\n" + "".join(f"{k} = {json.dumps(str(item.get(k, '')), ensure_ascii=False)}\n" for k in keys)


def candidates(cfg, path=None, since=None):
    """Add the new candidates to the gate file. Returns a report."""
    path = path or GATE_FILE
    have = gate_items(path)
    known = {(i.get("repo"), i.get("path"), i.get("version")) for i in have}
    new = []

    def add(repo, path_, version, source):
        root, prefix = checkout(repo, cfg)
        if root is None or (repo, path_, version) in known or git_text(root, "cat-file", "-t", version) is None:
            return
        known.add((repo, path_, version))
        today = reads.version(root / (prefix + path_))
        new.append({"id": "g-" + hashlib.sha256(f"{repo}:{path_}@{version}".encode()).hexdigest()[:8], "repo": repo,
                    "path": path_, "version": version, "source": source,
                    "read": f"git -C {root} cat-file -p {version}",
                    "later": "" if today == version else "the file is gone today" if today is None
                    else f"git -C {root} diff {version} {today}", "label": ""})

    for where, r in trace_export.read_rows(recall_report.log_dir(), since):
        if r.get("event") == "verdict" and r.get("path") and r.get("version") and r.get("verdict") in CHOICES:
            add(r.get("repo"), r["path"], r["version"], f"agent verdict {r['verdict']}, {str(r['time'])[:10]}"
                + (f": {r['reason']}" if r.get("reason") else ""))
    pairs = []                    # (lines changed later, note, older commit line, newer commit line)
    for file in sorted((ROOT / "knowledge").rglob("*.md")):
        rel = file.relative_to(ROOT / "knowledge").as_posix()
        if rel.startswith(reads.SKIP_NOTES):
            continue
        log = (git_text(ROOT, "log", "--format=%H %cs %s", "--", f"knowledge/{rel}") or "").splitlines()
        for newer, older in zip(log, log[1:]):
            stat = git_text(ROOT, "diff", "--numstat", older.split(" ")[0], newer.split(" ")[0], "--",
                            f"knowledge/{rel}") or ""
            size = sum(int(n) for line in stat.splitlines() for n in line.split("\t")[:2] if n.isdigit())
            pairs.append((size, rel, older, newer))
    old, per_note = 0, {}
    for size, rel, older, newer in sorted(pairs, key=lambda x: (-x[0], x[1])):   # the biggest later changes first
        if old >= OLD_MAX or per_note.get(rel, 0) >= OLD_PER_NOTE:
            continue
        commit, day = older.split(" ")[:2]
        blob = (git_text(ROOT, "rev-parse", f"{commit}:knowledge/{rel}") or "").strip()[:12]
        before = len(new)
        if blob:
            add(reads.MEMORY, rel, blob, f"old version of {commit[:7]} ({day}); {size} lines changed later, first in "
                                         f"{newer[:7]}: {newer.split(' ', 2)[-1][:80]}")
        if len(new) > before:
            old, per_note[rel] = old + 1, per_note.get(rel, 0) + 1
    text = path.read_text(encoding="utf-8") if path.is_file() else GATE_HEAD
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.rstrip("\n") + "\n\n" + "\n".join(toml_item(i) for i in new), encoding="utf-8")
    labeled = [i for i in have if i.get("label") in CHOICES]
    return (f"{len(new)} new candidates in {path.name} ({old} old versions of notes); {len(have) + len(new)} items, "
            f"{len(labeled)} labeled. Give each item a label: ok, stale or wrong.")


def run_gate(cfg, env, path=None, dry_run=False, channel=None):
    """The gate run. `channel` is the --channel flag (None: the environment variable, else the config)."""
    setup = judge_channel.settings(cfg, env, channel)
    if setup.channel == judge_channel.OFF:
        return judge_channel.OFF_TEXT
    items = [dict(i) for i in gate_items(path) if i.get("label") in CHOICES]
    good = [i for i in items if i["label"] == "ok"][:GATE_HALF]
    worse = [i for i in items if bad(i["label"])][:GATE_HALF]
    if len(good) < GATE_HALF or len(worse) < GATE_HALF:
        raise SystemExit(f"The gate needs {GATE_HALF} items labeled ok and {GATE_HALF} labeled stale or wrong in "
                         f"eval/judge-gate.toml: now {len(good)} and {len(worse)}. Run scrat judge candidates, "
                         "then give more labels.")
    judge_items(good + worse, cfg, judge_channel.open_channel(setup, env))
    ok_right = sum(i["judge"] == "ok" for i in good)
    bad_right = sum(bad(i["judge"]) for i in worse)
    by_rule = sum(i["by"] == "rule" for i in good + worse)
    passed = ok_right >= GATE_RIGHT and bad_right >= GATE_RIGHT
    text = (f"# Judge gate: {title(setup)}\n"
            f"Right on {ok_right} of {GATE_HALF} ok items and {bad_right} of {GATE_HALF} stale or wrong items: "
            + ("passed." if passed else f"not passed (each half needs {GATE_RIGHT}).")
            + f" The rule decided {by_rule} of {len(good + worse)}.\n\n"
            + table(good + worse, "label", "Owner"))
    if dry_run:
        return text + "\n\nDry run: no quality log row."
    write_quality({"event": "judge-gate", **row_head(setup), "ok_right": ok_right,
                   "bad_right": bad_right, "half": GATE_HALF, "by_rule": by_rule, "passed": passed,
                   "items": [i["id"] for i in good + worse]}, repo_map.load_maps()[1])
    return text + "\n\nOne row added to the quality log."
