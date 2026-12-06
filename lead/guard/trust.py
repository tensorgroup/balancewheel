"""trust.py — when bw may trust the guard log: the layout checks a guarded start makes, shared with
`bw guard review`'s accept of a learned rule (guard learned rules, part 2).

A lead must not be able to write the log. The sandbox denies the guard files by name; these checks
refuse the layouts where a lead write grant could still reach them: the state dir inside the worktree
or inside the git common dir, or a guard file with another name (a hard or symbolic link). The checks
live here, not in lead/sandbox.py, whose hash is in every lead's containment key.
"""
from .. import sandbox


def layout_problem(state, project):
    """Why the guard state in `state` cannot be trusted for `project` (a projects.Project), else None."""
    try:
        sandbox.refuse_overlap(state, [project.worktree])
    except ValueError as e:
        return f"the guard state dir must be outside the worktree: {e}"
    # The git common dir is a write grant too. With the state dir inside it, the lead could change the guard
    # clients it runs on every call, a temp file before bw renames it, or a lock (the sandbox denies only
    # named files there). So a guarded lead does not start in that layout.
    common = getattr(project, "common_dir", None)
    try:
        sandbox.refuse_overlap(state, [common] if isinstance(common, str) and common else [])
    except ValueError as e:
        return f"the guard state dir must be outside the git common dir, a lead write grant: {e}"
    linked = sandbox.linked_guard_files(state)
    if linked:
        return ("a guard state file has another name (a hard or symbolic link), so a lead may have written it: "
                + ", ".join(linked))
    return None
