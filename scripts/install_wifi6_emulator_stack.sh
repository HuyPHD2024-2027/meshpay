#!/usr/bin/env bash
# Build and install native IEEE 802.11ax hostapd + opt-in 802.11ax HE-SU wmediumd.
# Idempotent: preserves *.orig backups and skips already-applied source patches.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

HOSTAPD_DIR="${HOSTAPD_DIR:-/home/huydq/PHD2024-2027/mininet-wifi/hostap/hostapd}"
WMEDIUMD_DIR="${WMEDIUMD_DIR:-/home/huydq/PHD2024-2027/wmediumd}"
PATCH_FILE="${REPO_ROOT}/scripts/patches/wmediumd_wifi6_ax5.patch"
V1_PATCH_FILE="${REPO_ROOT}/scripts/patches/wmediumd_wifi6_ax5_v1.patch"

HOSTAPD_BIN="/usr/local/bin/hostapd"
WMEDIUMD_BIN="/usr/bin/wmediumd"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: this installer must run as root." >&2
    echo "Run: sudo bash ${0} $*" >&2
    exit 1
fi

if [[ "${1:-}" == "--restore-orig" ]]; then
    echo "Restoring original emulator binaries from *.orig backups..."
    if [[ -f "${HOSTAPD_BIN}.orig" ]]; then
        install -m 0755 "${HOSTAPD_BIN}.orig" "${HOSTAPD_BIN}"
        echo "  Restored ${HOSTAPD_BIN}"
    else
        echo "  Warning: ${HOSTAPD_BIN}.orig not found; skipping."
    fi
    if [[ -f "${WMEDIUMD_BIN}.orig" ]]; then
        install -m 0755 "${WMEDIUMD_BIN}.orig" "${WMEDIUMD_BIN}"
        echo "  Restored ${WMEDIUMD_BIN}"
    else
        echo "  Warning: ${WMEDIUMD_BIN}.orig not found; skipping."
    fi
    exit 0
fi

for required_path in "${HOSTAPD_DIR}/.config" "${WMEDIUMD_DIR}/wmediumd/wmediumd.c" "${PATCH_FILE}"; do
    if [[ ! -e "${required_path}" ]]; then
        echo "Error: missing required path: ${required_path}" >&2
        exit 1
    fi
done

# 1. Preserve original system binaries once
if [[ -f "${HOSTAPD_BIN}" && ! -e "${HOSTAPD_BIN}.orig" ]]; then
    cp -a "${HOSTAPD_BIN}" "${HOSTAPD_BIN}.orig"
    echo "Backed up ${HOSTAPD_BIN} -> ${HOSTAPD_BIN}.orig"
fi
if [[ -f "${WMEDIUMD_BIN}" && ! -e "${WMEDIUMD_BIN}.orig" ]]; then
    cp -a "${WMEDIUMD_BIN}" "${WMEDIUMD_BIN}.orig"
    echo "Backed up ${WMEDIUMD_BIN} -> ${WMEDIUMD_BIN}.orig"
fi

# 2. Ensure hostapd supports CONFIG_IEEE80211AC=y and CONFIG_IEEE80211AX=y
TMP_CONF="$(mktemp /tmp/hostapd_probe_XXXXXX.conf)"
trap 'rm -f "${TMP_CONF}"' EXIT
printf "interface=lo\ndriver=nl80211\nieee80211ac=1\nieee80211ax=1\n" > "${TMP_CONF}"

HOSTAPD_PROBE=""
if [[ -x "${HOSTAPD_BIN}" ]]; then
    HOSTAPD_PROBE="$("${HOSTAPD_BIN}" -dd "${TMP_CONF}" 2>&1 || true)"
fi

if [[ -n "${HOSTAPD_PROBE}" ]] && ! echo "${HOSTAPD_PROBE}" | grep -q "unknown configuration item"; then
    echo "=== ${HOSTAPD_BIN} already supports ieee80211ac=1 and ieee80211ax=1; skipping rebuild ==="
