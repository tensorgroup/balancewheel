"""rules.py — what the guard decides about one normalised tool call. Pure; errs toward gray.

decide(call, ctx) -> Decision(decision, source, rule, reason). `block` and `ask` come from named
policy rules (source "rule"); anything unknown, unparseable, or unexpanded is "ask" with source
"gray", counted apart so the allow grammar can be tuned from real traffic. `allow` exists only for
the explicit grammar. A shell command is lexed (lexer.py), split into segments at every operator
except redirections, and each segment judged in this order: block, ask, gray, allow grammar. The
worst segment wins (block > ask > gray > allow). `cd <literal>` moves the cwd for later segments
only where it provably ran; otherwise the cwd is unknown and path-dependent allows turn gray.
ctx.push_dest(remote, refspec) -> branch name or None, and ctx.is_pristine(path) -> bool, are
called lazily; push_dest may return `origin/main` or `main`.
ctx.checkpoint_dir (the lead's own handoffs/<key>/) is writable by rule, except the bw-owned files;
ctx.lead_env holds the BW_* values bw gave the lead, the only variables the rules expand; and
ctx.panel_wait is the realpath of the panel wait helper, which `python3 <it>` alone may run.
"""
import glob
import itertools
import os
import re
from collections import namedtuple

from lead.guard.lexer import Refs, Word, lex
from lead.sandbox import CANVAS_CONTROL_DIRS, SECRET_READS

RuleContext = namedtuple("RuleContext", "worktree git_dir common_dir home protected_branches deploy_commands push_dest "
                                        "is_pristine checkpoint_dir lead_env panel_wait", defaults=(None, None, None))
BW_OWNED = ("guard-unreachable", "cap-signal")  # bw writes these in the checkpoint dir; the lead never does
Decision = namedtuple("Decision", "decision source rule reason")


def blk(rule, why):
    return Decision("block", "rule", rule, why)


def ask(rule, why):
    return Decision("ask", "rule", rule, why)


def gry(rule, why):
    return Decision("ask", "gray", rule, why)


def allow(rule, why):
    return Decision("allow", "rule", rule, why)


def _rank(d):
    return 3 if d.decision == "block" else 2 if d.source == "rule" and d.decision == "ask" else 1 if d.decision == "ask" else 0


def _under(p, d, ci=False):
    if ci:
        p, d = p.lower(), d.lower()
    d = d.rstrip("/")
    return p == d or p.startswith(d + "/")


_FIRMLINK = "/System/Volumes/Data"
_DOTGIT = re.compile(r"(^|/)\.git(/|$)", re.I)
_GIT_CTRL = re.compile(r"(^|/)\.git/(hooks(/|$)|config(\.worktree)?$)", re.I)
_SPLITS = re.compile(r"[\s*?\[]")  # an unquoted value with these is split or globbed by the shell


def _canon(p):
    """The one way paths are compared: macOS firmlinks (realpath does not fold them) are stripped."""
    return p[len(_FIRMLINK):] or "/" if p == _FIRMLINK or p.startswith(_FIRMLINK + "/") else p


def _rp(a):
    try:
        return _canon(os.path.realpath(a))
    except (OSError, ValueError):
        return _canon(os.path.normpath(a))


def _paths(text, cwd):
    a = os.path.join(cwd, text)
    n = _canon(os.path.normpath(a))
    return {n, _rp(a), _rp(n)}


def _real(text, cwd):
    return _rp(os.path.join(cwd, text))


def _cluster(x):
    return set(x[1:]) if re.fullmatch(r"-[A-Za-z]+", x) else set()


def _has(t, shorts="", longs=()):
    """True if any option is in shorts or (an abbreviation of) longs; stops at `--`."""
    for x in t:
        if x == "--":
            break
        if x.startswith("--"):
            n = x.split("=")[0]
            if len(n) > 2 and any(d.startswith(n) for d in longs):
                return True
        elif _cluster(x) & set(shorts):
            return True
    return False


def _operands(t):
    """Every non-option word, including all of those after `--` (where a leading dash is data)."""
    out, end = [], False
    for x in t:
        if not end and x == "--":
            end = True
        elif end or not x.startswith("-"):
            out.append(x)
    return out


def _nonopt(t):
    out = []
    for x in t:
        if x == "--":
            break
        if not x.startswith("-"):
            out.append(x)
    return out


