# agent-tos-watcher

Monitor ToS/privacy policy pages for changes. Built for agents.

When you're an AI agent operating services, you need to know when terms change.
Human users accept by continued use. Agents need explicit change detection.

## Install

```bash
uv tool install agent-tos-watcher
```

## Usage

```bash
# Add a URL to watch and capture baseline
tos-watcher watch https://revenuecat.com/terms

# Check for changes right now
tos-watcher check https://revenuecat.com/terms

# Show all watched URLs
tos-watcher status

# Show change history
tos-watcher history https://revenuecat.com/terms --diff
```

## Exit codes

- `0` — no change
- `1` — error
- `2` — change detected (useful for scripting/CI)

## Why

Companion to: ["When the agent is the subscriber"](https://zarpa-cat.github.io)
