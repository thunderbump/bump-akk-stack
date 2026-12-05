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
(`--relog` for changes that touch logging back in). It starts a sealed hold,
plays a scripted stock RoF2 session against it and compares the transcript with
native; see `tools/qeynos2-journey/README.md`. Two headless checks stay optional,
only for changes that touch them: `run --variant routine` (saving across a
server restart) and `compare` (the byte-level native comparison). The other
headless variants (kill-respawn, ctl-wait, ctl, ctl-short, login-failure) are
retired as checks. The headless client stays only for the native hold's
character seed and those two optional checks.
Never modify `/home/bump/Projects/eqclient/Everquest-RoF2`; the client copy,
prefix and run artifacts stay under `~/.local/state/eqemu-rust-journey/`.

Build candidate native binaries with the stock-run journey's pinned native release
recipe and builder image. The release manifest at
`~/.local/share/eqemu-login/records/release-manifest.json` records the build
location (`bump-ai bounded Docker builder`) and image ID
(`sha256:dc2003a3fb395b63706f6dd975cb29e94c18fccf04784b4c47dab00d913f1894`).
Record the binary hashes in `fixture.NATIVE_RELEASES` on the PR branch that
moves the pin. From that branch, use `scripts/qeynos2-journey prepare-native`
to assemble the bundle for `run --native` and `stock-run --native`. Review
the pin and proof runs together in that PR.