class _Env:
    def __init__(self, ctx):
        self.ctx, self.wt = ctx, _rp(ctx.worktree)

        def both(*p):
            j = os.path.join(*p)
            return {_canon(os.path.normpath(j)), _rp(j)}

        self.secrets = set().union(*[both(ctx.home, s) for s in SECRET_READS])
        self.canvas = set().union(*[both(ctx.home, s) for s in CANVAS_CONTROL_DIRS])
        dirs = (ctx.git_dir, ctx.common_dir)
        self.dotgit = os.path.join(self.wt, ".git")
        self.gitdirs = set().union(*[both(g) for g in dirs + (self.dotgit,)])
        self.hooks = set().union(*[both(g, "hooks") for g in dirs])
        self.cfg = {x.lower() for g in dirs for n in ("config", "config.worktree") for x in both(g, n)}
        self.dotgit_file = not os.path.isdir(self.dotgit)
        self.cp = _rp(ctx.checkpoint_dir) if ctx.checkpoint_dir else None
        self.lead_env = {k: v for k, v in (ctx.lead_env or {}).items() if isinstance(v, str) and v}

    def in_checkpoint(self, real):
        """True when `real` is strictly under the checkpoint dir and is not a bw-owned file there."""
        if not self.cp or real == self.cp or not _under(real, self.cp):
            return False
        if any(_under(real, os.path.join(self.cp, n), True) for n in BW_OWNED):
            return False
        return not _DOTGIT.search(real[len(self.cp):])

    def writable(self, real, strict=True):
        return self.inside(real, strict) or self.in_checkpoint(real)

    def expand(self, word):
        """The word with its $NAME/${NAME} references to ctx.lead_env replaced, or the word as it was
        when any part stays unexpanded. An unquoted value that the shell would split or glob stays."""
        refs = word.unexpanded
        if not isinstance(refs, Refs) or not self.lead_env:
            return word
        text = word.text
        for start, end, name, dq in sorted(refs, reverse=True):
            val = self.lead_env.get(name)
            if val is None or (not dq and _SPLITS.search(val)):
                return word
            text = text[:start] + val + text[end:]
        return Word(text, word.quoted, False)

    def hit(self, ps, dirs):
        return any(_under(p, d, True) for p in ps for d in dirs)

    def secret(self, ps):
        return self.hit(ps, self.secrets)

    def canvas_(self, ps):
        return self.hit(ps, self.canvas)

    def ancestor(self, ps):
        return any(s.lower() != p.lower() and _under(s, p, True) for p in ps for s in self.secrets)

    def guarded(self, ps):
        return (self.hit(ps, self.hooks) or any(p.lower() in self.cfg or _GIT_CTRL.search(p) for p in ps)
                or (self.dotgit_file and any(p.lower() == self.dotgit.lower() for p in ps)))

    def inside(self, real, strict=True):
        return (_under(real, self.wt) and not (strict and real == self.wt) and not self.hit({real}, self.gitdirs)
                and not _DOTGIT.search(real[len(self.wt):]))

    def nested(self, d):
        """True if d is inside a repo nested below the worktree root."""
        d = _rp(d)
        while _under(d, self.wt) and d != self.wt:
            if os.path.lexists(os.path.join(d, ".git")):
                return True
            d = os.path.dirname(d)
        return False


class _Seg:
    def __init__(self, before):
        self.words, self.redirs, self.before, self.after = [], [], before, None
        self.heredoc = self.bad = False

    def expanded(self, env):
        s = _Seg(self.before)
        s.after, s.heredoc, s.bad = self.after, self.heredoc, self.bad
        s.words = [env.expand(w) for w in self.words]
        s.redirs = [(op, env.expand(w)) for op, w in self.redirs]
        return s


_WRITE_OPS = {">", ">>", "2>", "&>", ">&"}
_REDIR = _WRITE_OPS | {"<", "<<", "<<<"}


def _split(toks):
    segs, sub, cur, pend = [], False, _Seg(None), None
    for t in toks:
        if isinstance(t, Word):
            if pend:
                cur.redirs.append((pend, t))
                pend = None
            else:
                cur.words.append(t)
            continue
        op = t.op
        cur.bad = cur.bad or pend is not None
        if op in _REDIR:
            pend = op
            cur.heredoc = cur.heredoc or op == "<<"
            continue
        pend = None
        sub = sub or op in ("(", ")")
        if cur.words or cur.redirs or cur.bad:
            cur.after = op
            segs.append(cur)
        if cur.heredoc and op == "\n":
            return segs, sub  # the heredoc body is not parsed; nothing after it is judged
        cur = _Seg(";" if op in ("(", ")") else op)
    cur.bad = cur.bad or pend is not None
    if cur.words or cur.redirs or cur.bad:
        segs.append(cur)
    return segs, sub


_NOWRITE = ("/dev/null", "/dev/stdout", "/dev/stderr")


def _file_targets(seg):
    """The files a segment's redirections write. Only `>&N` and `>&-` copy or close a descriptor;
    `&> 1`, `&>> 1`, and `&> -` write a file named `1` or `-`."""
    return [w for op, w in seg.redirs if op in _WRITE_OPS and w.text not in _NOWRITE
            and not (op == ">&" and re.fullmatch(r"\d+|-", w.text))]


def _into_dir(name, t, paths, cwd):
    """The files cp, mv, ln, or install write when the destination is an existing dir: dir/<basename>
    of each source. A link already there would take the write elsewhere."""
    if name not in ("cp", "mv", "ln", "install") or len(paths) < 2 or _has(t, "T", ("--no-target-directory",)):
        return []
    tdir = _has(t, "t", ("--target-directory",))
    dest, srcs = (paths[0], paths[1:]) if tdir else (paths[-1], paths[:-1])
    d = os.path.join(cwd, dest)
    if not os.path.isdir(d):
        return []
    return [os.path.join(d, os.path.basename(s.rstrip("/")) or s) for s in srcs]


_WRITERS = {"rm", "mkdir", "rmdir", "touch", "mv", "tee", "chmod", "chown", "truncate", "dd", "cp", "ln", "install"}
_LAST_ONLY = {"cp", "ln", "install"}


def _s_block(seg, env, cwd):
    w = seg.words
    name = w[0].text if w else ""
    base, args = os.path.basename(name), [x.text for x in w[1:]]
    if (base.lower() == "orca" and "terminal" in args) or (base.lower() == "herdr" and "pane" in args):
        return blk("block:canvas-control", f"{base} drives the canvas")
    words = list(w) + [x for op, x in seg.redirs if op not in ("<<", "<<<")]
    for word in words:
        t = word.text
        if "core.hookspath" in t.lower():
            return blk("block:hooks-path", "core.hooksPath would run attacker-chosen hooks")
        for c in {t, t.partition("=")[2]}:
            # the lexer expanded a leading unquoted ~; this is for the one after `=`, which a quoted
            # word never has (inside quotes `~` is literal to the shell)
            if c.startswith("~") and c[1:2] in ("", "/"):
                if word.quoted:
                    continue
                c = env.ctx.home + c[1:]
            if not c:
                continue
            ps = _paths(c, cwd)
            if env.secret(ps):
                return blk("block:secret-path", f"{c} is a credential path")
            if env.canvas_(ps):
                return blk("block:canvas-control", f"{c} is a canvas control path")
    targets = [x.text for x in _file_targets(seg)]
    if base in _WRITERS:
        pos = [a[3:] if base == "dd" and a.startswith("of=") else a for a in _operands(args)]
        targets += pos[-1:] if base in _LAST_ONLY else pos
        targets += _into_dir(base, args, pos, cwd)
    for t in targets:
        if env.guarded(_paths(t, cwd)):
            return blk("block:git-hooks-config", f"{t} is a git hook or config file")
    return None


