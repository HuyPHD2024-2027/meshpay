"""RAPID-D. Deadline utility adaptation for MeshPay, including group destinations."""
from collections import defaultdict
from math import exp
import threading
import time

from meshpay.dtn.routing.epidemic import main
from meshpay.dtn.router import DTNRouter

GROUP = tuple(f"auth{i}" for i in range(1,9))


def targets(bundle):
    return GROUP if bundle.dst == "group:authorities" else (bundle.dst,)


def gain(remaining, old_rate, new_rate):
    """Probability increment under independent exponential effective delays."""
    return exp(-remaining * old_rate) * (1 - exp(-remaining * new_rate))


class RapidDeadlineRouter(DTNRouter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mu = threading.RLock()
        self.meetings = {}
        self.rates = {}
        self.carriers = defaultdict(dict)
        self.receipts = {}
        self.backlog = {}
        self.transfers = {}
        self.store.replica_value = self.retention

    def delivered(self, bundle):
        with self.mu:
            self.receipts[bundle.bundle_id, self.node] = bundle.created_at + bundle.ttl

    def observe_peer_summary(self, peer_node, summary):
        now = time.time()
        meta = summary.get("routing", {})
        with self.mu:
            if not summary.get("contact_continuation"):
                last, elapsed, n = self.meetings.get(peer_node, (None, 0, 0))
                if last is not None and now > last:
                    elapsed += now-last
                    n += 1
                    self.rates[self.node,peer_node] = n/elapsed
                self.meetings[peer_node] = now,elapsed,n
            for d,rate in meta.get("rates",{}).items():
                self.rates[peer_node,d] = rate
            for i,d,end in meta.get("receipts",[]):
                if end > now:
                    self.receipts[i,d] = end
            for i in list(self.carriers):
                self.carriers[i].pop(peer_node,None)
                if not self.carriers[i]:
                    del self.carriers[i]
            for i in summary.get("ids",[]):
                self.carriers[i][peer_node] = now
            self.backlog[peer_node] = meta.get("queue",{})

    def opportunity(self, peer, size):
        if size:
            with self.mu:
                total,n = self.transfers.get(peer,(0,0))
                self.transfers[peer] = total+size,n+1

    def summary_metadata(self):
        queue = defaultdict(int)
        for b in self.store.all():
            for d in targets(b):
                queue[d] += b.size_bytes
        now = time.time()
        with self.mu:
            self.receipts = {k:v for k,v in self.receipts.items() if v>now}
            # Bound the acknowledgment vector and rotate through live receipts.
            entries = list(self.receipts.items())
            offset = getattr(self,'offset',0) % max(1,len(entries))
            self.offset = offset+256
            return dict(rates={d:v for (n,d),v in self.rates.items() if n==self.node},
                        queue=dict(queue), receipts=[[i,d,t] for (i,d),t in
                                                     (entries[offset:]+entries[:offset])[:256]])

    def rate(self,node,d):
        total,n = self.transfers.get(node,(0,0))
        capacity = total/n if n else self.max_bytes_per_exchange
        waiting = self.backlog.get(node,{}).get(d,0)
        return self.rates.get((node,d),0)/(1+waiting//max(1,capacity))

    def utility(self,b,peer,now):
        remaining = max(0,b.created_at+b.ttl-now)
        carriers = self.carriers.get(b.bundle_id,{})
        value = 0
        for d in targets(b):
            if (b.bundle_id,d) in self.receipts:
                continue
            old = sum(self.rate(n,d) for n in carriers if n != peer)
            if peer != self.node:
                old += self.rate(self.node,d)
            value += gain(remaining,old,self.rate(peer,d))
        return value/max(1,b.size_bytes)

    def retention(self,b):
        with self.mu:
            return self.utility(b,self.node,time.time()),b.created_at,b.bundle_id

    def select_bundles_for_peer(self,peer_ids,peer_node,local_snapshot=None):
        items = self.store.all() if local_snapshot is None else local_snapshot
        now = time.time()
        with self.mu:
            choices = []
            for b in items:
                if b.expired(now) or b.bundle_id in peer_ids or b.dst == self.node:
                    continue
                pending = [d for d in targets(b) if (b.bundle_id,d) not in self.receipts]
                if not pending:
                    continue
                choices.append((peer_node not in pending,-self.utility(b,peer_node,now),
                                b.created_at,b.bundle_id,b))
            return [x[-1] for x in sorted(choices)[:self.max_bundles_per_exchange]]


if __name__ == "__main__":
    main(RapidDeadlineRouter)
