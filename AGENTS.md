# Stack validation

Use central Beads at `/home/bump/Projects/beads` with `project:bump-akk-stack`.
Operations documentation and Server source have separate owners.

The VM worker and its validators retired on 2026-12-05 (central-6480).
Their source is in git history at master commit `8381c94`. See
`content/projects/bump-akk-stack/worklog/2026-12-05-vm-worker-retired.md`
on the [Operations site](http://localhost:8081/projects/bump-akk-stack/).

# Qeynos2 journey moved

The stock-client journey harness (`scripts/qeynos2-journey`,
`tools/qeynos2-journey/` and `tests/journey/`) moved to
`thunderbump/bump-eqemu-rust` (PR #129, merge `b5aa2514`, central-pwp7).
The tests now live in `tools/qeynos2-journey/tests/` there. Run and change
it there; its README covers stock-run, core-run and the
native release pins. The last copy here is master commit `020647a`.

This repository is maintenance-only: it keeps the legacy live native
containers running until central-v2r9 retires them.