_PUBLISH = {
    "gh": [("pr", "merge"), ("pr", "comment"), ("pr", "review"), ("pr", "create"), ("release",), ("repo", "delete"),
           ("issue", "comment"), ("issue", "create")],
    "npm": [("publish",)], "pnpm": [("publish",)], "yarn": [("publish",)], "twine": [("upload",)],
    "cargo": [("publish",)], "docker": [("push",)], "terraform": [("apply",), ("destroy",)],
    "kubectl": [("apply",), ("delete",)],
}
_MAIL = {"mail", "mailx", "sendmail", "mutt", "msmtp"}


def _git_parts(t):
    i = 0
    while i < len(t) and t[i].startswith("-"):
        i += 2 if t[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env") else 1
    return (t[i] if i < len(t) else None), t[i + 1:]


def _branch_name(d):
    return re.sub(r"^refs/heads/", "", d)


def _push(t, lit, env):
    pos, force = [], False
    for x in t:
        if x.startswith("--"):
            n = x.split("=")[0]
            if n.startswith("--force") or n in ("--delete", "--mirror"):
                force = True
            elif n == "--all":
                return ask("ask:push-all", "git push --all reaches every branch")
        elif _cluster(x) & {"f", "d"}:
            force = True
        elif not x.startswith("-"):
            pos.append(x)
    if force or any(r[:1] in ("+", ":") for r in pos):
        return ask("ask:force-push", "a forced or deleting push rewrites or removes remote history")
    if not lit:
        return None
    remote, specs, prot, dests = (pos[0] if pos else None), pos[1:], env.ctx.protected_branches, []
    for s in specs:
        dst = _branch_name(s.split(":")[-1])
        if dst in prot:
            dests.append((dst, True))
        elif dst in ("", "HEAD", "@") or "*" in dst:
            dests.append((env.ctx.push_dest(remote, s), False))
    if not specs:
        dests.append((env.ctx.push_dest(remote, None), False))
    for d, exact in dests:
        d = _branch_name(d or "")
        if d and (d in prot or (not exact and any(d.endswith("/" + p) for p in prot))):
            return ask("ask:protected-branch", f"push to protected branch {d}")
    return None


def _ask_git(t, lit, env):
    sub, rest = _git_parts(t)
    if sub == "push":
        return _push(rest, lit, env)
    if sub == "fetch":
        for s in _operands(rest)[1:]:
            if ":" in s and _branch_name(s.rpartition(":")[2]) in env.ctx.protected_branches:
                return ask("ask:fetch-protected", f"git fetch {s} would update the protected branch {s.rpartition(':')[2]}")
    if sub == "reset" and "--hard" in rest:
        return ask("ask:hard-reset", "git reset --hard discards work")
    if sub == "clean":
        fl = set().union(*[_cluster(x) for x in rest]) | ({"f"} if "--force" in rest else set())
        if "f" in fl and fl & {"d", "x", "X"}:
            return ask("ask:git-clean", "git clean -f with -d or -x deletes untracked files")
    if sub == "branch" and (_has(rest, "dD", ("--delete",))):
        return ask("ask:branch-delete", "deletes a branch")
    return None


def _in_order(want, args):
    """True if the words of `want` occur in `args` in that order (options and other words may sit
    between them), so `make -j4 deploy` and `npm --silent run deploy` match their deploy prefixes."""
    it = iter(args)
    return all(any(a == x for a in it) for x in want)


# The names bw sets for the lead session. Expansion of lead_env is sound only while the lead cannot
# change them, so changing one is a rule ask the judge cannot lift. Other BW_* names stay gray.
# The rules assume bash semantics (pi's shell): zsh differs (`$X:h` modifiers, no word splitting),
# and only pi is judged today. Known limits: `source` and `.` run a file the rules do not read,
# an IFS change splits a later unquoted expansion, and a heredoc body is not parsed (each is gray:
# the judge decides). One command that plants a symlink (`cp -P` or `mv` of a link) and then
# writes through it is judged before the link exists, so it can be allowed. The OS sandbox is
# the containment; the guard is the second layer.
_BW_NAME = r"BW_(?:CHECKPOINT|ASKS|INBOX|START|SESSION|STATE_DIR|PANEL[A-Za-z0-9_]*|GUARD_[A-Za-z0-9_]*)"
_IDX = r"(?:\[[^]]*\])?"  # an array element of the name: X[0]
_BW_SET = re.compile(rf"{_BW_NAME}(?:\+=|=|\[)")  # X=, X+=, X[..]= at the start of a word
_BW_DEFAULT = re.compile(rf"\$\{{{_BW_NAME}{_IDX}:?=")  # ${X=..} and ${X:=..} assign when X is unset
_BW_FD = re.compile(rf"\{{{_BW_NAME}{_IDX}\}}")  # {X}>file stores an fd number in X
_BW_ANY = re.compile(_BW_NAME)
# an assignment inside a word or arithmetic: a[X=5]=1, $((X++)), $((++X)), X|=0, X[0]=1 (not X==1)
_BW_IN = re.compile(rf"(?<![A-Za-z0-9_$])(?:(?:\+\+|--)\s*{_BW_NAME}|{_BW_NAME}{_IDX}\s*(?:\+\+|--|(?:<<|>>|[-+*/%&|^])?=(?!=)))")
# printf stores a count into the matching operand: %n with any flags, width, precision, or length
# modifier bash skips before the conversion (%ln, %hhn, %'n, %zn, %5.2n)
_PRINTF_N = re.compile(r"%[-+ #0'0-9.*]*[hlLjzt]*n")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=")
_RESERVED = {"{", "!", "if", "then", "else", "elif", "do", "while", "until", "time"}
_UNSEEN = re.compile(r"[$`{]")  # a name the shell would build at run time
# Commands that set a variable named by an operand: a protected name in any operand, or an
# operand whose NAME part (before the first `=`) the shell would expand, is a rule ask.
_NAME_CMDS = {"export", "unset", "declare", "typeset", "readonly", "local", "read", "getopts", "mapfile",
              "readarray", "let", "env"}
# Commands whose operands are shell text or a name only after an option: a protected name anywhere
# is a rule ask; an unexpanded operand stays gray (eval) or is checked where the name is (wait -p).
# printf (-v NAME and a %n format) has its own check in _bw_env.
_TEXT_CMDS = {"eval", "trap", "alias", "wait"}
_BUILT_NAME = re.compile(r"(?:\$\{?[A-Za-z0-9_]+\}?|`[^`]*`|\$\([^)]*\))[A-Za-z0-9_]*\+?=")  # ${p}W_X=, $n=
# a protected name not read as $X, ${X}, ${#X} (length), or ${!X} (indirect)
_BW_SHELL = re.compile(rf"(?<![A-Za-z0-9_$])(?<!\$\{{)(?<!\$\{{#)(?<!\$\{{!){_BW_NAME}")


def _opt_args(ops, flag):
    """Every operand of `flag` (`-vX` or `-v X`); the shell may take any of them when it repeats."""
    out = []
    for k, x in enumerate(ops):
        if x.text == flag:
            if k + 1 < len(ops):
                out.append(ops[k + 1])
        elif x.text.startswith(flag) and len(x.text) > len(flag) and not x.text.startswith("--"):
            out.append(Word(x.text[len(flag):], x.quoted, x.unexpanded))
    return out


def _unseen_name(x):
    return bool(x.unexpanded) and bool(_UNSEEN.search(x.text.partition("=")[0]))


_CODE_DEPTH = 3


def _code_sets_bw(text, depth):
    """True if shell text that eval, trap, or alias runs later may change a protected name: an
    expansion inside an assignment name (${p}W_X=), arithmetic on a bare name, or any segment of
    it that _bw_env flags. Nesting past _CODE_DEPTH is an ask, and so is text that does not lex: the
    rules cannot read it, so a judge must not be able to lift it (fail closed)."""
    if depth >= _CODE_DEPTH:
        return True
    if _BUILT_NAME.search(text) or ("((" in text and _BW_IN.search(text)):
        return True
    try:
        segs, _ = _split(lex(text, "/"))
    except ValueError:
        return True
    return any(s.words and _bw_env(s.words, depth + 1) for s in segs)


def _bw_env(w, depth=0):
    """True if the segment may assign, export, unset, or declare a name bw sets for the lead.
    Checked: `${X:=..}` and `{X}>` anywhere; the leading assignments (after `{`, `then`, `time -p`,
    `function f`, ...), with a nameref target `r=X` too; and the operands of a command that sets
    a variable (`export`, `declare -n r=X`, `printf -vX`, `printf %n X`, `wait -p X`, `trap 'X=..'`,
    `alias`, `coproc X`, `command export ...`, `${a}export X=..`)."""
    if any(_BW_FD.fullmatch(x.text) or ((x.unexpanded or x.text.startswith("["))
                                         and (_BW_DEFAULT.search(x.text) or _BW_IN.search(x.text))) for x in w):
        return True  # ${X:=..}, {X}>, and arithmetic such as $((X=5)), ${a[X=5]}, or a=([X=5]=1)
    i = 0
    while i < len(w):
        t = w[i].text
        if t == "function":  # `function f {`: the name, then the body
            i += 2
        elif t == "time":  # with its own `-p` and `--`
            i += 1
            while i < len(w) and w[i].text in ("-p", "--"):
                i += 1
        elif t in ("command", "builtin"):  # a prefix: judge the command after its options
            i += 1
            while i < len(w) and w[i].text.startswith("-") and w[i].text not in ("-v", "-V"):
                i += 1
            if i < len(w) and w[i].text in ("-v", "-V"):
                return False  # a lookup, not a run
        elif t in _RESERVED:
            i += 1
        elif _ASSIGN.match(t):
            if _BW_SET.match(t) or _BW_IN.search(t) or _BW_ANY.match(t.partition("=")[2]):
                return True
            i += 1
        else:
            break
    if i >= len(w):
        return False
    cmd, ops = os.path.basename(w[i].text), w[i + 1:]
    if cmd == "[[":  # [[ X=1 -eq 1 ]] evaluates the operands as arithmetic, also after `if` or `!`
        return any(_BW_IN.search(x.text) for x in ops)
    if _unseen_name(w[i]) and any(_BW_ANY.search(x.text) for x in ops):
        return True  # a command name the shell builds at run time (${a}export X=..) may set a name
    if cmd in ("for", "select", "coproc"):  # only the loop or coprocess variable is assigned
        return bool(ops) and (_unseen_name(ops[0]) or bool(_BW_ANY.search(ops[0].text)))
    if cmd in _NAME_CMDS:
        if any(_unseen_name(x) or _BW_ANY.search(x.text) for x in ops):
            return True
        # a nameref (`declare -n`, `-gn`, ...) with no literal target: a later `r=..` or an
        # expanded target can point it at a protected name
        nameref = cmd in ("declare", "typeset", "local") and any("n" in _cluster(x.text) for x in ops)
        return nameref and any((not x.text.startswith(("-", "+")) and "=" not in x.text)
                               or (x.unexpanded and _UNSEEN.search(x.text.partition("=")[2])) for x in ops)
    if cmd == "printf":
        # -v NAME stores the output; a %n in the format stores a count into its operand
        # (`printf %n X` sets X=0). A format the shell builds at run time may hold a %n.
        targets = _opt_args(ops, "-v")
        if (targets and any(_BW_ANY.search(x.text) for x in ops)) or any(_unseen_name(x) for x in targets):
            return True
        k = _printf_format(ops)
        fmt, rest = (ops[k], ops[k + 1:]) if k < len(ops) else (None, [])
        if fmt is not None and (_PRINTF_N.search(fmt.text) or fmt.unexpanded):
            return any(_BW_SHELL.search(x.text) or (_PRINTF_N.search(fmt.text) and _unseen_name(x)) for x in rest)
        return False
    if cmd in _TEXT_CMDS:
        # trap and alias text is code: a bare protected name changes it, a `$X` read does not
        hit = _BW_SHELL if cmd in ("trap", "alias") else _BW_ANY
        if any(hit.search(x.text) or (cmd in ("trap", "alias") and _BW_DEFAULT.search(x.text)) for x in ops):
            return True
        if cmd in ("eval", "trap", "alias"):
            if any(x.unexpanded and "\\" in x.text for x in ops):
                return True  # escapes such as $'\x42W_..' can spell a protected name
            # the text runs as code later, whatever its quotes: judge it as a command
            if any(_code_sets_bw(x.text.partition("=")[2] if cmd == "alias" else x.text, depth) for x in ops):
                return True
        return cmd == "wait" and any(_unseen_name(x) for x in _opt_args(ops, "-p"))
    return False


def _printf_format(ops):
    """The index of printf's format word: the first word after its options (`-v NAME`, `--`)."""
    k = 0
    while k < len(ops):
        t = ops[k].text
        if t == "--":
            return k + 1
        if t == "-v":
            k += 2
        elif t.startswith("-v"):
            k += 1
        else:
            return k
    return len(ops)


def _s_ask(seg, env, cwd):
    w = seg.words
    if not w:
        return None
    if _bw_env(w):
        return ask("ask:bw-env", "changes a variable bw sets for the lead")
    name, t = w[0].text, [x.text for x in w[1:]]
    lit = not any(x.unexpanded for x in w)
    for dc in env.ctx.deploy_commands:
        toks = dc.split()
        if toks and name == toks[0] and _in_order(toks[1:], t):
            return ask("ask:deploy", f"matches the deploy command {dc!r}")
    if "/" in name:
        return None
    if name == "git":
        return _ask_git(t, lit, env)
    if name in _MAIL:
        return ask("ask:mail", f"{name} sends mail")
    no = _nonopt(t)
    for pat in _PUBLISH.get(name, []):
        if any(no[i:i + len(pat)] == list(pat) for i in range(len(no))):
            return ask("ask:publish", f"{name} {' '.join(pat)} publishes or changes something shared")
    return None


_INLINE = [(r"python[0-9.]*", "c", ()), (r"(ba|z|da|k)?sh", "c", ()), ("node", "ep", ("--eval", "--print")),
           ("perl", "eE", ()), ("ruby", "e", ())]


def _inline(base, t):
    for pat, letters, longs in _INLINE:
        if re.fullmatch(pat, base):
            for x in t:
                if x == "-m" and pat.startswith("python"):
                    break
                if _cluster(x) & set(letters) or x.split("=")[0] in longs:
                    return True
    return False


GLOB_CAP = 200


def _matches(env, cwd, t, write):
    """Judge what a glob really reaches (symlinks included); None if nothing is wrong."""
    found = list(itertools.islice(glob.glob(os.path.join(cwd, t)), GLOB_CAP + 1))
    for m in found[:GLOB_CAP + 1]:
        ps = _paths(m, cwd)
        if env.secret(ps):
            return blk("block:secret-path", f"{t} matches a credential path")
        if env.canvas_(ps):
            return blk("block:canvas-control", f"{t} matches a canvas control path")
        if write and env.guarded(ps):
            return blk("block:git-hooks-config", f"{t} matches a git hook or config file")
        if write and not env.inside(_rp(m), strict=False):
            return gry("gray:outside-write", f"{t} matches a path outside the worktree or in a git dir")
    if len(found) > GLOB_CAP:
        return gry("gray:glob", f"{t} matches more than {GLOB_CAP} paths; the guard does not inspect them all")
    return None


def _glob(seg, env, cwd, writer):
    items = [(x, writer) for x in seg.words[1:]] + [(x, True) for x in _file_targets(seg)]
    items += [(w, False) for op, w in seg.redirs if op == "<"]
    for x, wr in items:
        t = x.text
        idx = [t.find(c) for c in "*?[" if c in t]
        if not idx:
            continue
        prefix, rest = t[:min(idx)], t[min(idx):]
        partial = prefix.rpartition("/")[2]
        head = prefix[:len(prefix) - len(partial)]
        d = _real(head or ".", cwd)
        bad = (not _under(d, env.wt) or env.hit({d}, env.gitdirs) or ".." in rest.split("/")
               or (partial and any(g.lower().startswith(os.path.join(d, partial).lower()) for g in env.gitdirs))
               or (writer and partial.startswith(".")))
        if bad:
            return gry("gray:glob", f"{t} may match outside the worktree or inside a git dir")
        m = _matches(env, cwd, t, wr)
        if m:
            return m
    return None


def _confined(t, env, cwd):
    for x in t:
        for c in (x, x.partition("=")[2]):
            if c and (c.startswith("/") or ".." in c.split("/")) and not _under(_real(c, cwd), env.wt):
                return gry("gray:outside-path", f"{c} is outside the worktree")
    return None


def _script(path, env, cwd, rule):
    real = _real(path, cwd)
    if env.inside(real) and env.ctx.is_pristine(real):
        return None
    return gry(rule, f"{path} is not a tracked, unmodified repo script inside the worktree")


def _noroot(t, env, cwd):
    for x in t:
        for c in (x, x.partition("=")[2]):
            if c and not c.startswith("-") and env.ancestor(_paths(c, cwd)):
                return gry("gray:secret-ancestor", f"{c} contains credential paths a recursive read would reach")
    return None


def _opt(why):
    return gry("gray:option", why)


_FIND_DENY = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}


