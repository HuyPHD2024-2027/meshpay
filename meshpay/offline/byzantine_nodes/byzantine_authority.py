"""Byzantine authority foundation.

Concrete omission/equivocation actions are intentionally added in Task 04.
This class currently preserves the honest validation and signing path.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from meshpay.offline.nodes.authority import Authority

from .byzantine_profiles import ActorProfile, ActorRole


class ByzantineAuthority(Authority):
    def __init__(
        self,
        *args,
        byzantine_profile: ActorProfile | Mapping[str, Any] | None = None,
        byzantine_seed: int = 0,
        byzantine_event_sink: Callable[[dict[str, Any]], None] | None = None,
        **kwargs,
    ) -> None:
        profile = (
            byzantine_profile
            if isinstance(byzantine_profile, ActorProfile)
            else ActorProfile.from_dict(ActorRole.AUTHORITY, byzantine_profile)
        )
        self.byzantine_profile = profile
        self.byzantine_seed = int(byzantine_seed)
        self.byzantine_events: list[dict[str, Any]] = []
        self._byzantine_event_sink = byzantine_event_sink
        super().__init__(*args, **kwargs)
        self._record_node_event("byzantine_node_initialized")

    @property
    def is_byzantine(self) -> bool:
        return True

    def _record_node_event(self, event: str, **fields: Any) -> None:
        entry = {
            "event": event,
            "actor": self.name,
            "actor_role": ActorRole.AUTHORITY.value,
            "behavior": self.byzantine_profile.behavior,
            "activation": self.byzantine_profile.activation.value,
            "seed": self.byzantine_seed,
            **fields,
        }
        self.byzantine_events.append(entry)
        if self._byzantine_event_sink is not None:
            self._byzantine_event_sink(dict(entry))
