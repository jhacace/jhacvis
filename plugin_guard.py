"""Let Jhacvis use the skills of the plugins you install for coding, but keep out the ones that would change how it behaves.

Jhacvis (the web app and its background jobs) runs Claude through the Agent SDK with your *user* settings, so your MCP connectors
and plugins are available to it. Plugins that only add skills and commands are welcome: Jhacvis can use them whenever a task calls for
one. A plugin that registers a SessionStart, SubagentStart or UserPromptSubmit hook, though, rewrites the model's behaviour on every
session or message (Caveman makes the replies terse, Superpowers and Ponytail inject their own rules), which would fight Jhacvis's own
voice and cost tokens on every call. Those are switched OFF for Jhacvis only (your own Claude Code sessions keep them).
state/plugin_policy.json can override: {"allow": ["name@marketplace"], "deny": ["name@marketplace"]}.
"""
import json
from pathlib import Path

BEHAVIOUR_HOOKS = {"SessionStart", "SubagentStart", "UserPromptSubmit"}


def _events(obj, base: Path, depth: int = 0) -> set[str]:
    """Hook events named by a plugin manifest's `hooks`: an inline mapping, a path to a hooks file, or a list of either."""
    ev: set[str] = set()
    if depth > 3:
        return ev
    if isinstance(obj, str):
        obj = [obj]
    if isinstance(obj, list):
        for x in obj:
            if isinstance(x, str):
                try:
                    f = (base / x).resolve()
                    if base.resolve() in f.parents:           # only files inside the plugin itself
                        ev |= _events(json.loads(f.read_text()), base, depth + 1)
                except (OSError, ValueError):
                    pass
            else:
                ev |= _events(x, base, depth + 1)
    elif isinstance(obj, dict):
        inner = obj.get("hooks", obj)
        if isinstance(inner, dict):
            ev |= set(inner)
    return ev


def _hook_events(path: Path) -> set[str]:
    ev: set[str] = set()
    try:
        ev |= _events(json.loads((path / ".claude-plugin" / "plugin.json").read_text()).get("hooks"), path)
    except (OSError, ValueError, AttributeError):
        pass
    try:
        ev |= _events(json.loads((path / "hooks" / "hooks.json").read_text()), path)
    except (OSError, ValueError):
        pass
    return ev


def rewrites_behaviour(plugin_key: str, home: Path) -> bool:
    try:
        inst = json.loads((home / ".claude" / "plugins" / "installed_plugins.json").read_text()).get("plugins", {}).get(plugin_key, [])
    except (OSError, ValueError, AttributeError):
        return True                           # cannot tell what it does: keep it out
    paths = [Path(e["installPath"]) for e in inst if isinstance(e, dict) and e.get("installPath")]
    if not paths:
        return True
    return any(_hook_events(p) & BEHAVIOUR_HOOKS for p in paths)


def settings(home: Path | None = None, policy_file: Path | None = None, all_off: bool = False) -> str:
    home = home or Path.home()
    try:
        enabled = json.loads((home / ".claude" / "settings.json").read_text()).get("enabledPlugins", {})
    except (OSError, ValueError, AttributeError):
        enabled = {}
    try:
        pol = json.loads((policy_file or Path(__file__).parent / "state" / "plugin_policy.json").read_text())
    except (OSError, ValueError):
        pol = {}
    allow, deny = set(pol.get("allow", [])), set(pol.get("deny", []))
    off = {k: False for k, on in enabled.items() if on and (all_off or k in deny or (k not in allow and rewrites_behaviour(k, home)))}
    return json.dumps({"enabledPlugins": off})


def background() -> dict:
    """ClaudeAgentOptions keywords for UNATTENDED jobs (calendar, Slack, tickets, notes). They never use a skill, so every plugin is switched off and
    skills and slash commands are not loaded at all: about 4,000 fewer input tokens, and 43% less cost, on every call (measured)."""
    return {"settings": settings(all_off=True), "extra_args": {"disable-slash-commands": None}}