else
    echo "=== Configuring and building hostapd with 802.11ac + 802.11ax ==="
    cd "${HOSTAPD_DIR}"
    if [[ ! -e ".config.orig" ]]; then
        cp -a ".config" ".config.orig"
    fi

    for cfg_sym in CONFIG_IEEE80211AC CONFIG_IEEE80211AX; do
        if grep -q "^#${cfg_sym}=y" ".config"; then
            sed -i "s|^#${cfg_sym}=y|${cfg_sym}=y|" ".config"
        elif ! grep -q "^${cfg_sym}=y" ".config"; then
            echo "${cfg_sym}=y" >> ".config"
        fi
    done

    make clean
    make -j"$(nproc)"
    make install

    PROBE_OUT="$("${HOSTAPD_BIN}" -dd "${TMP_CONF}" 2>&1 || true)"
    if echo "${PROBE_OUT}" | grep -q "unknown configuration item"; then
        echo "Error: ${HOSTAPD_BIN} still reports unknown 11ac/11ax configuration items:" >&2
        echo "${PROBE_OUT}" >&2
        exit 1
    fi
    echo "Verified ${HOSTAPD_BIN} accepts ieee80211ac=1 and ieee80211ax=1."
fi

# 3. Patch, rebuild & install wmediumd (+wifi6-ax5+trace opt-in)
echo "=== Configuring and building wmediumd (+wifi6-ax5+trace opt-in) ==="
PATCHED_NOW=0
if ! patch -d "${WMEDIUMD_DIR}" -R -p1 --dry-run < "${PATCH_FILE}" >/dev/null 2>&1; then
    echo "Applying latest wmediumd Wi-Fi 6 + trace patch..."
    if [[ -d "${WMEDIUMD_DIR}/.git" ]]; then
        git -c safe.directory="${WMEDIUMD_DIR}" -C "${WMEDIUMD_DIR}" checkout -- wmediumd/per.c wmediumd/wmediumd.c wmediumd/wmediumd.h
    elif [[ -f "${V1_PATCH_FILE}" ]] && patch -d "${WMEDIUMD_DIR}" -R -p1 --dry-run < "${V1_PATCH_FILE}" >/dev/null 2>&1; then
        patch -d "${WMEDIUMD_DIR}" -R -p1 < "${V1_PATCH_FILE}"
    fi
    patch -d "${WMEDIUMD_DIR}" -p1 --forward < "${PATCH_FILE}"
    PATCHED_NOW=1
else
    echo "wmediumd source already matches latest scripts/patches/wmediumd_wifi6_ax5.patch; skipping patch."
fi

CURRENT_WMD_VER=""
if [[ -x "${WMEDIUMD_BIN}" ]]; then
    CURRENT_WMD_VER="$("${WMEDIUMD_BIN}" -V 2>&1 || true)"
fi

if [[ "${PATCHED_NOW}" -eq 1 ]] || ! echo "${CURRENT_WMD_VER}" | grep -q "+wifi6-ax5+trace"; then
    make -C "${WMEDIUMD_DIR}/wmediumd" clean
    make -C "${WMEDIUMD_DIR}/wmediumd" -j"$(nproc)"
    install -m 0755 "${WMEDIUMD_DIR}/wmediumd/wmediumd" "${WMEDIUMD_BIN}"
else
    echo "=== ${WMEDIUMD_BIN} already built with +wifi6-ax5+trace; skipping rebuild ==="
fi

WMD_VER="$("${WMEDIUMD_BIN}" -V)"
echo "Installed: ${WMD_VER}"
if ! echo "${WMD_VER}" | grep -q "+wifi6-ax5+trace"; then
    echo "Error: ${WMEDIUMD_BIN} -V missing +wifi6-ax5+trace marker" >&2
    exit 1
fi

echo "=== Wi-Fi 6 (802.11ax) emulator stack installation complete ==="

