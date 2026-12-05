"""Names under a runtime's config dir that load as code.

Both the lead key and the seat key hash this file. Inside a runtime's writable state dir, what
loads as code or config in the user's NEXT, unsandboxed session stays read-only: a contained
agent must not plant a hook there. Sessions, caches, logs, and the vendor's own credential
refresh stay writable.
"""

# .bw-staging: where `bw guard install kimi` stages config.toml, out of a running Kimi lead's reach.
KIMI_CODE = ["bin", "config.toml", "tui.toml", "mcp.json", "AGENTS.md", "skills", "plugins", "hooks", "agents",
             ".bw-staging"]
PI_CODE = ["extensions", "settings.json", "models.json", "skills", "prompts", "themes", "AGENTS.md", "SYSTEM.md", "APPEND_SYSTEM.md"]
# A Codex bypass lead's private home (lead/codexhome.py): names that load as code or config. They stay
# read-only to the lead; bw rewrites config.toml and AGENTS.md at each start. `.env` and
# `managed_config.toml` load at startup too; `packages` and `bin` hold a Codex install.
CODEX_LEAD_CODE = ["config.toml", "managed_config.toml", ".env", "AGENTS.md", "AGENTS.override.md", "prompts",
                   "hooks.json", "hooks", "skills", "rules", "plugins", "packages", "bin", "computer-use"]
# Codex 0.172 features that act through a process outside the lead's sandbox (a browser, the desktop, a
# remote plugin, an app connector) or load code bw does not see. A bypass lead runs with each off, and
# bw checks from inside the sandbox that each stays off.
CODEX_OUTSIDE_FEATURES = ["computer_use", "browser_use", "browser_use_external", "browser_use_full_cdp_access",
                          "in_app_browser", "in_app_local_automation", "apps", "plugins", "remote_plugin"]
