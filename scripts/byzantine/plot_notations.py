#!/usr/bin/env python3
"""Global plotting notations and styling configuration for MeshPay Byzantine evaluation.

Provides a single source of truth for:
- Color palette (hex, rgb)
- Markers, line styles, line widths
- Series display labels
- Matplotlib rcParams / publication theme

Ensures visual and taxonomic consistency across all publication figures and drafts:
- Figure 01 & 02: Throughput & Latency vs. Packet Loss
- Figure 07a & 07b: Byzantine Users (Double Spend, Protocol Flood)
- Figure 08a & 08b: Byzantine Authorities (Silent, Equivocate, Delay)
- Figure 11: DTN Routing Protocols (Spray-and-Wait, Epidemic, PRoPHET)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

# =============================================================================
# Core Color Palette (Publication Grade)
# =============================================================================
PALETTE = {
    "navy": "#1B2A4A",         # Primary baseline / text / axes
    "brick_red": "#C0392B",    # Silent authority / Severe failure
    "purple": "#6C3483",       # Equivocating authority / Protocol fork
    "orange": "#D35400",       # Delay authority / Protocol flood / Timeout
    "teal": "#008080",         # Double spend / Alternate baseline / High performance
    "dark_teal": "#007F7B",    # Targeted load / Network stress
    "green": "#2CA02C",        # Spray-and-Wait DTN
    "blue": "#1F77B4",         # Epidemic DTN
    "amber": "#FF7F0E",        # PRoPHET DTN
    "slate": "#7F8C8D",        # Timeouts / Neutral thresholds
    "grid_gray": "#DFE1E4",    # Subtle grid lines
    "spine_gray": "#D5D8DC",   # Frame borders
}

# =============================================================================
# Standard Notations Mapping
# =============================================================================
SERIES_NOTATIONS: Dict[str, Dict[str, Any]] = {
    # -------------------------------------------------------------------------
    # Baseline & Reference
    # -------------------------------------------------------------------------
    "honest": {
        "label": "Honest baseline",
        "short_label": "Honest",
        "category": "baseline",
        "color": PALETTE["navy"],
        "marker": "o",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Unimpaired honest authority/user baseline",
    },
    "quorum_boundary": {
        "label": r"Quorum Boundary $F_e = 1/3$",
        "short_label": "Quorum Boundary",
        "category": "threshold",
        "color": PALETTE["navy"],
        "marker": None,
        "linestyle": "--",
        "linewidth": 1.6,
        "markersize": 0,
        "description": "Theoretical safety threshold boundary for Byzantine weight",
    },
    "settlement_timeout": {
        "label": "Settlement Timeout",
        "short_label": "Timeout",
        "category": "threshold",
        "color": PALETTE["slate"],
        "marker": None,
        "linestyle": ":",
        "linewidth": 1.6,
        "markersize": 0,
        "description": "Offline transaction settlement timeout window",
    },

    # -------------------------------------------------------------------------
    # Authority Byzantine Behaviors (Matches Fig 8a / 8b)
    # -------------------------------------------------------------------------
    "silent": {
        "label": "Silent",
        "short_label": "Silent",
        "category": "authority_behavior",
        "color": PALETTE["brick_red"],
        "marker": "s",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Crash/omission fault: Byzantine authority suppresses all votes",
    },
    "equivocate": {
        "label": "Equivocating",
        "short_label": "Equivocating",
        "category": "authority_behavior",
        "color": PALETTE["purple"],
        "marker": "o",
        "linestyle": "-.",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Safety fault: Byzantine authority signs conflicting votes on competing branches",
    },
    "delay": {
        "label": "Delay",
        "short_label": "Delay",
        "category": "authority_behavior",
        "color": PALETTE["orange"],
        "marker": "^",
        "linestyle": "--",
        "linewidth": 2.4,
        "markersize": 8.5,
        "description": "Timing fault: Byzantine authority holds back votes near timeout threshold",
    },

    # -------------------------------------------------------------------------
    # User Byzantine Behaviors (Matches Fig 7a / 7b)
    # -------------------------------------------------------------------------
    "double_spend": {
        "label": "Double Spend",
        "short_label": "Double Spend",
        "category": "user_behavior",
        "color": PALETTE["teal"],
        "marker": "o",
        "linestyle": "-.",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Byzantine payer submits duplicate transfers with the same sequence number",
    },
    "protocol_flood": {
        "label": "Protocol Flood",
        "short_label": "Protocol Flood",
        "category": "user_behavior",
        "color": PALETTE["orange"],
        "marker": "s",
        "linestyle": "--",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Byzantine payer overwhelms mesh with rapid invalid orders",
    },
    "flood": {
        "label": "Protocol Flood",
        "short_label": "Flood",
        "category": "user_behavior",
        "color": PALETTE["orange"],
        "marker": "s",
        "linestyle": "--",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Alias for protocol_flood",
    },
    "replay": {
        "label": "Replay",
        "short_label": "Replay",
        "category": "user_behavior",
        "color": PALETTE["navy"],
        "marker": "^",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.0,
        "description": "Byzantine node re-broadcasts previously signed payment messages",
    },

    # -------------------------------------------------------------------------
    # Network Attacks & Stressors
    # -------------------------------------------------------------------------
    "targeted_load": {
        "label": "Targeted load",
        "short_label": "Targeted load",
        "category": "network_stress",
        "color": PALETTE["dark_teal"],
        "marker": "D",
        "linestyle": ":",
        "linewidth": 2.4,
        "markersize": 7.5,
        "description": "High traffic load directed at consensus authorities to trigger contention",
    },
    "packet_loss_0": {
        "label": "0% Packet Loss",
        "category": "network_stress",
        "color": PALETTE["teal"],
        "marker": "o",
        "linestyle": "-",
        "linewidth": 2.2,
        "markersize": 7.5,
    },
    "packet_loss_25": {
        "label": "25% Packet Loss",
        "category": "network_stress",
        "color": PALETTE["navy"],
        "marker": "s",
        "linestyle": "-",
        "linewidth": 2.2,
        "markersize": 7.5,
    },
    "packet_loss_50": {
        "label": "50% Packet Loss",
        "category": "network_stress",
        "color": PALETTE["orange"],
        "marker": "^",
        "linestyle": "--",
        "linewidth": 2.2,
        "markersize": 8.0,
    },
    "packet_loss_75": {
        "label": "75% Packet Loss",
        "category": "network_stress",
        "color": PALETTE["brick_red"],
        "marker": "d",
        "linestyle": "-.",
        "linewidth": 2.2,
        "markersize": 7.5,
    },

    # -------------------------------------------------------------------------
    # DTN Routing Protocols (Matches Fig 11)
    # -------------------------------------------------------------------------
    "spray_and_wait": {
        "label": "Spray-and-Wait",
        "category": "routing_protocol",
        "color": PALETTE["green"],
        "marker": "o",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.0,
    },
    "epidemic": {
        "label": "Epidemic",
        "category": "routing_protocol",
        "color": PALETTE["blue"],
        "marker": "s",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.0,
    },
    "prophet": {
        "label": "PRoPHET",
        "category": "routing_protocol",
        "color": PALETTE["amber"],
        "marker": "^",
        "linestyle": "-",
        "linewidth": 2.4,
        "markersize": 8.5,
    },
}


def get_style(key: str) -> Dict[str, Any]:
    """Retrieve line and marker style parameters for a given behavior or attack."""
    normalized = key.lower().replace(" ", "_").replace("-", "_")
    if normalized in SERIES_NOTATIONS:
        return dict(SERIES_NOTATIONS[normalized])
    # Fallback default
    return {
        "label": key,
        "short_label": key,
        "color": PALETTE["navy"],
        "marker": "o",
        "linestyle": "-",
        "linewidth": 2.0,
        "markersize": 7.0,
    }


def apply_publication_theme(plt_module=None) -> None:
    """Apply unified publication font, grid, and layout rcParams."""
    import matplotlib.pyplot as plt
    p = plt_module or plt
    p.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Helvetica", "Arial"],
        "font.size": 11,
        "axes.labelsize": 12,
        "axes.titlesize": 13,
        "axes.titleweight": "bold",
        "axes.labelweight": "bold",
        "legend.fontsize": 10,
        "xtick.labelsize": 10.5,
        "ytick.labelsize": 10.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.3,
        "grid.linestyle": "--",
        "grid.color": PALETTE["grid_gray"],
        "lines.linewidth": 2.4,
        "lines.markersize": 8.0,
        "figure.dpi": 300,
    })


def export_json(path: Path) -> None:
    """Export notations mapping to JSON file for cross-tool reproducibility."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump({
            "palette": PALETTE,
            "series": SERIES_NOTATIONS,
        }, f, indent=2)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    out_drafts = root / "figures" / "byzantine_publication_drafts" / "plot_notations.json"
    out_context = root / "context" / "byzantine" / "plot_notations.json"
    export_json(out_drafts)
    export_json(out_context)
    print(f"Exported global notations to:\n  - {out_drafts}\n  - {out_context}")
