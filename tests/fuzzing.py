"""Shared helpers for the seeded randomized tests. Not a test module.

BW_FUZZ_SEED replays a run. BW_FUZZ_ITERATIONS (default 300) sets its length. Without a seed a run
picks a new one; every failure message carries it. All data is generated.
"""
import copy
import functools
import os
import random
import traceback
import unittest

DEFAULT_ITERATIONS = 300
_picked = []


def seed():
    raw = os.environ.get("BW_FUZZ_SEED", "").strip()
    if raw:
        return int(raw)
    if not _picked:
        _picked.append(random.SystemRandom().randrange(1, 2 ** 31))
    return _picked[0]


def iterations():
    raw = os.environ.get("BW_FUZZ_ITERATIONS", "").strip()
    return int(raw) if raw else DEFAULT_ITERATIONS


def _short_tb():
    return " | ".join(traceback.format_exc().strip().splitlines()[-3:])


def _with_seed(method):
    """Make any failure or error from a test carry the seed, wherever it was raised."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except unittest.SkipTest:
            raise
        except self.failureException as exc:
            if f"seed={seed()}" in str(exc):
                raise
            self.fail(f"seed={seed()} why={exc}")
        except Exception:
            self.fail(f"seed={seed()} why={_short_tb()}")
    return run


class FuzzCase(unittest.TestCase):
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name, value in list(vars(cls).items()):
            if name.startswith("test") and callable(value):
                setattr(cls, name, _with_seed(value))

    def setUp(self):
        self.rng = random.Random(seed())

    def fail_with(self, input_repr, why):
        if len(input_repr) > 3000:
            input_repr = input_repr[:3000] + "...(cut)"
        self.fail(f"seed={seed()} input={input_repr} why={why}")

    def each(self, gen, check, runs=None):
        for _ in range(iterations() if runs is None else runs):
            try:
                value = gen(self.rng)
            except Exception:
                self.fail_with("<the generator raised>", _short_tb())
            try:
                check(value)
            except self.failureException:
                raise
            except Exception:
                self.fail_with(repr(value), _short_tb())


_POOL = (list("abcxyzABC019 _-./:=,@#%^*()[]<>?!~") + ["'", '"', "\\", "$", "{", "}", ";", "&&", "|", "\n", "\x00",
         "\t", "é", "日本", "\U0001F600", "$(", "`", "<<", ">>", "||", "&", "\\n", "\\u00", "\\x4"])


def junk_text(rng, n):
    return "".join(rng.choice(_POOL) for _ in range(n))


def mutate(rng, s):
    if not s:
        return junk_text(rng, rng.randint(1, 5))
    op = rng.choice(("delete", "insert", "duplicate", "truncate"))
    i = rng.randrange(len(s) + 1)
    j = min(len(s), i + rng.randint(1, 12))
    if op == "delete":
        return s[:i] + s[j:]
    if op == "insert":
        return s[:i] + junk_text(rng, rng.randint(1, 6)) + s[i:]
    if op == "duplicate":
        return s[:j] + s[i:j] + s[j:]
    return s[:i]


def json_like(rng, depth):
    kinds = ["null", "bool", "int", "float", "str"]
    if depth > 0:
        kinds += ["list", "dict"]
    k = rng.choice(kinds)
    if k == "null":
        return None
    if k == "bool":
        return rng.choice((True, False))
    if k == "int":
        return rng.choice((0, 1, -1, 2 ** 40, -(2 ** 70), rng.randint(-1000, 1000)))
    if k == "float":
        return rng.choice((0.0, -0.5, 1e300, 3.25, rng.uniform(-100, 100)))
    if k == "str":
        return junk_text(rng, rng.randint(0, 12))
    if k == "list":
        return [json_like(rng, depth - 1) for _ in range(rng.randint(0, 4))]
    return {junk_text(rng, rng.randint(1, 6)): json_like(rng, depth - 1) for _ in range(rng.randint(0, 4))}


def _paths(obj, prefix=()):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.append(prefix + (k,))
            out.extend(_paths(v, prefix + (k,)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.append(prefix + (i,))
            out.extend(_paths(v, prefix + (i,)))
    return out


def swap_types(rng, obj):
    out = copy.deepcopy(obj)
    paths = _paths(out)
    old = out
    if paths:
        path = rng.choice(paths)
        parent = out
        for step in path[:-1]:
            parent = parent[step]
        old = parent[path[-1]]
    new = json_like(rng, 2)
    for _ in range(30):
        if type(new) is not type(old):
            break
        new = json_like(rng, 2)
    else:
        new = "swapped" if not isinstance(old, str) else 7
    if not paths:
        return new
    parent[path[-1]] = new
    return out