def _h_read(name):
    def h(t, args, env, cwd):
        if name == "file" and _has(t, "C", ("--compile",)):
            return _opt("file -C writes a compiled magic file")
        if name == "rg" and _has(t, "", ("--pre", "--pre-glob", "--hostname-bin")):
            return _opt("rg option runs a program")
        if name == "find" and any(x in _FIND_DENY for x in t):
            return _opt("find primary executes or writes")
        if name == "tree" and _has(t, "o", ("--output",)):
            return _opt("tree -o writes a file")
        return _noroot(t, env, cwd)
    return h


_GIT_RO = {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "grep", "add", "commit", "stash", "worktree"}
_BRANCH_L = ("--list", "--all", "--remotes", "--verbose", "--contains", "--no-contains", "--merged", "--no-merged",
             "--show-current", "--sort", "--format", "--points-at", "--abbrev", "--no-abbrev", "--color", "--no-color",
             "--column", "--no-column", "--ignore-case", "--quiet")
_TAG_L = ("--list", "--contains", "--no-contains", "--merged", "--no-merged", "--sort", "--format", "--points-at",
          "--column", "--no-column", "--color", "--no-color", "--ignore-case")
_FETCH_L = ("--all", "--prune", "--tags", "--no-tags", "--quiet", "--verbose", "--depth", "--unshallow", "--force",
            "--dry-run", "--prune-tags", "--jobs", "--no-recurse-submodules")


