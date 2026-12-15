"""Wi-Fi 6 (IEEE 802.11ax) smartphone-oriented emulation helpers for MeshPay."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import functools
import math
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Iterator, Tuple

import pkg_resources
from mininet.log import info, warn
from mn_wifi.frequency import Frequency
from mn_wifi.link import adhoc, hostapd_supports_option, wmediumd
from mn_wifi.net import Mininet_wifi
from mn_wifi.propagationModels import GetPowerGivenRange
from mn_wifi.wmediumdConnector import WStarter, interference

from meshpay.models.radio.phy import WiFi6Params


VALID_WIFI6_MODES = ("ax2", "ax5", "ax", "g")
VALID_WIFI6_TOPOLOGIES = ("softap_p2p", "adhoc_calibrated")


@dataclass(frozen=True)
class WiFi6EmulationConfig:
    """Configuration for Wi-Fi 6 (802.11ax) Mininet-WiFi meshpay.experiments."""

    wifi_mode: str = "ax5"
    channel: int = 36
    bw_mhz: int = 20
    mcs: int = 7
    nss: int = 1
    topology: str = "softap_p2p"
    txpower: int = 15
    node_range: float = 30.0
    distance_m: float = 10.0
    n_nodes: int = 2
    propagation_exp: float = 3.2
    shadowing_variance: float = 2.0
    seed: int = 20
    ssid: str = "meshpayWiFi6"
    apply_tc: bool = True

    def validate(self) -> None:
        if self.wifi_mode not in VALID_WIFI6_MODES:
            raise ValueError(f"wifi_mode must be one of {VALID_WIFI6_MODES}")
        if self.topology not in VALID_WIFI6_TOPOLOGIES:
            raise ValueError(f"topology must be one of {VALID_WIFI6_TOPOLOGIES}")
        if self.n_nodes < 2:
            raise ValueError("n_nodes must be >= 2")
        if self.node_range <= 0 or self.distance_m <= 0:
            raise ValueError("node_range and distance_m must be > 0")


def wifi6_params_from_config(cfg: WiFi6EmulationConfig) -> WiFi6Params:
    """Map emulation mode and channel width onto analytical ``WiFi6Params``."""
    band_map = {
        "ax2": "2.4ghz",
        "g": "2.4ghz",
        "ax5": "5ghz",
        "ax": "6ghz",
    }
    return WiFi6Params(
        band=band_map[cfg.wifi_mode],
        bw_mhz=cfg.bw_mhz,
        mcs=cfg.mcs,
        nss=cfg.nss,
    )


def apply_wifi6_tc_calibration(
    node,
    params: WiFi6Params,
    intf_name: str | None = None,
    *,
    include_netem_delay: bool = False,
) -> str:
    """Apply TBF rate shaping calibrated to 802.11ax PHY rate (and optional netem delay)."""
    iface = intf_name or f"{node.name}-wlan0"
    rate_mbit = max(1.0, round(params.phy_rate_mbps, 2))
    cmd = (
        f"tc qdisc replace dev {iface} root handle 1: tbf "
        f"rate {rate_mbit}mbit burst 32kb latency 50ms"
    )
    if include_netem_delay:
        # One-way baseline MAC/PHY fixed delay (half of 201.5 us round-trip is ~0.10 ms)
        delay_ms = max(0.05, round(0.5 * params.fixed_txop_overhead_us / 1000.0, 3))
        cmd += (
            f" && tc qdisc replace dev {iface} parent 1:1 handle 10: "
            f"netem delay {delay_ms}ms"
        )
    return node.cmd(cmd)


def _run_wifi_cmd(node, command: str) -> bool:
    """Execute a shell command in *node* namespace and return True if exit code is 0."""
    out = (node.cmd(f"{command} >/dev/null 2>&1; echo $?") or "").strip().splitlines()
    return bool(out) and out[-1].strip() == "0"


def _node_wireless_iface(node) -> str:
    """Resolve the active wireless interface name (e.g. sta1-wlan0 or sta1-mp0) for *node*."""
    wintfs = getattr(node, "wintfs", None)
    if isinstance(wintfs, dict) and 0 in wintfs and getattr(wintfs[0], "name", None):
        return str(wintfs[0].name)
    return f"{node.name}-wlan0"


def pin_wifi6_bitrates(nodes: list, cfg: WiFi6EmulationConfig) -> None:
    """Pin high-rate MCS/legacy masks so minstrel_ht does not stay at 6 Mb/s (MCS 0)."""
    if cfg.wifi_mode == "ax5":
        band = "5"
    elif cfg.wifi_mode in ("ax2", "g"):
        band = "2.4"
    elif cfg.wifi_mode == "ax":
        band = "6"
    else:
        return

    he_supported = hostapd_supports_80211ax()
    for node in nodes:
        iface = _node_wireless_iface(node)
        if band == "5":
            candidates = (
                [
                    f"iw dev {iface} set bitrates he-mcs-5 1:{cfg.mcs}",
                    f"iw dev {iface} set bitrates ht-mcs-5 {cfg.mcs}",
                    f"iw dev {iface} set bitrates legacy-5 54",
                ]
                if he_supported
                else [
                    f"iw dev {iface} set bitrates legacy-5 54 ht-mcs-5 {cfg.mcs}",
                    f"iw dev {iface} set bitrates ht-mcs-5 {cfg.mcs}",
                    f"iw dev {iface} set bitrates legacy-5 54",
                ]
            )
        elif band == "2.4":
            candidates = [
                f"iw dev {iface} set bitrates ht-mcs-2.4 {cfg.mcs}",
                f"iw dev {iface} set bitrates legacy-2.4 54",
            ]
        else:
            candidates = [f"iw dev {iface} set bitrates he-mcs-6 1:{cfg.mcs}"]

        for cmd in candidates:
            if _run_wifi_cmd(node, cmd):
                break


def apply_wifi6_station_calibration(
    nodes: list,
    *,
    wifi_mode: str,
    channel: int,
    bw_mhz: int = 20,
    mcs: int = 7,
    nss: int = 1,
    pin_bitrates: bool = False,
) -> None:
    """Apply Wi-Fi 6 tc rate shaping and optional MCS pinning across ad-hoc/mesh benchmark stations."""
    cfg = WiFi6EmulationConfig(
        wifi_mode=wifi_mode,
        channel=channel,
        bw_mhz=bw_mhz,
        mcs=mcs,
        nss=nss,
        topology="adhoc_calibrated",
        n_nodes=max(2, len(nodes)),
    )
    cfg.validate()
    params = wifi6_params_from_config(cfg)
    for node in nodes:
        apply_wifi6_tc_calibration(
            node,
            params,
            intf_name=_node_wireless_iface(node),
            include_netem_delay=False,
        )
    if pin_bitrates:
        pin_wifi6_bitrates(nodes, cfg)


def compute_node_positions(cfg: WiFi6EmulationConfig) -> list[tuple[str, str]]:
    """Return deterministic (node_name, 'x,y,0') pairs for 2+ node meshpay.experiments."""
    if cfg.n_nodes == 2:
        return [
            ("sta1", "10.00,10.00,0"),
            ("sta2", f"{10.0 + cfg.distance_m:.2f},10.00,0"),
        ]
    # sta2 sits at center (50, 50) acting as shared peer/GO; other nodes surround it.
    cx, cy = 50.0, 50.0
    positions = [("sta2", f"{cx:.2f},{cy:.2f},0")]
    others = ["sta1"] + [f"sta{i}" for i in range(3, cfg.n_nodes + 1)]
    for idx, name in enumerate(others):
        angle = 2.0 * math.pi * idx / len(others)
        x = cx + cfg.distance_m * math.cos(angle)
        y = cy + cfg.distance_m * math.sin(angle)
        positions.append((name, f"{x:.2f},{y:.2f},0"))
    positions.sort(key=lambda item: int(item[0][3:]))
    return positions


def hostapd_supports_80211ax() -> bool:
    """Return True if the system hostapd binary supports ``ieee80211ax=1``."""
    return hostapd_supports_option("ieee80211ax")


@functools.lru_cache(maxsize=1)
def wmediumd_supports_wifi6_ax5() -> bool:
    """Return True if the installed wmediumd binary includes the ``+wifi6-ax5`` timing patch."""
    try:
        proc = subprocess.run(
            ["wmediumd", "-V"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        return "+wifi6-ax5" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


@functools.lru_cache(maxsize=1)
def wmediumd_supports_trace() -> bool:
    """Return True if the installed wmediumd binary includes the ``+trace`` instrumentation."""
    try:
        proc = subprocess.run(
            ["wmediumd", "-V"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        return "+trace" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def _parse_global_regdomain(reg_get_output: str) -> str | None:
    """Return the country code from the ``global`` section of ``iw reg get``."""
    in_global = False
    for raw_line in reg_get_output.splitlines():
        line = raw_line.strip()
        if not in_global:
            if line == "global":
                in_global = True
            continue
        if not line or line.startswith("phy#"):
            break
        match = re.match(r"^country\s+([A-Z0-9]{2}):", line)
        if match:
            return match.group(1)
    return None


def ensure_5ghz_regdomain(country: str | None = None) -> bool:
    """Ensure global regulatory domain allows 5 GHz IBSS (channel 36 / 5180 MHz) when root."""
    code = (country or os.environ.get("MESHPAY_REGDOMAIN", "US")).strip().upper()
    if not code or os.geteuid() != 0:
        return False
    try:
        cur = subprocess.run(
            ["iw", "reg", "get"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        if cur.returncode == 0 and _parse_global_regdomain(cur.stdout or "") == code:
            return True
        res = subprocess.run(
            ["iw", "reg", "set", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            time.sleep(0.15)
            info(f"*** Set global regulatory domain to {code} for 5 GHz IBSS\n")
            return True
        warn(f"Warning: 'iw reg set {code}' failed ({res.returncode}): {(res.stdout or '').strip()}\n")
        return False
    except (OSError, subprocess.SubprocessError) as exc:
        warn(f"Warning: failed to ensure regulatory domain {code}: {exc}\n")
        return False


def verify_adhoc_ibss_joined(nodes: list, *, timeout_s: float = 15.0) -> None:
    """Poll until every ad-hoc node reports ``Joined IBSS``, or raise immediately."""
    if not nodes:
        return
    pending = [(node, _node_wireless_iface(node)) for node in nodes]
    deadline = time.monotonic() + max(0.0, timeout_s)
    last_links: dict[str, str] = {}

    while pending:
        still_pending: list[tuple[object, str]] = []
        for node, iface in pending:
            link_out = (node.cmd(f"iw dev {iface} link") or "").strip()
            last_links[iface] = link_out
            if "Joined IBSS" not in link_out:
                still_pending.append((node, iface))
        if not still_pending:
            return
        pending = still_pending
        if time.monotonic() >= deadline:
            break
        time.sleep(0.25)

    details = []
    for node, iface in pending[:3]:
        link_now = last_links.get(iface, "(unavailable)")
        info_now = (node.cmd(f"iw dev {iface} info") or "").strip()
        details.append(f"{node.name} ({iface}):\n  link: {link_now}\n  info: {info_now}")
    try:
        reg_proc = subprocess.run(
            ["iw", "reg", "get"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
        )
        reg_lines = [
            line for line in (reg_proc.stdout or "").splitlines()[:10]
        ]
        reg_summary = "\n".join(reg_lines) if reg_lines else "(empty)"
    except (OSError, subprocess.SubprocessError) as exc:
        reg_summary = f"(unavailable: {exc})"

    unjoined_names = ", ".join(f"{n.name}/{iface}" for n, iface in pending)
    raise RuntimeError(
        f"{len(pending)}/{len(nodes)} ad-hoc node(s) failed to join IBSS within {timeout_s:.1f}s "
        f"({unjoined_names}). On 5 GHz (channel 36 / 5180 MHz), Linux cfg80211 blocks IBSS on "
        f"NO-IR/PASSIVE-SCAN channels when global regdomain is 00; ensure 'iw reg set US' (or FR) "
        f"succeeds.\nGlobal regdomain:\n{reg_summary}\nSample unjoined nodes:\n"
        + "\n".join(details)
    )


@contextmanager
def wmediumd_wifi6_env(
    wifi_mode: str,
    bw_mhz: int = 20,
    mcs: int = 7,
    *,
    spatial_reuse: bool = True,
    spatial_reuse_cca_dbm: int | None = None,
    trace_file: Path | None = None,
    stats_file: Path | None = None,
) -> Iterator[None]:
    """Set or clear opt-in wmediumd Wi-Fi 6 & instrumentation environment variables."""
    keys = (
        "WMEDIUMD_WIFI6_AX5",
        "WMEDIUMD_WIFI6_BW_MHZ",
        "WMEDIUMD_WIFI6_MCS",
        "WMEDIUMD_SPATIAL_REUSE",
        "WMEDIUMD_SPATIAL_REUSE_CCA_DBM",
        "WMEDIUMD_TRACE_FILE",
        "WMEDIUMD_STATS_FILE",
    )
    previous = {k: os.environ.get(k) for k in keys}
    try:
        if wifi_mode in ("ax5", "ax"):
            ensure_5ghz_regdomain()
        if wifi_mode == "ax5":
            os.environ["WMEDIUMD_WIFI6_AX5"] = "1"
            os.environ["WMEDIUMD_WIFI6_BW_MHZ"] = str(bw_mhz)
            os.environ["WMEDIUMD_WIFI6_MCS"] = str(mcs)
            if spatial_reuse:
                os.environ["WMEDIUMD_SPATIAL_REUSE"] = "1"
                if spatial_reuse_cca_dbm is not None:
                    os.environ["WMEDIUMD_SPATIAL_REUSE_CCA_DBM"] = str(spatial_reuse_cca_dbm)
                else:
                    os.environ.pop("WMEDIUMD_SPATIAL_REUSE_CCA_DBM", None)
            else:
                os.environ.pop("WMEDIUMD_SPATIAL_REUSE", None)
                os.environ.pop("WMEDIUMD_SPATIAL_REUSE_CCA_DBM", None)
        else:
            for k in (
                "WMEDIUMD_WIFI6_AX5",
                "WMEDIUMD_WIFI6_BW_MHZ",
                "WMEDIUMD_WIFI6_MCS",
                "WMEDIUMD_SPATIAL_REUSE",
                "WMEDIUMD_SPATIAL_REUSE_CCA_DBM",
            ):
                os.environ.pop(k, None)

        if trace_file is not None:
            os.environ["WMEDIUMD_TRACE_FILE"] = str(trace_file)
        else:
            os.environ.pop("WMEDIUMD_TRACE_FILE", None)

        if stats_file is not None:
            os.environ["WMEDIUMD_STATS_FILE"] = str(stats_file)
        else:
            os.environ.pop("WMEDIUMD_STATS_FILE", None)

        yield
    finally:
        for k, prev_val in previous.items():
            if prev_val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev_val


def _target_freq_mhz(wifi_mode: str, channel: int) -> int | None:
    """Resolve operating center frequency in MHz for *wifi_mode* and *channel*."""
    freq_ghz = Frequency(wifi_mode, channel).freq
    if freq_ghz is None:
        return None
    return int(round(float(freq_ghz) * 1000.0))


def _extract_iw_addr(iw_info: str) -> str | None:
    """Extract the MAC/BSSID from ``iw dev <iface> info`` output."""
    match = re.search(r"\baddr\s+([0-9a-fA-F:]{17})\b", iw_info)
    return match.group(1).lower() if match else None


def _tail_wmediumd_log(max_lines: int = 15) -> str:
    """Return trailing lines of the active wmediumd logfile, if available."""
    logfile = getattr(WStarter, "wmd_logfile", None)
    log_name = getattr(logfile, "name", None) if logfile is not None else None
    if not log_name:
        return "(unavailable)"
    try:
        lines = Path(log_name).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(unavailable)"
    return "\n".join(lines[-max_lines:]) if lines else "(empty)"


def wait_wifi6_ready(
    net: Mininet_wifi,
    nodes: list,
    cfg: WiFi6EmulationConfig,
    timeout_s: float = 10.0,
) -> None:
    """Verify 802.11ax association (for Soft-AP) and IP reachability before benchmarks."""
    go_node = next(n for n in nodes if n.name == "sta2")
    clients = [n for n in nodes if n.name != "sta2"]

    if cfg.topology == "softap_p2p":
        hostapd_pids = go_node.cmd("pgrep -f hostapd").strip()
        if not hostapd_pids:
            go_info = go_node.cmd(f"iw dev {go_node.name}-wlan0 info").strip()
            raise RuntimeError(f"hostapd is not running on {go_node.name}: {go_info}")

        freq_mhz = _target_freq_mhz(cfg.wifi_mode, cfg.channel)
        go_info = go_node.cmd(f"iw dev {go_node.name}-wlan0 info").strip()
        go_bssid = _extract_iw_addr(go_info)
        if freq_mhz is not None and go_bssid is not None:
            connect_args = f"{cfg.ssid} {freq_mhz} {go_bssid}"
        elif freq_mhz is not None:
            connect_args = f"{cfg.ssid} {freq_mhz}"
        else:
            connect_args = cfg.ssid

        retry_thresholds = (0.0, 2.0, 5.0, 7.5)
        for sta in clients:
            sta.cmd(f"ip link set {sta.name}-wlan0 up")
            sta.cmd(f"iw dev {sta.name}-wlan0 disconnect >/dev/null 2>&1 || true")
            start = time.monotonic()
            deadline = start + timeout_s
            next_retry_idx = 0
            last_connect_out = ""
            while True:
                link_out = sta.cmd(f"iw dev {sta.name}-wlan0 link").strip()
                if "Connected to" in link_out:
                    break
                now = time.monotonic()
                if now >= deadline:
                    go_info_now = go_node.cmd(f"iw dev {go_node.name}-wlan0 info").strip()
                    sta_info_now = sta.cmd(f"iw dev {sta.name}-wlan0 info").strip()
                    scan_cmd = (
                        f"iw dev {sta.name}-wlan0 scan freq {freq_mhz}"
                        if freq_mhz is not None
                        else f"iw dev {sta.name}-wlan0 scan"
                    )
                    scan_preview = "\n".join(sta.cmd(scan_cmd).strip().splitlines()[:25])
                    wmd_tail = _tail_wmediumd_log(15)
                    raise RuntimeError(
                        f"{sta.name} failed to associate to {cfg.ssid} within {timeout_s}s.\n"
                        f"iw link: {link_out}\n"
                        f"last connect output: {last_connect_out}\n"
                        f"{sta.name} info: {sta_info_now}\n"
                        f"scan ({scan_cmd}):\n{scan_preview}\n"
                        f"{go_node.name} info: {go_info_now}\n"
                        f"wmediumd tail:\n{wmd_tail}"
                    )
                elapsed = now - start
                if next_retry_idx < len(retry_thresholds) and elapsed >= retry_thresholds[next_retry_idx]:
                    if freq_mhz is not None:
                        sta.cmd(f"iw dev {sta.name}-wlan0 scan freq {freq_mhz} >/dev/null 2>&1")
                    last_connect_out = sta.cmd(f"iw dev {sta.name}-wlan0 connect {connect_args} 2>&1").strip()
                    next_retry_idx += 1
                time.sleep(0.25)

    elif cfg.topology == "adhoc_calibrated":
        verify_adhoc_ibss_joined(nodes, timeout_s=max(timeout_s, 15.0))

    for sta in clients:
        deadline = time.monotonic() + timeout_s
        while True:
            rc_out = sta.cmd("ping -c 1 -W 1 10.0.0.2 >/dev/null 2>&1; echo $?").strip().splitlines()
            if rc_out and rc_out[-1].strip() == "0":
                break
            if time.monotonic() >= deadline:
                ip_info = sta.cmd(f"ip addr show {sta.name}-wlan0").strip()
                link_info = sta.cmd(f"iw dev {sta.name}-wlan0 link").strip()
                raise RuntimeError(
                    f"{sta.name} cannot reach 10.0.0.2 via ping within {timeout_s}s.\n"
                    f"ip addr: {ip_info}\niw link: {link_info}"
                )
            time.sleep(0.25)

    pin_wifi6_bitrates(nodes, cfg)
    for sta in clients:
        sta.cmd("ping -c 15 -i 0.01 -s 512 -W 1 10.0.0.2 >/dev/null 2>&1")


def create_wifi6_network(
    cfg: WiFi6EmulationConfig,
    *,
    trace_file: Path | None = None,
    stats_file: Path | None = None,
) -> Tuple[Mininet_wifi, list]:
    """Build a Mininet-WiFi 802.11ax network for smartphone-like exchanges."""
    cfg.validate()
    GetPowerGivenRange.shadowing_seed = cfg.seed
    per_file = pkg_resources.resource_filename("mn_wifi", "data/signal_table_ieee80211")

    net = Mininet_wifi(
        link=wmediumd,
        wmediumd_mode=interference,
        per_data_file=per_file,
        autoAssociation=(cfg.topology != "softap_p2p"),
    )

    try:
        nodes = []
        for idx, (name, pos) in enumerate(compute_node_positions(cfg), start=1):
            sta = net.addStation(
                name,
                ip=f"10.0.0.{idx}/24",
                position=pos,
                range=cfg.node_range,
                mode=cfg.wifi_mode,
                channel=cfg.channel,
            )
            nodes.append(sta)

        info(f"*** Configuring propagation model (exp={cfg.propagation_exp})\n")
        net.setPropagationModel(
            model="logNormalShadowing",
            exp=cfg.propagation_exp,
            variance=cfg.shadowing_variance,
        )
        with wmediumd_wifi6_env(
            cfg.wifi_mode,
            bw_mhz=cfg.bw_mhz,
            mcs=cfg.mcs,
            trace_file=trace_file,
            stats_file=stats_file,
        ):
            net.configureNodes()

            if cfg.topology == "softap_p2p":
                # sta2 acts as P2P Group Owner / Soft-AP (hostapd with ieee80211ax=1 when supported)
                go_node = next(n for n in nodes if n.name == "sta2")
                go_node.setMasterMode(
                    intf=f"{go_node.name}-wlan0",
                    ssid=cfg.ssid,
                    channel=str(cfg.channel),
                    mode=cfg.wifi_mode,
                )
            else:
                ht_cap = "HT40+" if cfg.bw_mhz >= 40 else ""
                for node in nodes:
                    kwargs = {
                        "cls": adhoc,
                        "intf": f"{node.name}-wlan0",
                        "ssid": cfg.ssid,
                        "mode": cfg.wifi_mode,
                        "channel": cfg.channel,
                    }
                    if ht_cap:
                        kwargs["ht_cap"] = ht_cap
                    net.addLink(node, **kwargs)

            net.build()

        if cfg.topology == "softap_p2p":
            for node in nodes:
                net.wmediumd_workaround(node)
                net.wmediumd_workaround(node, -0.00001)
            go_node = next(n for n in nodes if n.name == "sta2")
            go_node.setIP("10.0.0.2/24", intf=f"{go_node.name}-wlan0")

        if cfg.apply_tc and (cfg.topology == "adhoc_calibrated" or not hostapd_supports_80211ax()):
            params = wifi6_params_from_config(cfg)
            for node in nodes:
                apply_wifi6_tc_calibration(node, params)

        wait_wifi6_ready(net, nodes, cfg)
        return net, nodes
    except Exception:
        net.stop()
        raise

