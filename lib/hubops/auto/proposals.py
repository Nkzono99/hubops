"""Proposals (auto/proposals/N.json): follow-ups beyond the automatic limits, open until settled."""
from __future__ import annotations


from .base import AutoError, Locked, auto_dir, read_json, stamp, write_json
from .members import list_runs, member
from .ledger import ledger_add
from .claims import is_tick


# ---------------------------------------------------------------- proposals

def proposals() -> list[dict]:
    found = []
    for path in sorted((auto_dir() / "proposals").glob("*.json")):
        data = read_json(path, None)
        if isinstance(data, dict):
            found.append(data)
    return found


def save_proposal(data: dict) -> None:
    write_json(auto_dir() / "proposals" / f"{int(data['id']):04d}.json", data)


def add_proposal(**fields) -> dict:
    with Locked("proposals.lock"):
        number = max((int(p.get("id", 0)) for p in proposals()), default=0) + 1
        data = {"id": number, "at": stamp(), "status": "open", **fields}
        save_proposal(data)
    return data


def proposal(number: int) -> dict:
    data = read_json(auto_dir() / "proposals" / f"{int(number):04d}.json", None)
    if not isinstance(data, dict):
        raise AutoError(f"no proposal #{number}")
    return data


def close_proposal(item: dict, by: str, why: str, *, runs: dict[str, str] | None = None,
                   superseded_by: int | None = None) -> None:
    """Mark ITEM superseded: it waits for nobody any more (unlike rejected, nobody turned it down)."""
    item.update(status="superseded", decided_at=stamp(), closed_by=by, closed_why=why)
    if runs is not None:
        item["run_states"] = runs
    if superseded_by is not None:
        item["superseded_by"] = superseded_by
    save_proposal(item)
    ledger_add(event="supersede", tick=by if is_tick(by) else "", project=item.get("project", ""),
               proposal=item["id"], by=by, why=why, **({"runs": runs} if runs is not None else {}),
               **({"superseded_by": superseded_by} if superseded_by is not None else {}))


def settle_proposals(name: str, runs: list[dict], by: str) -> list[str]:
    """Close NAME's open proposals whose runs all went ahead without them (submitted by a gate or a person,
    or deleted): nothing in them waits for approval. One with some runs still created stays open."""
    if not runs:
        return []   # an empty list says nothing about the proposal's runs
    known = {r["id"]: r.get("status") or "?" for r in runs}
    notes = []
    for item in proposals():
        if item.get("project") != name or item.get("status") != "open" or not item.get("runs"):
            continue
        states = {rid: known.get(rid, "gone") for rid in item["runs"]}
        if "created" in states.values():
            continue
        why = "its runs went ahead without it: " + ", ".join(f"{rid} {state}" for rid, state in states.items())
        close_proposal(item, by, why, runs=states)
        notes.append(f"{name}: closed proposal #{item['id']} ({item.get('title')}); {why}")
    return notes


def to_supersede(name: str, numbers: list[int], keep: int | None = None) -> list[dict]:
    """The open proposals of NAME that --supersedes names; refuses anything else before a thing is done."""
    found = []
    for number in dict.fromkeys(numbers):
        item = proposal(number)
        if number == keep or item.get("project") != name or item.get("status") != "open":
            raise AutoError(f"--supersedes {number}: proposal #{number} is {item.get('status')} in "
                            f"{item.get('project')}; only another open proposal of {name} can be superseded")
        found.append(item)
    return found


def run_states(items: list[dict]) -> dict[str, dict[str, str] | None]:
    """{project: {run: its status now}} for the projects of ITEMS that have runs (None when runo list fails)."""
    out: dict[str, dict[str, str] | None] = {}
    for name in sorted({p.get("project", "") for p in items if p.get("runs")}):
        try:
            out[name] = {r["id"]: r.get("status") or "?" for r in list_runs(member(name))}
        except AutoError:
            out[name] = None
    return out


def went_ahead(item: dict, states: dict[str, dict[str, str] | None]) -> list[str] | None:
    """The runs of ITEM that are no longer created (None when their state is unknown)."""
    known = states.get(item.get("project", ""))
    if known is None or not item.get("runs"):
        return None
    return [rid for rid in item["runs"] if known.get(rid, "gone") != "created"]


def runs_line(item: dict, states: dict[str, dict[str, str] | None]) -> str:
    """The runs of a proposal and their state now, and what that means for the person."""
    runs = item.get("runs") or []
    if not runs:
        return ""
    known = states.get(item.get("project", ""))
    text = "runs: " + ", ".join(f"{rid} {known.get(rid, 'gone') if known is not None else '?'}" for rid in runs)
    ahead = went_ahead(item, states)
    if item.get("status") != "open" or not ahead:
        return text
    if len(ahead) == len(runs):
        return (text + f" — none waits for approval: they went ahead without the proposal (the next tick closes it; "
                f"./hub auto reject {item['id']} --keep-runs closes it now)")
    return (text + f" — {len(ahead)} of {len(runs)} went ahead without the proposal; approve refuses while they are "
            f"not created (./hub auto reject {item['id']} --keep-runs, then runo submit the rest if still wanted)")
