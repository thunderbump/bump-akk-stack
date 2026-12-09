# Stack validation

Use central Beads at `/home/bump/Projects/beads` with `project:bump-akk-stack`.
Operations documentation and Server source have separate owners.

The VM worker and its validators retired on 2026-12-05 (central-6480).
Their source is in git history at master commit `8381c94`. See
`content/projects/bump-akk-stack/worklog/2026-12-05-vm-worker-retired.md`
on the [Operations site](http://localhost:8081/projects/bump-akk-stack/).

# Qeynos2 checks

The check for a Rust server change is the real stock client (central-3ohd):
`scripts/qeynos2-journey build-server --repo REPO --commit SHA`, then
`scripts/qeynos2-journey stock-run --server BIN --server-revision SHA`
(`--relog` for logging back in, `--restart` for persistence across a server restart).
Add `--zoning` to either flag for the one-client Hills hunt and level-2 re-entry.
Use plain `--clients 2` to check that Clientab and Clientcd both receive Clientab's `/say` in Qeynos2.
Use `--create` alone to create Arelan at character select, enter North Qeynos and camp.
Use `--death` alone to die to the Hills wisp, respawn at bind, then re-enter the Hills to check the player corpse and camp.
Use `--merchant` alone to sell Clientab's seeded sword to Tubal Weaver, buy a Torch and check both inventory and money on relog.
It runs the stock RoF2 client against a sealed hold and compares its transcript with native.
For single-client wire changes, use `scripts/qeynos2-journey compare RUST_STOCK_RUN --references DIR --differences FILE`.
The native hold seeds Clientab and Clientcd with SQL. See `tools/qeynos2-journey/README.md`.
Never modify `/home/bump/Projects/eqclient/Everquest-RoF2`; the client copy,
prefix and run artifacts stay under `~/.local/state/eqemu-rust-journey/`.

Native EQEmu binaries pinned in `fixture.NATIVE_RELEASES` run in the
journey's rootless container (central-92xq): `scripts/qeynos2-journey
prepare-native` assembles a bundle for `run --native` and `stock-run --native`.
A candidate native build uses the same builder image and recipe as the pinned
release: `tools/qeynos2-journey/build-native-release.sh REPO COMMIT OUT`, which
rebuilds bf50825 with only build-timestamp differences and writes the hashes to
`OUT/release-manifest.json`. Its hashes are recorded as the pin in
`fixture.NATIVE_RELEASES` on the PR branch that moves the pin, and it runs in
the journey from that branch. That PR's review covers the pin together with its
proof runs.

# Client core checks

The client core's L0 (central-00d6.2) is checked against the real client's `references-l0`. Run
`scripts/qeynos2-journey core-run --native BUNDLE` (or `--server BIN --server-revision SHA`)
`--build BUILD_DIR --differences FILE`, where build-server built the server and the core's binary from one commit.
The binary's contract and `core-diff` are in
`tools/qeynos2-journey/README.md`. Its runs are queued through the Stack thread that owns the stock environment.

For L1 movement and chat references (central-00d6.4.1), use
`scripts/qeynos2-journey stock-run --native BUNDLE --l1 --raw-datagrams`.
L1 runs alone with one client. Promote passing runs to `stock-client/references-l1/`.
