#!/usr/bin/env python3

from __future__ import annotations

import time
from typing import List, Optional, Set

from meshpay.dtn.bundle import Bundle
from meshpay.dtn.router import DTNRouter, inject_bundle, parse_args, run_router


class EpidemicRouter(DTNRouter):
    """Epidemic DTN routing policy.

    The base DTNRouter handles neighbour discovery, TCP exchange, backoff,
    and bundle reception. Epidemic routing only decides which bundles should
    be sent to a peer: every bundle the peer does not already know, up to the
    exchange limit.
    """

    def select_bundles_for_peer(
        self,
        peer_ids: Set[str],
        peer_node: str,
        local_snapshot: Optional[List[Bundle]] = None,
    ) -> List[Bundle]:
        known = set(peer_ids)
        bundles = local_snapshot if local_snapshot is not None else self.store.all()
        candidates = [b for b in bundles if b.bundle_id not in known
                      and b.dst != self.node and not b.expired()]
        if self.store.quorum.policy != "off":
            return self.store.quorum.rank_for_peer(
                candidates,
                known,
                peer_node,
                now=time.time(),
                limit=self.max_bundles_per_exchange,
                byte_limit=self.max_bytes_per_exchange,
                states_by_key=self.store.quorum_snapshot(),
            )
        candidates.sort(key=lambda bundle: (bundle.dst != peer_node, bundle.created_at))
        return candidates[: self.max_bundles_per_exchange]


def main(router_class=EpidemicRouter) -> None:
    args = parse_args()

    if args.inject:
        if not args.dst:
            raise SystemExit("--inject requires --dst")
        if args.payload is None and args.payload_json is None:
            raise SystemExit("--inject requires --payload or --payload-json")
        inject_bundle(args)
        return

    router = router_class(
        node=args.node,
        store_path=args.store,
        discovery_port=args.discovery_port,
        exchange_port=args.exchange_port,
        discovery_interval=args.discovery_interval,
        connect_timeout=args.connect_timeout,
        socket_timeout=args.socket_timeout,
        max_backoff=args.max_backoff,
        max_parallel_exchanges=args.max_parallel_exchanges,
        max_bundles_per_exchange=args.max_bundles_per_exchange,
        max_bytes_per_exchange=args.max_bytes_per_exchange,
        max_store_bundles=args.max_store_bundles,
        max_store_bytes=args.max_store_bytes,
        max_summary_ids=args.max_summary_ids,
        max_inbound_exchanges=args.max_inbound_exchanges,
        contact_miss_log_interval=args.contact_miss_log_interval,
        success_cooldown=args.success_cooldown,
        discovery_mode=args.discovery_mode,
        wireless_iface=args.wireless_iface,
        static_peers=args.peer,
        control_socket=args.control_socket,
        delivery_socket=args.delivery_socket,
        trace_file=args.trace_file, trace_seed=args.trace_seed,
        trace_scenario=args.trace_scenario, trace_role=args.trace_role,
        endpoint_groups=args.endpoint_group,
        quorum_policy=args.quorum_policy,
        quorum_deadline=args.quorum_deadline,
    )
    run_router(router)


if __name__ == "__main__":
    main()
