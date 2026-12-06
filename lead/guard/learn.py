"""learn.py — guard learned rules (lead approvers, Phase D): which calls may become a rule, and the
read-only candidates report.

A learned rule is one exact argument vector, bound to a key, a project, and a cwd. Part 1 (this file
today) decides nothing: it says which calls are eligible and which vectors marks would suggest.
The design is docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md.
"""
import re

from . import lexer

LEARNABLE = ("gray:unknown-command",)
MAX_ARGS = 12
_PROGRAM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

# Programs that act outside the OS floor or the machine, or turn any argument into code. A floor, not
# a proof (the design's "The refused set"). Casefolded: the default macOS volume ignores case.
REFUSED = frozenset(n.casefold() for n in (
    # wrappers
    "command", "builtin", "exec", "env", "xargs", "sudo", "doas", "timeout", "nohup", "nice", "stdbuf",
    "time", "caffeinate", "script", "watch", "parallel",
    # interpreters and shells the rules do not already handle
    "osascript", "awk", "php", "lua", "Rscript", "deno", "bun", "tsx", "ts-node", "ksh", "dash", "fish", "pwsh",
    # fetch-and-run and installers
    "npx", "uvx", "bunx", "pnpm", "yarn", "pip", "pipx", "uv", "brew",
    # network and remote-effect tools
    "ssh", "scp", "sftp", "rsync", "curl", "wget", "http", "xh", "aria2c", "nc", "open", "aws", "gcloud", "az",
    "fly", "vercel", "helm", "kubectl",
    # the rules decide their known subcommands; an unknown one is not learned (a git alias can run a shell)
    "gh", "git",
))


def eligible(text):
    """(argv, None) when `text` may be learned or matched as one exact vector, else (None, reason).
    The checks run on the original text, in this order: `[REDACTED]` holds `[`, and the lexer expands `~`."""
    if "#" in text:
        return None, "comment"  # the lexer drops a comment, and the judge saw it
    if "[REDACTED]" in text:
        return None, "redacted"
    if "~" in text:
        return None, "tilde"
    if any(c in text for c in "*?["):
        return None, "glob"  # quoted or not: the lexer keeps one quote flag per word
    try:
        toks = lexer.lex(text, "")
    except ValueError:
        return None, "unparsed"
    if not toks:
        return None, "empty"
    if any(isinstance(t, lexer.Op) for t in toks):
        return None, "operator"
    if any(t.unexpanded for t in toks):
        return None, "expansion"
    argv = tuple(t.text for t in toks)
    if not _PROGRAM.match(argv[0]):
        return None, "program-path"  # a path, an assignment prefix, or an odd name
    if argv[0].casefold() in REFUSED:
        return None, "refused-program"
    if len(argv) - 1 > MAX_ARGS:
        return None, "too-many-args"
    return argv, None
