"""The channel of the verdict judge: how `scrat judge` reaches its model.

The `[judge]` table of scrat.toml (scrat.local.toml for one device) sets it:
- channel: "off" (the default: no model call, no key, no login), "claude-api" or "claude-cli".
- model (default claude-haiku-5-5) and effort (default medium). A change of either needs a new judge gate run.
- credential: claude-api only. The scrat creds name that gives CLAUDE_API_KEY. With no name
  and no CLAUDE_API_KEY, the Anthropic SDK finds ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an `ant auth login` profile.
One run can use another channel: `scrat judge --channel X`, or the environment variable SCRAT_JUDGE_CHANNEL. The
flag wins over the variable, and the variable wins over the config.
- claude-api: the Anthropic Python SDK, messages.create with a JSON schema and the effort.
- claude-cli: `claude -p` with the Claude Code login of the developer (no API key; not --bare, which never reads the
  login). No tools, no MCP servers, no settings files, so none of our hooks run; no session file.
Each channel has one form: ask(system, schema, text) gives the JSON answer, or None after a refusal, a cut answer or a
bad answer. It stops the run (SystemExit) when the model cannot be reached at all. Only Claude channels for now.
"""
from dataclasses import dataclass
import json
import shutil
import subprocess

OFF, API, CLI = "off", "claude-api", "claude-cli"
CHANNELS = (OFF, API, CLI)
ENV = "SCRAT_JUDGE_CHANNEL"
MODEL, EFFORT = "claude-haiku-5-5", "medium"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
KEY = "CLAUDE_API_KEY"
URL = "SCRAT_CLAUDE_URL"                     # tests only: a fake Messages API
CLAUDE_BIN = "SCRAT_CLAUDE_BIN"              # tests only: a fake claude command
MAX_TOKENS, API_TIMEOUT, CLI_TIMEOUT = 8000, 120.0, 300
OFF_TEXT = (f"The judge is off: no model call. To turn it on, set channel = \"{API}\" or \"{CLI}\" in the [judge] "
            f"table of scrat.toml (scrat.local.toml for this device), or run with --channel or {ENV}.")


@dataclass(frozen=True)
class Settings:
    channel: str = OFF
    model: str = MODEL
    effort: str = EFFORT
    credential: str = ""


def settings(cfg, env, flag=None):
    """The judge settings of this run: the flag, else the environment variable, else the [judge] table."""
    table = cfg.get("judge") or {}
    channel = str(flag or env.get(ENV) or table.get("channel") or OFF).strip().lower()
    if channel not in CHANNELS:
        raise SystemExit(f"Unknown judge channel {channel!r}: use one of {', '.join(CHANNELS)}.")
    effort = str(table.get("effort") or EFFORT)
    if effort not in EFFORTS:
        raise SystemExit(f"Unknown judge effort {effort!r} in the [judge] table: use one of {', '.join(EFFORTS)}.")
    return Settings(channel, str(table.get("model") or MODEL), effort, str(table.get("credential") or ""))


def one_line(text, size=200):
    return " ".join(str(text or "").split())[:size]


class AnthropicApi:
    """The Anthropic Messages API. The client is made at the first call: a run that the rule decides needs no key."""

    def __init__(self, setup, env):
        self.setup, self.env, self.api = setup, env, None

    def run_hint(self):
        from . import repo_map
        home = f'scrat --home "{repo_map.ROOT.as_posix()}"'
        return f"{home} creds run {self.setup.credential or '<name>'} -- {home} judge"

    def client(self):
        import anthropic
        key = self.env.get(KEY)
        if not key and self.setup.credential:
            raise SystemExit(f"No {KEY}: run it under {self.run_hint()}")
        return anthropic.Anthropic(api_key=key or None, base_url=self.env.get(URL) or None, timeout=API_TIMEOUT)

    def ask(self, system, schema, text):
        import anthropic
        self.api = self.api or self.client()
        who = self.setup.credential or "the Anthropic credential"
        try:
            response = self.api.messages.create(
                model=self.setup.model, max_tokens=MAX_TOKENS, system=system,
                output_config={"effort": self.setup.effort, "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": text}])
        except anthropic.AuthenticationError:
            raise SystemExit(f"The Anthropic API refused the key of {who}: ask the owner to check it.")
        except anthropic.RateLimitError:
            raise SystemExit("The Anthropic API rate limit stays after the retries: run it again later.")
        except anthropic.APIStatusError as error:
            raise SystemExit(f"The Anthropic API answered {error.status_code}: {one_line(error.message)}")
        except anthropic.APIConnectionError:
            raise SystemExit("No connection to the Anthropic API.")
        except TypeError as error:                       # the SDK found no key, no token and no profile
            if "authentication" not in str(error):
                raise
            raise SystemExit(f"No Anthropic credential. Set [judge] credential and run it under {self.run_hint()}, "
                             f"or set ANTHROPIC_API_KEY, or run ant auth login, or use --channel {CLI}.")
        if response.stop_reason != "end_turn":
            return None
        try:
            return json.loads(next((b.text for b in response.content if b.type == "text"), ""))
        except ValueError:
            return None


class ClaudeCli:
    """`claude -p` (Claude Code print mode) with the developer's login. The note text goes on stdin."""

    def __init__(self, setup, env):
        self.setup, self.env = setup, env

    def command(self, system, schema):
        found = self.env.get(CLAUDE_BIN) or shutil.which("claude")
        if not found:
            raise SystemExit(f"No claude command: install Claude Code and log in, or use --channel {API}.")
        return [found, "-p", "--model", self.setup.model, "--effort", self.setup.effort, "--system-prompt", system,
                "--json-schema", json.dumps(schema), "--output-format", "json", "--tools", "",
                "--no-session-persistence", "--setting-sources", "", "--settings", '{"disableAllHooks": true}',
                "--strict-mcp-config"]

    def ask(self, system, schema, text):
        try:
            out = subprocess.run(self.command(system, schema), input=text, capture_output=True, text=True,
                                 encoding="utf-8", timeout=CLI_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise SystemExit(f"claude -p gave no answer in {CLI_TIMEOUT} s: run it again later.")
        return cli_answer(out.stdout, out.stderr, out.returncode)


def cli_answer(stdout, stderr, code):
    """The JSON answer of `claude -p --output-format json --json-schema`: its structured_output."""
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise SystemExit(f"claude -p failed (exit {code}): {one_line(stderr or stdout)}")
    kind = str(data.get("subtype") or "")
    if kind.startswith("error_max_structured_output"):
        return None                                      # no answer that fits the schema
    if data.get("is_error") or code != 0:
        raise SystemExit(f"claude -p failed ({kind or f'exit {code}'}): {one_line(data.get('result') or stderr)}")
    answer = data.get("structured_output")
    return answer if isinstance(answer, dict) else None


def open_channel(setup, env):
    """The channel object of the settings, or None when the judge is off."""
    return {API: AnthropicApi, CLI: ClaudeCli}.get(setup.channel, lambda *_: None)(setup, env)
