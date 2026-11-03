"""Pre-attack relay placement from a retained, static directed-probe graph."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import random

from dtn.tracing import read_traces


def bidirectional_probe_graph(events: list[dict]) -> dict[str, set[str]]:
    directions = {(e["node"], e["peer"]) for e in events
                  if e.get("event") == "directed_probe_result" and e.get("success") is True
                  and e.get("payload_bytes", 0) > 0 and e.get("ip_ttl") == 1}
    nodes = {name for edge in directions for name in edge}
    graph = {node: set() for node in nodes}
    for source, target in directions:
        if (target, source) in directions:
            graph[source].add(target)
    return graph


def redundant_branch_probe_support(events: list[dict], start: float, end: float) -> bool:
    """Require both relay branches and no direct source-to-authority bypass."""
    measured = [e for e in events if start <= e.get("time", -1) <= end]
    graph = bidirectional_probe_graph(measured)
    branches = all(peer in graph.get(node, set()) for node, peer in (
        ("sta1", "sta2"), ("sta2", "auth1"),
        ("sta1", "sta3"), ("sta3", "auth1")))
    bypass = any(e.get("event") == "directed_probe_result" and e.get("success") is True
                 and ((e.get("node") == "sta1" and str(e.get("peer", "")).startswith("auth"))
                      or (e.get("peer") == "sta1" and str(e.get("node", "")).startswith("auth")))
                 for e in measured)
    return branches and not bypass


def reachable(graph: dict[str, set[str]], source: str, excluded: str | None = None) -> set[str]:
    if source == excluded:
        return set()
    seen, todo = set(), [source]
    while todo:
        node = todo.pop()
        if node in seen or node == excluded:
            continue
        seen.add(node)
        todo.extend(graph.get(node, set()) - seen)
    return seen


def scaled_quorum_path_support(events: list[dict], start: float, end: float,
                               *, redundant: bool) -> bool:
    """Check sampled 8-authority access through one or two designated user relays.

    Four reachable local authorities cannot form the strict six-of-eight quorum.
    This is a sampled IP graph check, not continuous physical-contact proof.
    """
    measured = [e for e in events if start <= e.get("time", -1) <= end]
    graph = bidirectional_probe_graph(measured)
    local = {f"auth{i}" for i in range(1, 5)}
    remote = {f"auth{i}" for i in range(5, 9)}
    def after(removals: set[str]) -> set[str]:
        remaining = {node: peers - removals for node, peers in graph.items()
                     if node not in removals}
        return reachable(remaining, "sta1")
    if not (local | remote) <= after(set()):
        return False
    if redundant:
        return (local | remote <= after({"sta2"})
                and local | remote <= after({"sta3"})
                and local <= after({"sta2", "sta3"})
                and not remote & after({"sta2", "sta3"}))
    return local <= after({"sta2"}) and not remote & after({"sta2"})


def rank_user_relays(graph: dict[str, set[str]], source: str,
                     weights: dict[str, int],
                     transit_counts: dict[str, int] | None = None) -> list[dict]:
    before = reachable(graph, source)
    if not before.intersection(weights):
        raise ValueError("pre-attack sampled graph does not connect source to an authority")
    scores = []
    for candidate in sorted(node for node in graph if node.startswith("sta") and node != source):
        after = reachable(graph, source, candidate)
        lost = sum(weight for authority, weight in weights.items()
                   if authority in before and authority not in after)
        scores.append({"node": candidate, "lost_reachable_weight_units": lost,
                       "benign_transit_forwards": (transit_counts or {}).get(candidate, 0),
                       "reachable_weight_after_removal": sum(
                           weight for authority, weight in weights.items() if authority in after)})
    return sorted(scores, key=lambda row: (-row["lost_reachable_weight_units"],
                                            -row["benign_transit_forwards"], row["node"]))


def benign_transit_counts(run_dir: Path, nodes) -> dict[str, int]:
    """Successful forwards of bundles neither created nor destined at the node."""
    counts: dict[str, int] = {}
    for node in nodes:
        path = Path(run_dir) / f"traces/router-{node}.jsonl"
        if not path.is_file():
            continue
        events = read_traces([path])
        attempts = {(e.get("exchange_id"), e.get("bundle_id")): e
                    for e in events if e.get("event") == "bundle_forward_attempted"}
        counts[node] = sum(
            1 for e in events if e.get("event") == "bundle_forward_succeeded"
            and (attempt := attempts.get((e.get("exchange_id"), e.get("bundle_id")))) is not None
            and attempt.get("src") != node and attempt.get("dst") != node)
    return counts


def observed_alternate_return_paths(events: list[dict], deadline_s: float = 120) -> bool:
    """Find two timely, distinct user-relay return routes for one payment.

    This is observed protocol path diversity, not continuous physical contact.
    """
    created = {event["order_id"]: event["time"] for event in events
               if event.get("event") == "payment_created" and event.get("order_id")}
    paths = defaultdict(list)
    for event in events:
        if event.get("event") != "signed_transfer_order_delivered_to_collector":
            continue
        order_id = event.get("order_id")
        hops = event.get("hops")
        if (event.get("accepted_by_collector") is not True
                or order_id not in created or not isinstance(hops, list)
                or len(hops) < 2 or event.get("time", float("inf")) - created[order_id] > deadline_s):
            continue
        users = frozenset(node for node in hops[1:-1] if str(node).startswith("sta"))
        paths[order_id].append((event.get("authority"), users))
    return any(authority_a != authority_b and (users_a or users_b)
               and users_a.isdisjoint(users_b)
               for rows in paths.values()
               for index, (authority_a, users_a) in enumerate(rows)
               for authority_b, users_b in rows[index + 1:])


def _random_targets(candidates: list[str], count: int, seed: int) -> list[str]:
    if count > len(candidates):
        raise ValueError(f"need {count} relay candidates; only {len(candidates)} observed")
    rng = random.Random(seed)
    # count=1 keeps the historical choice() draw used by retained smoke runs.
    return [rng.choice(candidates)] if count == 1 else sorted(rng.sample(candidates, count))


def baseline_relay_placement(baseline: Path, source: str = "sta1", seed: int = 0,
                             count: int = 1) -> dict:
    baseline = Path(baseline)
    config = json.loads((baseline / "benchmark_config.json").read_text())
    if config.get("no_mobility") is not True or config.get("medium") != "adhoc":
        raise ValueError("fixed sampled-graph placement requires static ad-hoc baseline")
    events = read_traces([baseline / "traces/directed_probes.jsonl"])
    graph = bidirectional_probe_graph(events)
    state = json.loads((baseline / "weighted_quorum_state.json").read_text())
    weights = state["snapshots"][str(state["current_epoch"])]["weights"]
    transit_counts = benign_transit_counts(baseline, graph)
    ranking = rank_user_relays(graph, source, weights, transit_counts)
    if not ranking or (ranking[0]["lost_reachable_weight_units"] <= 0
                       and ranking[0]["benign_transit_forwards"] <= 0):
        raise ValueError("no user relay cut or benign transit exposure is observed")
    random_candidates = [row["node"] for row in ranking]
    if count > len(random_candidates):
        raise ValueError(f"need {count} relay candidates; only {len(random_candidates)} observed")
    if config.get("static_topology") == "redundant_bridge_28":
        branch_rows = [row for row in ranking if row["node"] in {"sta2", "sta3"}]
        if len(branch_rows) < count or any(row["benign_transit_forwards"] <= 0
                                           for row in branch_rows[:count]):
            raise ValueError("scaled redundant control lacks observed transit on each selected branch")
        strategic = [row["node"] for row in branch_rows[:count]]
    elif config.get("static_topology") == "bridge_28":
        if ranking[0]["node"] != "sta2" or count != 1:
            raise ValueError("scaled bridge control lacks the designated sta2 cut relay")
        strategic = ["sta2"]
    else:
        strategic = [row["node"] for row in ranking[:count]]
    random_targets = _random_targets(random_candidates, count, seed)
    return {"basis": "retained_static_preattack_bidirectional_ttl1_probe_success",
            "limitations": "sampled IP transfers; not continuous physical contact or capacity",
            "source": source, "seed": seed, "count": count,
            "graph": {node: sorted(peers) for node, peers in graph.items()},
            "strategic": strategic[0], "ranking": ranking,
            "strategic_targets": strategic, "random_targets": random_targets,
            "placement_objective": "maximize lost authority reachability, then benign observed transit forwards",
            "random": random_targets[0]}


def mobile_relay_placement(control: Path, seed: int = 0, count: int = 1) -> dict:
    """Mobile runs have no fixed cut; rank users by benign observed transit forwards."""
    control = Path(control)
    config = json.loads((control / "benchmark_config.json").read_text())
    if config.get("no_mobility") is not False:
        raise ValueError("exposure placement is reserved for mobile controls")
    if config.get("clients") == 20 and config.get("authorities") == 8:
        payment_events = read_traces([Path(control) / "traces/payments.jsonl"])
        if not observed_alternate_return_paths(payment_events):
            raise ValueError("scaled mobile control lacks two timely distinct approval return paths")
    users = [f"sta{i}" for i in range(1, config["clients"] + 1)]
    counts = benign_transit_counts(control, users)
    if set(counts) != set(users):
        raise ValueError("mobile control lacks router traces for every user")
    ranking = sorted(({"node": node, "benign_transit_forwards": counts[node]} for node in users),
                     key=lambda row: (-row["benign_transit_forwards"], row["node"]))
    if count > len(users) or ranking[count - 1]["benign_transit_forwards"] <= 0:
        raise ValueError("mobile control lacks enough users with observed transit exposure")
    strategic = [row["node"] for row in ranking[:count]]
    random_targets = _random_targets(users, count, seed)
    return {"basis": "paired_benign_control_observed_transit_forwards",
            "limitations": "mobility changes contacts; exposure in the control is not a cut in the attack run",
            "seed": seed, "count": count, "ranking": ranking,
            "strategic": strategic[0], "strategic_targets": strategic,
            "random": random_targets[0], "random_targets": random_targets,
            "placement_objective": "maximize benign observed transit forwards"}


def control_relay_placement(control: Path, seed: int = 0, count: int = 1) -> dict:
    config = json.loads((Path(control) / "benchmark_config.json").read_text())
    if config.get("no_mobility") is True:
        return baseline_relay_placement(control, seed=seed, count=count)
    return mobile_relay_placement(control, seed=seed, count=count)


def _window_probe_graph(events: list[dict], start: float, end: float):
    measured = [e for e in events if start <= e.get("time", -1) <= end]
    return measured, bidirectional_probe_graph(measured)


def _direct_success(measured: list[dict], left: str, right_pred) -> bool:
    return any(e.get("event") == "directed_probe_result" and e.get("success") is True
               and ((e.get("node") == left and right_pred(str(e.get("peer", ""))))
                    or (e.get("peer") == left and right_pred(str(e.get("node", "")))))
               for e in measured)


def bridge_cut_probe_support(events: list[dict], start: float, end: float) -> bool:
    """sta2 must be the sole measured user bridge from sta1 to the committee."""
    measured, graph = _window_probe_graph(events, start, end)
    path = all(peer in graph.get(node, set()) for node, peer in (("sta1", "sta2"), ("sta2", "auth1")))
    bypass = _direct_success(measured, "sta1", lambda n: n.startswith("auth") or n == "sta3")
    without_bridge = reachable(graph, "sta1", "sta2")
    off_path_user = any(peer.startswith("auth") for peer in graph.get("sta3", set()))
    return (path and not bypass and not any(n.startswith("auth") for n in without_bridge)
            and off_path_user)


def sparse_chain_probe_support(events: list[dict], start: float, end: float,
                               nodes: list[str]) -> bool:
    """Every adjacent station pair along the sparse line needs bidirectional support."""
    _, graph = _window_probe_graph(events, start, end)
    return len(nodes) >= 2 and all(right in graph.get(left, set()) for left, right in zip(nodes, nodes[1:]))


def topology_probe_check(topology: str, events: list[dict], start: float, end: float,
                         nodes: list[str]) -> tuple[str, bool, str] | None:
    """Return the trace check required by a static preset, if any."""
    if topology in {"redundant_diamond", "redundant_diamond_close"}:
        return ("redundant_branch_probe_support", redundant_branch_probe_support(events, start, end),
                "redundant relay branches lack bidirectional sampled TTL=1 transfers or a direct sender-authority bypass succeeded")
    if topology in {"bridge_28", "redundant_bridge_28"}:
        redundant = topology == "redundant_bridge_28"
        return ("scaled_quorum_path_support",
                len(nodes) == 28 and scaled_quorum_path_support(events, start, end, redundant=redundant),
                "sampled 8-authority graph does not realize the intended four-local/four-remote relay cut")
    if topology == "bridge":
        return ("bridge_cut_probe_support", bridge_cut_probe_support(events, start, end),
                "bridge path lacks bidirectional transfers, sta1 bypassed sta2, or off-path sta3 lacks committee contact")
    if topology == "sparse":
        return ("sparse_chain_probe_support", sparse_chain_probe_support(events, start, end, nodes),
                "sparse line has an adjacent pair without bidirectional sampled TTL=1 transfers")
    return None
