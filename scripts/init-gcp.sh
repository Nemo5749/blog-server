#!/usr/bin/env bash
# Run on a Debian/Ubuntu GCP VM: sudo ./scripts/init-gcp.sh [deploy-user]
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run with sudo.' >&2; exit 1; }
source /etc/os-release
case "$ID" in debian|ubuntu) ;; *) echo 'Expected Debian or Ubuntu.' >&2; exit 1 ;; esac
[[ $(dpkg --print-architecture) == amd64 ]] || { echo 'Expected linux/amd64.' >&2; exit 1; }
deploy_user=${1:-${SUDO_USER:-}}
if [[ -n "$deploy_user" ]]; then id "$deploy_user" >/dev/null; fi
exec 9>/run/lock/team-blog-init.lock
flock 9

swap=/swapfile
if [[ ! -e $swap && ! -L $swap ]]; then
    tmp=$(mktemp /.blog-swap.XXXXXX)
    trap 'rm -f -- "$tmp"' EXIT
    chmod 600 "$tmp"
    dd if=/dev/zero of="$tmp" bs=1M count=2048 conv=fsync status=none
    mkswap "$tmp"
    mv -T "$tmp" "$swap"
    trap - EXIT
fi
if [[ ! -f $swap || -L $swap || $(stat -c %s "$swap") != 2147483648 || $(blkid -p -s TYPE -o value "$swap") != swap ]]; then
    echo 'Existing /swapfile is not a 2 GiB swap file. Inspect it before retrying.' >&2
    exit 1
fi
chmod 600 "$swap"
active_swap=$(swapon --noheadings --raw --show=NAME)
if ! grep -Fxq "$swap" <<< "$active_swap"; then swapon "$swap"; fi
if ! awk '$1=="/swapfile" && $3=="swap" {found=1} END {exit !found}' /etc/fstab; then
    printf '%s\n' '/swapfile none swap sw 0 0' >> /etc/fstab
fi

export DEBIAN_FRONTEND=noninteractive
if ! docker compose version >/dev/null 2>&1 || ! command -v dockerd >/dev/null; then
    apt-get update
    apt-get install -y ca-certificates curl
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    cat > /etc/apt/sources.list.d/docker.sources <<SOURCES
Types: deb
URIs: https://download.docker.com/linux/$ID
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
SOURCES
    apt-get update
    apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
systemctl enable --now docker
if [[ -n "$deploy_user" && "$deploy_user" != root ]]; then
    usermod -aG docker "$deploy_user"
    echo "Reconnect as $deploy_user for Docker group membership to take effect."
fi
docker version --format '{{.Server.Version}}'
docker compose version
swapon --show
