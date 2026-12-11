#!/usr/bin/env bash
# Install Kea's DHCPv4 server, DHCP-DDNS server and hook libraries from one of
# ISC's Cloudsmith repositories, on Ubuntu or Debian. Run as root.
#
# Usage: install-kea.sh <repository>
#   repository: kea-3-0 (the LTS), kea-3-2 or kea-dev
#
# Does what ISC's setup.deb.sh does, without piping a downloaded script into a
# root shell: add the repository's signing key and its apt source, then install.

set -euo pipefail

repo="${1:?usage: install-kea.sh <repository>}"

# The signing key of each repository, as named in its setup.deb.sh
case "$repo" in
  kea-3-0) key_id="B16C44CD45514C3C" ;;
  kea-3-2) key_id="720DD962343B440F" ;;
  kea-dev) key_id="98CB594EC0EC6D3A" ;;
  *)
    echo "No signing key known for repository '$repo'" >&2
    exit 2
    ;;
esac

base_url="https://dl.cloudsmith.io/public/isc/${repo}"
keyring="/usr/share/keyrings/isc-${repo}-archive-keyring.gpg"

# shellcheck source=/dev/null
. /etc/os-release

apt-get update -q
apt-get install -y -q --no-install-recommends \
  ca-certificates \
  curl \
  gnupg

curl -1sLf "${base_url}/gpg.${key_id}.key" \
  | gpg --dearmor \
  > "$keyring"
chmod 644 "$keyring"

echo "deb [signed-by=${keyring}] ${base_url}/deb/${ID} ${VERSION_CODENAME} main" \
  > "/etc/apt/sources.list.d/isc-${repo}.list"

apt-get update -q
apt-get install -y -q --no-install-recommends \
  isc-kea-dhcp4 \
  isc-kea-dhcp-ddns \
  isc-kea-hooks

kea-dhcp4 -v