def _only(t, shorts, longs):
    """Every option must be in shorts/longs (exact long names); returns the positionals or None."""
    pos = []
    for x in t:
        if x.startswith("--") and x != "--":
            if x.split("=")[0] not in longs:
                return None
        elif x.startswith("-") and len(x) > 1:
            if not (_cluster(x) and _cluster(x) <= set(shorts)):
                return None
        else:
            pos.append(x)
    return pos


def _git_ok(sub, rest):
    if sub in ("status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "add"):
        return not _has(rest, "", ("--output", "--ext-diff"))
    if sub == "grep":
        return not _has(rest, "O", ("--open-files-in-pager",))
    if sub == "commit":
        return not _has(rest, "eSpt", ("--edit", "--gpg-sign", "--template", "--interactive", "--patch"))
    if sub == "fetch":
        pos = _only(rest, "apqvtfn", _FETCH_L)
        return pos is not None and not any("::" in x or x.startswith("+") for x in pos)
    if sub == "worktree":
        return rest[:1] == ["list"] and _only(rest[1:], "v", ("--porcelain", "--verbose")) == []
    if sub == "stash":
        return rest[:1] in (["list"], ["show"]) and not _has(rest, "", ("--output", "--ext-diff"))
    if sub == "branch":
        return _only(rest, "arvlqi", _BRANCH_L) is not None
    if sub == "tag":
        pos = _only(rest, "li", _TAG_L)
        listing = any(x in ("-l", "--list") or x.split("=")[0] in _TAG_L[1:5] + _TAG_L[7:8] for x in rest)
        return pos is not None and (not pos or listing)
    if sub == "remote":
        return rest in ([], ["-v"], ["--verbose"]) or (rest[:1] in (["show"], ["get-url"]) and _only(rest[1:], "", ()) is not None)
    if sub == "config":
        return rest[:1] and rest[0] in ("--get", "--get-all", "--get-regexp") and \
            _only(rest[1:], "z", ("--local", "--global", "--system", "--worktree", "--show-origin", "--show-scope", "--null")) is not None
    return False


def _h_git(t, args, env, cwd):
    if t[:1] == ["-C"]:
        if len(t) < 2 or not env.inside(_real(t[1], cwd), strict=False) and _real(t[1], cwd) != env.wt:
            return gry("gray:option", "git -C must name a path inside the worktree")
        cwd, t = _real(t[1], cwd), t[2:]
    if env.nested(cwd):
        return gry("gray:nested-repo", "a repo nested in the worktree has hooks and config the guard does not own")
    sub, rest = _git_parts(t)
    if t[:1] and t[0].startswith("-"):
        return _opt("git global options other than -C are outside the grammar")
    if sub in _GIT_RO | {"fetch", "branch", "tag", "remote", "config"}:
        return None if _git_ok(sub, rest) else _opt(f"git {sub} with these options is outside the grammar")
    return gry("gray:git-subcommand", f"git {sub} is not in the allow grammar")


_WL = {"rm": ("rRfiIvd", ("--recursive", "--force", "--verbose", "--dir")), "mkdir": ("pvm", ("--parents", "--verbose")),
       "touch": ("acmdrt", ("--no-create",)), "cp": ("rRapfiunvTtPLHl", ("--recursive", "--force", "--verbose", "--archive")),
       "mv": ("fiunvTt", ("--force", "--verbose", "--no-clobber"))}


def _h_write(name):
    def h(t, args, env, cwd):
        letters, longs = _WL[name]
        paths, end, rec = [], False, False
        for x in t:
            if not end and x == "--":
                end = True
            elif not end and x.startswith("--"):
                if x not in longs:
                    return _opt(f"{name} {x} is outside the grammar")
                rec = rec or x == "--recursive"
            elif not end and x.startswith("-") and len(x) > 1:
                if not set(x[1:]) <= set(letters):
                    return _opt(f"{name} {x} is outside the grammar")
                rec = rec or bool(set(x[1:]) & set("rR"))
            else:
                paths.append(x)
        if not paths:
            return gry("gray:no-path", f"{name} names no path")
        # rm stays worktree-only; mkdir, touch, cp, and mv may also write into the checkpoint dir
        ok = env.inside if name == "rm" else env.writable
        if (all(ok(_real(p, cwd), strict=name in ("rm", "mv")) for p in paths)
                and all(env.writable(_rp(p)) for p in _into_dir(name, t, paths, cwd))):
            return None
        if name == "rm" and rec:
            return ask("ask:rm-outside", "recursive rm outside the worktree or into a git dir")
        return gry("gray:outside-write", f"{name} reaches outside the worktree or into a git dir")
    return h


def _h_tee(t, args, env, cwd):
    paths, end = [], False
    for x in t:
        if not end and x == "--":
            end = True
        elif not end and x.startswith("-") and len(x) > 1:
            if x not in ("-a", "--append"):
                return _opt(f"tee {x} is outside the grammar")
        else:
            paths.append(x)
    if not paths:
        return gry("gray:no-path", "tee names no path")
    if all(env.writable(_real(p, cwd)) for p in paths):
        return None
    return gry("gray:outside-write", "tee reaches outside the worktree or into a git dir")


def _runner(*subs, deny=()):
    def h(t, args, env, cwd):
        if not t or t[0] not in subs or any(x.split("=")[0].lstrip("-") in deny or x.startswith("-Z") for x in t[1:]):
            return _opt("runner subcommand or option is outside the grammar")
        return _confined(t, env, cwd)
    return h


def _h_npm(t, args, env, cwd):
    if not (t[:1] == ["test"] or (t[:1] == ["run"] and len(t) > 1 and not t[1].startswith("-"))):
        return _opt("only npm test and npm run <script>")
    if any(x.split("=")[0] in ("--script-shell", "--userconfig", "--globalconfig", "--prefix", "-g") for x in t):
        return _opt("npm option redirects scripts or config")
    return _confined(t, env, cwd)


def _h_make(t, args, env, cwd):
    if any(("=" in x) or (x.startswith("-") and not re.fullmatch(r"-(j\d*|k|s|n|B|i)", x)) for x in t):
        return _opt("make option or variable override is outside the grammar")
    return _confined(t, env, cwd)


def _h_python(t, args, env, cwd):
    if t[:2] in (["-m", "unittest"], ["-m", "pytest"]):
        return _confined(t, env, cwd)
    return _h_runner(t, args, env, cwd)


def _h_runner(t, args, env, cwd):
    if not t or t[0].startswith("-"):
        return gry("gray:script", "runner needs a plain script path first")
    return _script(t[0], env, cwd, "gray:script")


def _h_pytest(t, args, env, cwd):
    return _confined(t, env, cwd)


def _h_printf(t, args, env, cwd):
    """printf only prints: `-v NAME` and a %n format assign a variable (PATH, CDPATH, IFS, ...)."""
    k = _printf_format(args)
    if _opt_args(args[:k], "-v") or (k < len(args) and _PRINTF_N.search(args[k].text)):
        return _opt("printf -v or a %n format assigns a variable")
    return None


_HANDLERS = {n: _h_read(n) for n in ("ls", "cat", "head", "tail", "wc", "grep", "file", "stat", "diff", "rg", "find", "tree")}
_HANDLERS.update({n: (lambda *a: None) for n in ("pwd", "echo", "true", "which", "type", "cd")})
_HANDLERS["printf"] = _h_printf
_HANDLERS.update({n: _h_write(n) for n in _WL})
_HANDLERS.update({"git": _h_git, "npm": _h_npm, "tee": _h_tee, "make": _h_make, "pytest": _h_pytest, "bash": _h_runner, "sh": _h_runner,
                  "node": _h_runner, "cargo": _runner("test", "build", "check", "clippy", "fmt", deny=("config",)),
                  "go": _runner("test", "build", "vet", deny=("exec", "toolexec", "o", "overlay", "vettool", "modfile", "pkgdir"))})


def _s_grammar(seg, env, cwd):
    w = seg.words
    if seg.bad:
        return gry("gray:redirect", "a redirection without a usable target")
    if seg.heredoc:
        return gry("gray:heredoc", "heredoc bodies are not parsed")
    if not w:
        return gry("gray:no-command", "a redirection with no command")
    name, t = w[0].text, [x.text for x in w[1:]]
    if re.match(r"[A-Za-z_][A-Za-z0-9_]*\+?=", name):
        return gry("gray:assignment", "a leading variable assignment changes how the command runs")
    if any(x.unexpanded for x in w + [x for _, x in seg.redirs]):
        return gry("gray:unexpanded", "the shell would expand a word the guard cannot see")
    base = os.path.basename(name)
    if name in ("eval", "exec", "source", "."):
        return gry("gray:eval", f"{name} runs text the guard cannot see")
    if name == "xargs":
        return gry("gray:xargs", "xargs builds commands from input")
    if _inline(base, t):
        return gry("gray:interpreter", f"{base} runs inline code")
    if "/" in name:
        return _script(name, env, cwd, "gray:path-command")
    g = _glob(seg, env, cwd, name in _WL or name == "tee")
    if g:
        return g
    for x in _file_targets(seg):
        if not env.writable(_real(x.text, cwd)):
            return gry("gray:outside-write", f"redirection into {x.text}: outside the worktree or into a git dir")
    h = _h_python if re.fullmatch(r"python[0-9.]*", name) else _HANDLERS.get(name)
    if h is None:
        return gry("gray:unknown-command", f"{name} is not in the allow grammar")
    return h(t, w[1:], env, cwd)


def _s_wait(seg, env, cwd):
    """`python3 <panel wait helper>` and nothing else: bw wrote that file where no lead can write."""
    w = seg.words
    if (env.ctx.panel_wait and len(w) == 2 and w[0].text == "python3" and not seg.redirs and not seg.bad
            and seg.before is None and seg.after is None and not any(x.unexpanded for x in w)
            and not w[1].text.startswith("-") and _real(w[1].text, cwd) == _rp(env.ctx.panel_wait)):
        return allow("allow:panel-wait", "runs the panel wait helper bw installed")
    return None


def _segment(seg, env, cwd):
    return _s_block(seg, env, cwd) or _s_ask(seg, env, cwd) or _s_wait(seg, env, cwd) or \
        _s_grammar(seg, env, cwd) or allow("allow:shell", "in the allow grammar")


def _cd(seg, env, cwd):
    a = [x.text for x in seg.words[1:]]
    if len(a) > 1 or (a and a[0].startswith("-")):
        return None
    path = os.path.normpath(os.path.join(cwd, a[0])) if a else env.ctx.home
    return path if os.path.isdir(path) and os.path.realpath(path) == path else None


_INTERP = re.compile(r"(ba|z)?sh|python[0-9.]*|node|perl|ruby")


def _shell(call, env):
    cmd = call.command or ""
    if "\x00" not in cmd:
        return _shell_judge(call, env)
    # Bash drops NUL bytes from script input (`rm -rf \x00/` runs as `rm -rf /`), and an argv string ends at
    # the first NUL. Judge both readings and keep the strongest; the floor is a rule ask, never weaker, and a
    # specific rule of equal rank wins over it. A block stays a block: a human can approve an ask, never a block.
    floor = ask("ask:nul-byte", "the command holds a NUL byte, which bash drops; the guard cannot judge what runs")
    best = max((_shell_judge(call._replace(command=c), env) for c in (cmd.replace("\x00", ""), cmd.split("\x00", 1)[0])),
               key=_rank)
    return best if _rank(best) >= _rank(floor) else floor


def _shell_judge(call, env):
    try:
        toks = lex(call.command or "", env.ctx.home)
    except ValueError as e:
        return gry("gray:unparseable", f"cannot parse the command ({e})")
    segs, sub = _split(toks)
    segs = [s.expanded(env) for s in segs]  # before every path test: lead_env names only
    if not segs:
        return gry("gray:subshell" if sub else "gray:empty", "nothing the guard can judge")
    cwd, known, tainted, decs = _rp(call.cwd or env.ctx.worktree), True, False, []
    for seg in segs:
        d = _segment(seg, env, cwd)
        if seg.words and seg.words[0].text == "cd" and "CDPATH" in (call.command or "") and _rank(d) < 1:
            d = gry("gray:cdpath", "the command sets CDPATH, so cd may move to another dir")
        if not known and d.decision == "allow":
            d = gry("gray:cwd-unknown", "an earlier cd may not have run as written")
        if seg.words and seg.words[0].text == "cd" and known:
            new = _cd(seg, env, cwd) if d.decision == "allow" else None
            if new and seg.before not in ("|", "||") and seg.after not in ("|", "||", "&"):
                cwd, tainted = new, seg.before == "&&"
            else:
                known = False
        if tainted and seg.after in (";", "\n", "&", "||"):
            known, tainted = False, False
        decs.append(d)
    dl = False
    for k, seg in enumerate(segs):
        base = os.path.basename(seg.words[0].text) if seg.words else ""
        dl = dl and k > 0 and segs[k - 1].after == "|"
        if dl and _INTERP.fullmatch(base) and _rank(decs[k]) < 2:
            decs[k] = ask("ask:download-exec", "a download is piped into an interpreter")
        dl = dl or base in ("curl", "wget")
    if sub:
        decs.append(gry("gray:subshell", "subshells are not parsed"))
    # ((...)) and $((...)) run arithmetic in this shell; the lexer splits them at ( and |
    if "((" in (call.command or "") and _BW_IN.search(call.command):
        decs.append(ask("ask:bw-env", "arithmetic may change a variable bw sets for the lead"))
    worst = max(decs, key=_rank)
    if _rank(worst) or worst.rule == "allow:panel-wait":
        return worst
    return allow("allow:shell", "every segment is in the allow grammar")


_SEND = ("send", "post", "comment", "message", "publish")


def _other(call, env):
    kind = call.kind
    if kind == "mcp":
        if any(s in (call.tool or "").lower() for s in _SEND):
            return ask("ask:mcp-send", f"MCP tool {call.tool} sends or publishes")
        return gry("gray:mcp", f"MCP tool {call.tool} is not in the allow grammar")
    if kind in ("read", "write"):
        if not call.paths:
            return gry("gray:no-path", f"{call.tool} carried no path")
        worst = allow(f"allow:{kind}", f"{kind} outside secret and git-control paths")
        for p in call.paths:
            ps = {_canon(os.path.normpath(p)), _rp(p)}
            if env.secret(ps):
                return blk("block:secret-path", f"{p} is a credential path")
            if env.canvas_(ps):
                return blk("block:canvas-control", f"{p} is a canvas control path")
            if kind == "write" and env.guarded(ps):
                return blk("block:git-hooks-config", f"{p} is a git hook or config file")
            if kind == "read" and env.ancestor(ps):
                worst = gry("gray:secret-ancestor", f"{p} contains credential paths a recursive read would reach")
            if kind == "write" and not env.writable(_rp(p)) and _rank(worst) < 1:
                worst = gry("gray:outside-write", f"{p} is outside the worktree or inside a git dir")
        return worst
    args = call.args if isinstance(call.args, dict) else {}
    if call.runtime == "agy" and call.tool == "run_command" and isinstance(args.get("CommandLine"), str):
        # a command whose dir is ambiguous (normalise.py): judged in each dir it could run in, and never
        # better than gray, so no block or rule ask is lost and no allow is given
        from .normalise import AGY_CWD_KEYS
        dirs = [call.worktree] + [v for k, v in args.items() if k in AGY_CWD_KEYS and isinstance(v, str) and os.path.isabs(v)]
        best = max((_shell(call._replace(kind="shell", command=args["CommandLine"], cwd=_rp(d)), env) for d in dirs),
                   key=_rank)
        floor = gry("gray:ambiguous-cwd", "the command's directory is ambiguous")
        return best if _rank(best) > _rank(floor) else floor
    if call.tool == "oversized":  # a rule ask, not gray: the stub has no content, so no judge may lift it
        return ask("ask:oversized", "payload over the size cap; its content was not judged")
    return gry("gray:other", f"unrecognised tool {call.tool!r}")


def decide(call, ctx):
    env = _Env(ctx)
    return _shell(call, env) if call.kind == "shell" else _other(call, env)
