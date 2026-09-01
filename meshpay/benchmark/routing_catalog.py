"""Canonical, protocol-neutral presentation metadata."""
ROUTING_ORDER = ("epidemic", "spray-and-wait", "prophet", "local-q", "wafl-q", "cached-dfl-q", "ca-fel")
ROUTING_LABELS = {"epidemic": "Epidemic", "spray-and-wait": "Spray-and-Wait", "prophet": "PRoPHET", "local-q": "Local-Q", "wafl-q": "WAFL-Q", "cached-dfl-q": "Cached-DFL-Q", "ca-fel": "CA-FEL"}
ROUTING_COLORS = {"epidemic": "#1E88E5", "spray-and-wait": "#FB8C00", "prophet": "#E53935", "local-q": "#6A1B9A", "wafl-q": "#00897B", "cached-dfl-q": "#5D4037", "ca-fel": "#3949AB"}
ROUTING_MARKERS = {"epidemic": "o", "spray-and-wait": "s", "prophet": "^", "local-q": "D", "wafl-q": "P", "cached-dfl-q": "X", "ca-fel": "*"}

def ordered(routers):
    unknown = sorted(set(routers) - set(ROUTING_ORDER))
    if unknown:
        raise ValueError(f"unknown routing protocol(s): {', '.join(unknown)}")
    present = set(routers)
    return [router for router in ROUTING_ORDER if router in present]
