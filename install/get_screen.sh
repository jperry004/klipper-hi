#!/bin/sh
# Downloads HelixScreen for the Hi, for make_installer.py. Runs on a PC:
#   sh install/get_screen.sh helix.tar.gz
# Source code: https://github.com/jperry004/helixscreen-hi, same tag.
set -eu
TAG=hi-1.2.0-beta.3
SHA=4e1e8b5a91eece75fdf1c3ba04a47896e05d41dd459776b50d7d9a4f8e1ac6ae
curl -fsSL -o "$1" "https://github.com/jperry004/helixscreen-hi/releases/download/$TAG/helixscreen-hi.tar.gz"
echo "$SHA  $1" | sha256sum -c -
