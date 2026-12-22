# Legacy native deployment

Use project:bump-akk-stack. Maintain existing live native containers until central-v2r9. Keep host provisioning and live deployment separate from disposable testing. Preserve installed client and profile selection.

Use disposable rootless Docker for routine validation. Never run candidate binaries or Cargo directly on the host. Routine checks need no privileged source publication or maintenance broker. Report only completed checks.

The VM worker retired in central-6480. The Qeynos2 harness moved to bump-eqemu-rust in central-pwp7. Run and change it there. See tools/qeynos2-journey/README.md on its default branch for runs and native release pins. Server source and Operations documentation have separate owners.
