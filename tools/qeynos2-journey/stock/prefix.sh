#!/bin/sh
# Builds the 64-bit Wine prefix once, inside the stock-client image with no network (stock-prepare).
# /state/game is the prepared client copy; the prefix goes to /state/prefix64.
# Wine's own Direct3D 9 crashes the client at character select, so DXVK replaces it. Wine's d3dx9_30
# fails the client's model setup ("Failed to init HMD"), so Microsoft's, from the client's own redists, replaces it.
set -eu
export WINEPREFIX=/state/prefix64 WINEARCH=win64 HOME=/state/home WINEDEBUG=-all
mkdir -p "$HOME"
wineboot -i; wineserver -w
dxvk-setup install -y
rm -rf /tmp/msdx; cabextract -q -d /tmp/msdx /state/game/redists/DirectX/Apr2006_d3dx9_30_x86.cab
cp /tmp/msdx/d3dx9_30.dll "$WINEPREFIX/drive_c/windows/syswow64/d3dx9_30.dll"
wine reg add 'HKCU\Software\Wine\DllOverrides' /v d3dx9_30 /d native,builtin /f
wineserver -k || true  # `wineserver -w` can hang after a registry edit
sha256sum "$WINEPREFIX/drive_c/windows/syswow64/d3dx9_30.dll"
