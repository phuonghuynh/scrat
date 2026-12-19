"""`scrat judge setup --channel C [--credential NAME] [--local] [--no-test]`: turn the verdict judge on, step by step.

1. Write the `[judge]` table: channel, model, effort and (claude-api) credential, in scrat.toml, or with --local in
   scrat.local.toml (this device only). The other lines of the file stay.
2. One test call with a fixed text, no note text: a page whose port changed from 22 to 2222. The answer must be
   `stale`. --no-test skips it. claude-api with a credential needs `scrat creds run NAME -- scrat judge setup ...`.
3. `scrat judge candidates`: the gate candidates in eval/judge-gate.toml.
4. The next steps: the owner labels each item (ok, stale or wrong), then `scrat judge gate`. A passed gate counts
   for one channel, model, effort and prompt version.
"""
from pathlib import Path
import re

from . import judge_channel

TEST_ITEM = {"repo": "memory", "path": "example/server.md", "version": "test"}
TEST_TEXTS = ("# Server\n\nSSH listens on port 22.\n", "# Server\n\nSSH listens on port 2222.\n", [])


def toml_value(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_table(text, table, values):
    """The TOML text with `key = value` lines of one table set. Other tables, keys and comments stay. A table that is
    not there is added at the end."""
    lines = text.splitlines()
    head = next((i for i, line in enumerate(lines) if line.strip() == f"[{table}]"), None)
    if head is None:
        body = [f"[{table}]"] + [f"{k} = {toml_value(v)}" for k, v in values.items()]
        return text.rstrip("\n") + ("\n\n" if text.strip() else "") + "\n".join(body) + "\n"
    end = next((i for i in range(head + 1, len(lines)) if lines[i].lstrip().startswith("[")), len(lines))
    while end > head + 1 and not lines[end - 1].strip():
        end -= 1                                              # new keys go before the blank lines of the table end
    for key, value in values.items():
        pattern = re.compile(rf"^(\s*){re.escape(key)}\s*=\s*(?:\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^#\s]+)(\s*#.*)?$")
        at = next((i for i in range(head + 1, end) if pattern.match(lines[i])), None)
        if at is None:
            lines.insert(end, f"{key} = {toml_value(value)}")
            end += 1
        else:
            found = pattern.match(lines[at])
            lines[at] = f"{found.group(1)}{key} = {toml_value(value)}{found.group(2) or ''}"
    return "\n".join(lines) + "\n"


def test_call(setup, env):
    """(the line for the report, passed). One model call with the fixed text."""
    from . import judge
    channel = judge_channel.open_channel(setup, env)
    verdict, reason, by = judge.judge_one(TEST_ITEM, TEST_TEXTS, channel.ask)
    passed = verdict == "stale" and by == "model"
    return (f"Test call ({setup.channel}, {setup.model}): {verdict} ({reason}). "
            + ("The channel works." if passed else "Expected stale: check the channel, then run the setup again.")
            ), passed


def run(home, channel, credential="", local=False, model=None, effort=None, test=True, env=None):
    """The report lines, and the exit code."""
    import os
    from . import judge, repo_map
    env = os.environ if env is None else env
    if channel not in judge_channel.CHANNELS:
        raise SystemExit(f"Unknown channel {channel!r}: use one of {', '.join(judge_channel.CHANNELS)}.")
    values = {"channel": channel}
    if model:
        values["model"] = model
    if effort:
        values["effort"] = effort
    if channel == judge_channel.API and credential:
        values["credential"] = credential
    shared, local_file = repo_map.config_paths(Path(home))
    target = local_file if local else shared
    if not target.is_file() and not local:
        raise SystemExit(f"No {target.name} in {home}: run scrat init first, or give --local.")
    text = target.read_text(encoding="utf-8") if target.is_file() else ""
    target.write_text(set_table(text, "judge", values), encoding="utf-8")
    lines = [f"[judge] in {target.name}: " + ", ".join(f"{k} = {v}" for k, v in values.items())]
    if channel == judge_channel.OFF:
        return lines + ["The judge is off: no model call."], 0
    cfg = repo_map.load_maps()[0]                       # read again: it has the new [judge] table
    setup = judge_channel.settings(cfg, env)
    if channel == judge_channel.API:
        lines.append("The judge sends note text to Anthropic through the API. It needs the extra: "
                     "[kit] extras = [\"quality\"], then install scrat again.")
    else:
        lines.append("The judge sends note text to Anthropic through Claude Code, with your login and plan limits.")
    code = 0
    if test:
        line, passed = test_call(setup, env)
        lines.append(line)
        code = 0 if passed else 1
    lines.append(judge.candidates(cfg))
    lines.append("Next: give each item of eval/judge-gate.toml a label (ok, stale or wrong), then run "
                 "`scrat judge gate`. The judge numbers count after a passed gate.")
    return lines, code
