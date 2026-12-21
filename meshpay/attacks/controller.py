#!/usr/bin/env python3

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Sequence

from meshpay.attacks.lifecycle import AttackLifecycle
from meshpay.attacks.targeted_load import SyntheticLoadInjector
from meshpay.attacks.packet_loss import (
    apply_packet_loss,
    cleanup_packet_loss,
    collect_packet_loss_stats,
)
from meshpay.attacks.authority_isolation import (
    STRICT_QUORUM_FRACTION,
    append_reachability_sample,
    apply_cut,
    apply_range_isolation,
    cleanup_cut,
    collect_cut_stats,
    probe_connectivity,
    restore_positions,
    select_isolated_authorities,
)


class BenchmarkAttack(AttackLifecycle):
    """Timed attack controller for MeshPay benchmark runs."""

    def __init__(
        self,
        runtime,
        all_nodes: Sequence,
        client_nodes: Sequence,
        log_dir: str | Path,
        attack_type: str,
        loss_probability: float,
        tpre: float,
        tatk: float,
        tpost: float,
        target_count: str | int,
        load_rate: float,
        seed: int,
        target_plan: dict | None = None,
        authority_nodes: Sequence = (),
        isolation_mode: str = "cut",
        isolation_reachable_power: float = 1.0,
        isolation_loss_probability: float = 0.75,
        isolation_targets: Sequence[str] | None = None,
        weight_registry=None,
        mobility_disabled: bool = False,
        relay_policy: str = "honest",
        relay_probability: float = 0.0,
        relay_delay_s: float = 0.0,
    ) -> None:
        self.runtime = runtime
        self.all_nodes = list(all_nodes)
        self.client_nodes = list(client_nodes)
        self.log_dir = Path(log_dir)
        self.attack_type = attack_type
        self.loss_probability = float(loss_probability)
        self.tpre = float(tpre)
        self.tatk = float(tatk)
        self.tpost = float(tpost)
        self.target_count = target_count
        self.target_plan = dict(target_plan or {})
        self.load_rate = float(load_rate)
        self.seed = int(seed)
        self.authority_nodes = list(authority_nodes)
        self.isolation_mode = str(isolation_mode)
        self.isolation_reachable_power = float(isolation_reachable_power)
        self.isolation_loss_probability = float(isolation_loss_probability)
        self.isolation_targets = list(isolation_targets) if isolation_targets is not None else None
        self.weight_registry = weight_registry
        self.mobility_disabled = bool(mobility_disabled)
        from meshpay.attacks.relay_policy import RelayPolicyConfig
        self.relay_config = RelayPolicyConfig(relay_policy, relay_probability, relay_delay_s, self.seed + 4099)
        self._relay_active = False

        if self.isolation_mode not in {"cut", "loss", "range"}:
            raise ValueError("isolation mode must be one of: cut, loss, range")
        if self.isolation_mode == "range" and not self.mobility_disabled:
            raise ValueError("range isolation requires mobility to be disabled")
        if not 0.0 <= self.isolation_reachable_power <= 1.0:
            raise ValueError("isolation reachable power must be between 0.0 and 1.0")
        if not 0.0 <= self.isolation_loss_probability <= 1.0:
            raise ValueError("isolation loss probability must be between 0.0 and 1.0")

        node_by_name = {node.name: node for node in self.all_nodes}
        primary = self.target_plan.get("primary") or {}
        planned_names = list(primary.get("targets", ()))
        unknown = sorted(set(planned_names) - set(node_by_name))
        if unknown:
            raise ValueError(f"unknown planned attack targets: {', '.join(unknown)}")
        self.targets = [node_by_name[name] for name in planned_names]
        self.target_names = [node.name for node in self.targets]
        if self.attack_type == "relay" and (not self.targets or any(node.name.startswith("auth") for node in self.targets)):
            raise ValueError("relay attack requires one or more user relay targets")

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load_injector: SyntheticLoadInjector | None = None
        self._packet_loss_active = False
        self._packet_loss_installation: dict | None = None
        self._packet_loss_drop_counters: dict | None = None
        self._packet_loss_cleanup: dict | None = None
        self._isolation_selection: dict | None = None
        self._isolation_installation: dict | None = None
        self._isolation_counters: dict | None = None
        self._isolation_cleanup: dict | None = None
        self._isolation_positions: dict | None = None
        self._connectivity_probes: dict[str, dict] = {}
        self._last_reachability_sample: dict | None = None
        self._last_isolation_reachability_sample: dict | None = None
        self._cleanup_lock = threading.RLock()

    def begin_persistent_relay(self) -> None:
        """Synchronously await every station acknowledgement before timing traffic."""
        if self.attack_type != "relay":
            raise ValueError("Persistent policy requires a relay experiment")
        self.relay_through_settle = True
        self.runtime.record_event({"event": "attack_configured", **self.metadata()})
        try:
            self._set_relay_active(True)
        except Exception as exc:
            self.runtime.record_event({"event": "attack_failed", "error": str(exc)})
            self._set_relay_active(False)
            raise
        self.runtime.record_event({"event": "attack_started", **self.metadata()})
        self.write_metadata()

    def end_persistent_relay(self) -> None:
        self._set_relay_active(False)
        self.runtime.record_event({"event": "attack_stopped", **self.metadata()})
        self.write_metadata()

    def _set_relay_active(self, active: bool) -> None:
        config = {"policy": self.relay_config.policy, "probability": self.relay_config.probability,
                  "delay_s": self.relay_config.delay_s, "seed": self.relay_config.seed}
        if active:
            self._relay_active = True
        for node in self.targets:
            self.runtime.set_relay_policy(node.name, config, active)
            self.runtime.record_event({"event": "relay_policy_applied", "node": node.name,
                                       "active": active, "policy": config["policy"]})
        self._relay_active = active

    def metadata(self) -> dict:
        primary = self.target_plan.get("primary") or {}
        return {
            "attack": self.attack_type,
            **({"relay_through_settle": True} if getattr(self, "relay_through_settle", False) else {}),
            "relay_policy": self.relay_config.policy if self.attack_type == "relay" else None,
            "relay_probability": self.relay_config.probability if self.attack_type == "relay" else None,
            "relay_delay_s": self.relay_config.delay_s if self.attack_type == "relay" else None,
            "relay_seed": self.relay_config.seed if self.attack_type == "relay" else None,
            "relay_policy_active": self._relay_active if self.attack_type == "relay" else None,
            "loss_probability": self.loss_probability,
            "tpre": self.tpre,
            "tatk": self.tatk,
            "tpost": self.tpost,
            "target_count": self.target_count,
            "target_composition": primary.get("target_composition"),
            "target_role": primary.get("target_role"),
            "target_records": primary.get("target_records", []),
            "requested_target_composition": primary.get("requested_composition"),
            "realized_target_composition": primary.get("realized_composition"),
            "load_sources": self.target_plan.get("load_sources"),
            "load_destination_authorities": self.target_plan.get("load_destination_authorities"),
            "target_selection": (
                (self._isolation_selection or {}).get("selection", "pending_weighted_subset")
                if self.attack_type == "authority-isolation"
                else primary.get("selection", "actor_aware_deterministic")
                if self.attack_type == "relay"
                else "all_nodes"
                if len(self.targets) == len(self.all_nodes)
                else "random_subset"
            ),
            "selected_target_count": len(self.targets),
            "targets": list(self.target_names),
            "load_rate": self.load_rate,
            "seed": self.seed,
            "attack_mode": (
                f"authority_isolation_{self.isolation_mode}"
                if self.attack_type == "authority-isolation"
                else
                "endpoint_iptables_drop"
                if self.attack_type in {"packetloss", "packetloss-load"}
                else self.attack_type
            ),
            "target_fraction": (
                len(self.targets) / len(self.all_nodes)
                if self.all_nodes
                else 0.0
            ),
            "packet_loss_installation": self._packet_loss_installation,
            "packet_loss_drop_counters": self._packet_loss_drop_counters,
            "packet_loss_cleanup": self._packet_loss_cleanup,
            "packet_loss_rules_remaining_after_cleanup": (
                self._packet_loss_cleanup or {}
            ).get("remaining_rules"),
            "isolation_mode": self.isolation_mode if self.attack_type == "authority-isolation" else None,
            "isolation_loss_probability": (
                self.isolation_loss_probability if self.attack_type == "authority-isolation" else None
            ),
            "requested_reachable_power": (
                self.isolation_reachable_power if self.attack_type == "authority-isolation" else None
            ),
            "actual_reachable_power": (self._isolation_selection or {}).get("actual_reachable_power"),
            "final_attack_reachable_power": (self._last_isolation_reachability_sample or {}).get("actual_reachable_power"),
            "strict_quorum_threshold": (
                STRICT_QUORUM_FRACTION if self.attack_type == "authority-isolation" else None
            ),
            "signed_distance_from_quorum": (self._isolation_selection or {}).get("signed_distance_from_quorum"),
            "pre_attack_weight_epoch": (self._isolation_selection or {}).get("pre_attack_weight_epoch"),
            "pre_attack_weight_snapshot": (self._isolation_selection or {}).get("pre_attack_weight_snapshot"),
            "isolated_authorities": (self._isolation_selection or {}).get("isolated_authorities", []),
            "reachable_authorities": (self._isolation_selection or {}).get("reachable_authorities", []),
            "isolated_authority_count": (self._isolation_selection or {}).get("isolated_authority_count", 0),
            "reachable_authority_count": (self._isolation_selection or {}).get("reachable_authority_count"),
            "isolated_honest_weight_units": (self._last_isolation_reachability_sample or {}).get("isolated_honest_weight_units"),
            "isolated_byzantine_weight_units": (self._last_isolation_reachability_sample or {}).get("isolated_byzantine_weight_units"),
            "reachable_honest_weight_units": (self._last_isolation_reachability_sample or {}).get("reachable_honest_weight_units"),
            "reachable_byzantine_weight_units": (self._last_isolation_reachability_sample or {}).get("reachable_byzantine_weight_units"),
            "isolation_installation": self._isolation_installation,
            "isolation_rule_counters": self._isolation_counters,
            "isolation_positions": self._isolation_positions,
            "isolation_cleanup": self._isolation_cleanup,
            "connectivity_probes": self._connectivity_probes,
            "attack_validation_success": self._isolation_validation_success(),
        }

    def _isolation_validation_success(self) -> bool | None:
        if self.attack_type != "authority-isolation":
            return None
        if self._isolation_cleanup is None:
            return None
        installed = bool((self._isolation_installation or {}).get("install_success", not self.targets))
        cleaned = bool(self._isolation_cleanup.get("cleanup_success"))
        # A cut can only be interpreted as an isolation attack if the selected
        # authority was reachable before rules were installed.  Otherwise a
        # sparse or mobile topology has already partitioned the experiment and
        # zero confirmations must not be attributed to the attack.
        pre_probe = self._connectivity_probes.get("pre") or {}
        pre_reachable = int(pre_probe.get("succeeded", 0)) > 0
        return installed and cleaned and pre_reachable and self._isolation_selection is not None

    def write_metadata(self) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with (self.log_dir / "attack_metadata.json").open("w", encoding="utf-8") as f:
            json.dump(self.metadata(), f, indent=2, sort_keys=True)
            f.write("\n")

    def _cleanup_packet_loss_rules(self) -> None:
        self._packet_loss_drop_counters = collect_packet_loss_stats(self.targets)
        rules_before = int(
            (self._packet_loss_drop_counters.get("totals", {}) if self._packet_loss_drop_counters else {})
            .get("rules", 0)
            or 0
        )
        cleanup_packet_loss(self.targets)
        post_cleanup = collect_packet_loss_stats(self.targets)
        remaining_rules = int(post_cleanup.get("totals", {}).get("rules", 0) or 0)
        self._packet_loss_cleanup = {
            "rules_before_cleanup": rules_before,
            "remaining_rules": remaining_rules,
            "removed_rules": max(rules_before - remaining_rules, 0),
            "cleanup_success": remaining_rules == 0,
            "post_cleanup_counters": post_cleanup,
        }
        self._packet_loss_active = False


    def _current_reachability(self, isolation_active: bool = True, phase: str | None = None) -> dict:
        if self.weight_registry is None:
            raise ValueError("authority isolation requires a weight registry")
        snapshot = self.weight_registry.current_snapshot()
        isolated = (
            set((self._isolation_selection or {}).get("isolated_authorities", []))
            if isolation_active else set()
        )
        reachable = [name for name in snapshot.committee if name not in isolated]
        units = sum(snapshot.weight_for(name) for name in reachable)
        byzantine = {
            node.name for node in self.authority_nodes
            if bool(getattr(node, "is_byzantine", False))
        }
        reachable_byzantine = sum(snapshot.weight_for(name) for name in reachable if name in byzantine)
        reachable_honest = units - reachable_byzantine
        isolated_byzantine = sum(snapshot.weight_for(name) for name in isolated if name in byzantine)
        isolated_honest = sum(snapshot.weight_for(name) for name in isolated if name not in byzantine)
        actual = units / snapshot.total_weight_units
        return {
            "time": time.time(),
            "epoch": snapshot.epoch,
            "weights": snapshot.weights,
            "total_weight_units": snapshot.total_weight_units,
            "reachable_weight_units": units,
            "actual_reachable_power": actual,
            "strict_quorum_threshold": STRICT_QUORUM_FRACTION,
            "signed_distance_from_quorum": actual - STRICT_QUORUM_FRACTION,
            "quorum_available": units * 3 > snapshot.total_weight_units * 2,
            "isolated_authorities": sorted(isolated),
            "reachable_authorities": reachable,
            "isolated_authority_count": len(isolated),
            "reachable_authority_count": len(reachable),
            "reachable_honest_weight_units": reachable_honest,
            "reachable_byzantine_weight_units": reachable_byzantine,
            "isolated_honest_weight_units": isolated_honest,
            "isolated_byzantine_weight_units": isolated_byzantine,
            "phase": phase,
            "isolation_active": isolation_active,
        }

    def _record_reachability(self, isolation_active: bool = True, phase: str | None = None) -> None:
        sample = self._current_reachability(isolation_active=isolation_active, phase=phase)
        self._last_reachability_sample = sample
        if isolation_active:
            self._last_isolation_reachability_sample = sample
        append_reachability_sample(self.log_dir / "authority_reachability.jsonl", sample)
        oracle = getattr(self.runtime, "safety_oracle", None)
        if oracle is not None:
            oracle.record_weight_snapshot(
                epoch=sample["epoch"],
                phase=str(phase or "unknown"),
                reachable_authorities=sample["reachable_authorities"],
                timestamp=sample["time"],
            )

    def _prepare_isolation_targets(self) -> None:
        snapshot = self.weight_registry.current_snapshot()
        node_by_name = {node.name: node for node in self.all_nodes}
        planned = list((self.target_plan.get("primary") or {}).get("targets", ()))
        explicit = self.isolation_targets if self.isolation_targets is not None else planned
        if explicit is not None:
            unknown = sorted(set(explicit) - set(node_by_name))
            if unknown:
                raise ValueError(f"unknown isolation targets: {', '.join(unknown)}")
            explicit_authorities = [name for name in explicit if name in snapshot.committee]
            selection = select_isolated_authorities(
                snapshot.committee, snapshot.weights, self.isolation_reachable_power,
                self.seed, explicit_targets=explicit_authorities,
            )
            self.target_names = list(dict.fromkeys(explicit))
        else:
            selection = select_isolated_authorities(
                snapshot.committee, snapshot.weights, self.isolation_reachable_power, self.seed,
            )
            self.target_names = list(selection["isolated_authorities"])

        # Authority-isolation experiments model the protocol's tolerated fault
        # regime.  The isolated set must be strictly smaller than N / 3, so a
        # strict >2/3 quorum remains reachable.  Enforce this against the live
        # committee because weighted epochs can change the selected subset.
        isolated_count = len(selection["isolated_authorities"])
        committee_size = len(snapshot.committee)
        if isolated_count * 3 >= committee_size:
            raise ValueError(
                "authority isolation requires f < N/3: "
                f"selected {isolated_count} of {committee_size} authorities; "
                "increase --isolation-reachable-power or select fewer --isolation-targets"
            )
        selection["pre_attack_weight_epoch"] = snapshot.epoch
        selection["pre_attack_weight_snapshot"] = {
            "epoch": snapshot.epoch,
            "committee": list(snapshot.committee),
            "committee_digest": snapshot.committee_digest,
            "weights": snapshot.weights,
            "total_weight_units": snapshot.total_weight_units,
        }
        self._isolation_selection = selection
        self.targets = [node_by_name[name] for name in self.target_names]

    def _install_isolation(self) -> None:
        reachable_nodes = [node for node in self.all_nodes if node.name not in set(self.target_names)]
        self._connectivity_probes["pre"] = probe_connectivity(reachable_nodes, self.targets)
        if self.isolation_mode == "cut":
            self._isolation_installation = apply_cut(self.targets)
        elif self.isolation_mode == "loss":
            self._isolation_installation = apply_packet_loss(self.targets, self.isolation_loss_probability)
        else:
            self._isolation_positions = apply_range_isolation(self.targets, reachable_nodes)
            self._isolation_installation = dict(self._isolation_positions)

    def _cleanup_isolation(self) -> None:
        reachable_nodes = [node for node in self.all_nodes if node.name not in set(self.target_names)]
        if self.isolation_mode == "cut":
            self._isolation_counters = collect_cut_stats(self.targets)
            before = int(self._isolation_counters["totals"]["rules"])
            cleanup_cut(self.targets)
            after_stats = collect_cut_stats(self.targets)
            remaining = int(after_stats["totals"]["rules"])
            self._isolation_cleanup = {
                "rules_before_cleanup": before,
                "removed_rules": max(before - remaining, 0),
                "remaining_rules": remaining,
                "cleanup_success": remaining == 0,
                "post_cleanup_counters": after_stats,
            }
        elif self.isolation_mode == "loss":
            self._packet_loss_drop_counters = collect_packet_loss_stats(self.targets)
            before = int(self._packet_loss_drop_counters["totals"]["rules"])
            cleanup_packet_loss(self.targets)
            post = collect_packet_loss_stats(self.targets)
            remaining = int(post["totals"]["rules"])
            self._isolation_counters = self._packet_loss_drop_counters
            self._isolation_cleanup = {
                "rules_before_cleanup": before, "removed_rules": max(before - remaining, 0),
                "remaining_rules": remaining, "cleanup_success": remaining == 0,
                "post_cleanup_counters": post,
            }
        else:
            original = (self._isolation_positions or {}).get("original_positions", {})
            self._isolation_cleanup = restore_positions(self.targets, original)
        self._connectivity_probes["post"] = probe_connectivity(reachable_nodes, self.targets)

    def _run(self) -> None:
        if self.attack_type == "authority-isolation":
            pre_deadline = time.time() + max(self.tpre, 0.0)
            while not self._stop.is_set() and time.time() < pre_deadline:
                self._record_reachability(isolation_active=False, phase="before")
                self._stop.wait(min(1.0, max(pre_deadline - time.time(), 0.0)))
            if self._stop.is_set():
                return
        elif not self._sleep(self.tpre):
            return

        if self.attack_type == "authority-isolation":
            try:
                self._prepare_isolation_targets()
                self._install_isolation()
                self._record_reachability(isolation_active=True, phase="during")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                try:
                    self._cleanup_isolation()
                    self._isolation_cleanup["attack_error"] = error
                except Exception as cleanup_exc:
                    self._isolation_cleanup = {
                        "cleanup_success": False,
                        "attack_error": error,
                        "cleanup_error": f"{type(cleanup_exc).__name__}: {cleanup_exc}",
                    }
                self.write_metadata()
                self.runtime.record_event({"event": "attack_failed", **self.metadata()})
                return

        isolation_deadline = time.time() + max(self.tatk, 0.0)

        self.runtime.record_event(
            {
                "event": "attack_started",
                **self.metadata(),
            }
        )

        if self.attack_type == "relay":
            try:
                self._set_relay_active(True)
            except Exception as exc:
                self.runtime.record_event({"event": "attack_failed", "error": f"relay activation: {exc}",
                                           **self.metadata()})
                try:
                    self._set_relay_active(False)
                except Exception as cleanup_exc:
                    self.runtime.record_event({"event": "attack_cleanup_failed",
                                               "error": f"relay cleanup: {cleanup_exc}"})
                self.write_metadata()
                return

        if self.attack_type == "authority-isolation":
            reachable_nodes = [node for node in self.all_nodes if node.name not in set(self.target_names)]
            self._connectivity_probes["during"] = probe_connectivity(reachable_nodes, self.targets)

        if self.attack_type in {"packetloss", "packetloss-load"}:
            if self.loss_probability > 0.0:
                self._packet_loss_installation = apply_packet_loss(
                    self.targets, self.loss_probability
                )
                self._packet_loss_active = True
            else:
                self._packet_loss_installation = {
                    "attempted_rules": 0,
                    "installed_rules": 0,
                    "install_success": True,
                    "probability": self.loss_probability,
                    "target_count": len(self.targets),
                    "noop": True,
                }
                self.runtime.record_event(
                    {
                        "event": "attack_noop",
                        "reason": "packetloss_probability_zero",
                        **self.metadata(),
                    }
                )
            self.runtime.record_event(
                {
                    "event": "packet_loss_rules_installed",
                    **self.metadata(),
                }
            )

        if self.attack_type in {"load", "packetloss-load"}:
            node_by_name = {node.name: node for node in self.all_nodes}
            source_names = list(
                (self.target_plan.get("load_sources") or {}).get("targets", ())
            )
            destination_names = list(
                (self.target_plan.get("load_destination_authorities") or {}).get("targets", ())
            )
            sources = [node_by_name[name] for name in source_names]
            destination_authorities = [node_by_name[name] for name in destination_names]
            self._load_injector = SyntheticLoadInjector(
                runtime=self.runtime,
                source_nodes=sources,
                destination_nodes=self.client_nodes,
                authority_targets=destination_authorities,
                rate=self.load_rate,
                seed=self.seed + 1009,
            )
            self._load_injector.start(self.tatk)

        if self.attack_type == "authority-isolation":
            while not self._stop.is_set() and time.time() < isolation_deadline:
                self._record_reachability(isolation_active=True, phase="during")
                self._stop.wait(min(1.0, max(isolation_deadline - time.time(), 0.0)))
        else:
            self._sleep(self.tatk)

        if self._load_injector is not None:
            self._load_injector.stop()
            self._load_injector = None

        if self._packet_loss_active:
            self._cleanup_packet_loss_rules()
            self.runtime.record_event(
                {
                    "event": "packet_loss_drop_counters",
                    **self.metadata(),
                }
            )
            self.runtime.record_event(
                {
                    "event": "packet_loss_rules_removed",
                    **self.metadata(),
                }
            )

        if self.attack_type == "relay" and self._relay_active:
            self._set_relay_active(False)

        if self.attack_type == "authority-isolation":
            with self._cleanup_lock:
                if self._isolation_cleanup is None:
                    self._cleanup_isolation()
            self._record_reachability(isolation_active=False, phase="after")
            self.runtime.record_event({"event": "authority_isolation_removed", **self.metadata()})

        self.runtime.record_event(
            {
                "event": "attack_stopped",
                **self.metadata(),
            }
        )
        if self.attack_type == "authority-isolation":
            post_deadline = time.time() + max(self.tpost, 0.0)
            while not self._stop.is_set() and time.time() < post_deadline:
                self._record_reachability(isolation_active=False, phase="after")
                self._stop.wait(min(1.0, max(post_deadline - time.time(), 0.0)))
        self.write_metadata()
