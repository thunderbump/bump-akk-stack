# Qeynos2 journey and the stock-client check

`scripts/qeynos2-journey` runs the Rust server (or the pinned native server) for the Qeynos2 fixture in a disposable
rootless container. Its check for Rust changes is `stock-run`: the real stock RoF2 client, scripted, against a
sealed hold, compared with native ([Scripted stock client](#scripted-stock-client-central-35hv)).

## The check for Rust changes

For a bump-eqemu-rust change, build the exact commit, then run the stock client against it (central-3ohd, Brian,
2026-12-03). One round, about 3.2 minutes. It needs a one-time `stock-prepare` and a native reference (see
[Scripted stock client](#scripted-stock-client-central-35hv)). Its status covers the session, the hold, the number of
rounds played (`rounds`), the fight within the cap (`kill_within_cap`) and, with `--relog`, the log-back-in position
(`relog_at_camp_position`). Those gates fail the run. Every other difference from
native it lists does not, so read them (`stock-result.json`, `report.md`):

```sh
scripts/qeynos2-journey build-server --repo /abs/bump-eqemu-rust --commit FULL_SERVER_SHA
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SERVER_SHA  # BIN from build-server's JSON
```

Optional checks, only for changes that touch them (Brian, 2026-12-03):

- `--relog`: logging back in (camp, character select, the saved state on re-entry).
- `run --variant routine`: saving across a server restart (`restart`, then `relog` at the saved pose), on the
  headless client.
- `compare`: the byte-level, per-opcode comparison with native, against bump-eqemu-rust's
  `native-differences.json`, for changes to the wire bytes. It compares routine transcripts (Rust against two native
  ones); see [Native comparison](#native-comparison).

```sh
scripts/qeynos2-journey run --variant routine \
  --server BIN --server-revision FULL_SERVER_SHA \
  --client /abs/eqoxide-headless-eb68b87 --client-revision eb68b874a8cc2eb785511f712b4a572e23616e1c \
  --maps /abs/dir-with-qeynos2.map-and-qeynos2.wtr
```

**Why the real client.** The headless EQOxide journeys kept passing while the real client could not get through
server select, hung entering the world, froze on sit and on camp, and could not return to character select;
bump-eqemu-rust PRs #36-#47 fixed those. The headless client was tuned alongside this server, and the native
comparison only covers what its driver sends. The headless client (eb68b87, never published) is used only for the
native hold's seed login that has native create Clientab (`native.py`, `client0-seed`) and for the two optional
checks above. It is not extended. Adding a server restart and the byte-level comparison to `stock-run`, so the
headless client can go, is central-90mp.

## Retired headless checks

`run --variant kill-respawn|ctl-wait|ctl|ctl-short|login-failure` are retired as checks. They are described below as
they stand until their code is removed (central-amvk). What they covered that `stock-run` does not:

- **kill-respawn:** no swing after the death, the respawn's timing and new ID, and the re-target resuming attack
  (candidates for `stock-run --relog`).
- **ctl-wait, ctl, ctl-short:** mostly the headless client's own `ctl` API (wait limits, exit codes, timing,
  redaction). ctl-wait's one server behaviour `stock-run` does not exercise is auto-attack turned off while the
  target lives (the lease expiring mid-fight).
- **login-failure:** the server refusing a wrong password.

### The retired kill-respawn check could fail

`build-server --patch FILE` applies a diff to the exported source before
building. The patch path and hash are recorded in `build.json`. The unit
tests still run, but their exit is recorded as `test_exit` instead of
withholding the binary. `mutants/no-respawn.patch` stops bump-eqemu-rust
from ever scheduling a respawn (`src/rof2/zone.rs`, line 569 at 4056f6e and
580 at 4070fad and 78f2d45; `git apply` finds it):

```sh
scripts/qeynos2-journey build-server --repo /abs/bump-eqemu-rust \
  --commit 78f2d4505acf54c42fdf421a30b170571e9c3a7a \
  --patch tools/qeynos2-journey/mutants/no-respawn.patch
```

Record (2026-11-30, Stack branch `t3/journey-mutant-pins`). The control
4056f6e built binary `05e6144d…`, the same as 98fc209: 4056f6e changes only
the server README. The mutant built `477fbcce…` (patch `7b710e2f…`), and one
server unit test failed (`test_exit` 101). With client eb68b87:

| Server | Journey | Result | First failed milestone |
| --- | --- | --- | --- |
| mutant | kill-respawn | FAIL | `respawn`: no `npc_respawned` within 13.4 s |
| control | kill-respawn | PASS | |
| control | routine | PASS | |

Runs: mutant `20261130T041657Z-55aa30`; control in the pin table below.

Again on the routine pin a869a55 (2026-11-30, Stack `a84a59b`): the mutant
(`3d4149f0…`) FAILs at `respawn` (`055851Z-9f698b`), and the control
(`07135a76…`) passes routine (`055506Z-6dd70e`) and kill-respawn
(`055545Z-4c6344`). Servers before bump-eqemu-rust PR 22, 4056f6e included,
now fail `stop` (they echo each accepted sample), so the record above is
historical.

### Older client pins (retired headless checks)

The same day, the then-default headless checks against 4056f6e (`05e6144d…`), observer
evidence:

| Client | routine | kill-respawn | First failed milestone |
| --- | --- | --- | --- |
| eb68b87 (routine pin) | PASS `041735Z-309ae1` | PASS `041815Z-ae5ec9` | |
| 74394d3 | PASS `041915Z-6043b3` | PASS `041955Z-afc402` | |
| d034b7e | PASS `042055Z-8108d6` | FAIL `042137Z-f1895d` | `kill`: `GET /v2/player/packets` returns 404 |

What a newer client adds that the journeys needed then: kill-and-respawn
read the client's own packet trace during `kill`, even with observer
evidence, a route d034b7e lacks. From central-yzof.5 no routine or
kill-and-respawn milestone reads it in observer mode, and d034b7e gets past
`kill`. The `respawn` milestone
also needs 74394d3's lease renewal while attack is on (see
[Kill-and-respawn variant](#kill-and-respawn-variant)); d034b7e stops before
it. The routine journey needs nothing newer than d034b7e.

## Run

```sh
scripts/qeynos2-journey run \
  --server BIN --server-revision FULL_SERVER_SHA \
  --client /abs/eqoxide-headless --client-revision FULL_CLIENT_SHA \
  --maps /abs/dir-with-qeynos2.map-and-qeynos2.wtr
```

The script hashes every input and records those hashes. The server, client
and ctl binaries are kept once in `inputs-store/<sha256>` beside the runs
folder and hardlinked into each run's `inputs/` (a plain copy on another
filesystem); maps and the harness are copied. `scripts/qeynos2-journey
dedupe-inputs --report FILE` is the one-off pass that hardlinked existing
runs' byte-identical inputs to the store (central-3mbr). It never
compares against a hard-coded binary hash. `--server-revision` and
`--client-revision` are labels only. The script does not check that a binary
was built from the named revision. Use `build-server` to produce a binary
together with its commit receipt. `--label` adds free text. `--output-root`
chooses the parent of the run directory and must be outside this source tree.
Maps must match the pinned fixture hashes in `fixture.py` unless
`--allow-unpinned-maps` is given.

### Servers

The routine Rust server is bump-eqemu-rust main
`27e1fe2ad1126808b8a0a928fdb36fe09bf1b0bc`, after PR 37 (binary
`69d2aefb26cdd1004fe6f4cd5f49fe9c3f81ee9c7d38bbf3abbec7a8c026b182` from
`build-server`). Like native, its zone closes the session right after
`OP_Logout`, so the client records `server_disconnect` at camp and relog.
Servers before PR 37 report `camp_timer_completed_logout_sent` and now fail
`camp`. The previous pin is PR 30's merge `78f2d45` (binary `6c95f538…`).
Like native, both send no self
echo for an accepted sample and no `OP_TargetCommand`, send a respawn on
`0x5089`, name NPCs uniquely, lift the player's own zone-entry spawn 0.75
in z, and call their world `Native Qeynos2` (`fixture.WORLD_NAME`, shared
with the native fixture). Servers before PR 30 advertise `Rust Qeynos2` and
no longer match. The earlier pin 4070fad (PR 28, binary `6f26f9ed…`) has
the same wire with the old world name. Servers before PR 28, a869a55 (binary
`07135a76…`) included, send the unlifted spawn and now fail `entry`. Older
pins in `fixture.SERVER_REVISIONS` (98fc209, f44aee1, b395aee) are kept as
history; they echo accepted samples and now fail `stop`. `result.json`
records `server_pin` (with `binary_matches`).

The Rust server no longer limits movement to an area: from bump-eqemu-rust
PR 33 (central-ly44.3) it commits x, y and z as the client sends them, on
its 1/8 grid with no floor snap. It still rejects non-finite, too-fast and
mid-camp samples. The journeys do not depend on an area.

### Clients

Routine runs use headless EQOxide `eb68b874a8cc2eb785511f712b4a572e23616e1c`,
binary SHA-256 `76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8`,
with `eqoxide-headless-ctl` SHA-256
`6394bc0b51943b5a8785d219e2c31c98089ceb7bb8da263d64f64f7835060c29` (the
`ctl` variants). It is the first client with `POST /v2/player/wait` and a
working `ctl wait` (`wait_route: true`; the `ctl-wait` variant and
`--parked-waits`). 4e01bd7 (binary `453b5413…`) was the first with
`eqoxide-headless-ctl`, and fb883ca (binary `e95528a7…`) the first with
`goto`, `face` and `jump`.
This client implements the launcher contract below
(`launcher_contract: true`) and confirms an attack-on by its first
attributed swing (`attack_confirmation: true`; the kill-and-respawn
`attack_receipt` milestone asserts it on request only). The previous routine client is
`4e01bd7345576ef511e86f928a5015eeed828653` (also both, with its own pinned
`eqoxide-headless-ctl`, no `wait_route`); fb883ca and ca15a39 (binary
`d9ac239ec71e5d08cc611d51ff249e1b3d85963714af5934b3483b59c67551bc`, both) are
historical. a297c1a (binary
`a946b53487819d8f84c87dbec09d642850fb7e162b492f6c713ce948fc7e159c`, both) and ab56712 (binary
`a58dcdcdec6130e36b19192b745b337fd753ae02fb98eebc5f36e57b9ef9cb6b`, a
launcher-contract client) is now historical. From Stack 6d04423, the kill-and-respawn
variant needs 74394d3 or later, because there a lease renewal while attack
is on sends nothing and needs no target. Until central-3ohd the older client
`d034b7eafae6a0c9cbd4461da6a09a847d61ba4a` (binary
`6271c614d1668d2966f68867e2cdab50df6b94f4c8339a37c1750c564c460505`) also ran
the routine journey for wire or transport changes; that is no longer a check.
`fixture.VALIDATION_CLIENTS` lists both. It also lists the previous routine
client and the historical a297c1a, ab56712, 1097f46 (binary
`ae3b5fbb3abadee6b87f174c05636713ec2641ca3b40a4c1df26aab06554e5fd`, a
launcher-contract client), 74394d3, 64492b6, 9623e8a and fea4596, so that older results still name their role. `identity.client.validation_pin` in `result.json` names the
matching role, or is null for any other client. Any client still runs. The
routine journey keeps the 200 ms move. In the stop-timing probes, a longer
move with client fea4596 stopped past the fixture's accepted strip at
X −934.1 (the strip is X −934 to −924).

The client is frozen at eb68b87 as a test instrument (central-yzof.4), so no
pin move is planned. If one is ever approved, run the routine journey
with `--census` for both the previous and the new routine client, and compare
the `transport-census.json` files. Do not take a "no wire change" claim on
trust. The census compares ACK, keepalive and session datagrams by count only;
it records opcode, first payload byte and length for every client packet.

Server move to f44aee1 (2026-11-29), client fb883ca, Stack a9dcfe6. The
existing journeys were run twice each on f44aee1 and compared with four
b395aee runs of the same journeys. The differences found, all listed:

* **Every server line other than the movement samples is identical** across
  all runs and both servers. That covers entry, target, melee, death,
  respawn, camp, logout and login-failure (22 routine lines, 32
  kill-and-respawn lines, 2 login-failure lines).
* **The movement samples and the pose saved and loaded from them differ by
  run**, in four shapes. In one, `moved` and `stopped` share sequence 0 at
  −931.25. In another they share sequence 0 at −931.875. In the other two,
  `stopped` is on sequence 1: once after `moved` 0 at −931.875, and once
  after `moved` 0 at −931.25 and `moved` 1 at −931.875. Each shape occurs on
  both servers, and two b395aee runs of the same journey differ from each
  other. This is the move's timer-driven variation, not a server change.
* **A rule change no journey reaches**, from the source: b395aee logs
  `stopped` for a zero-planar-delta sample while moving even with an
  animation or vertical delta. f44aee1 also requires zero vertical delta and
  animation 0, and a grounded z.

Runs: f44aee1 `20261129T170855Z-c0877b`, `…171211Z-4c2a6b` (observer
routine), `…170934Z-b3d806`, `…171249Z-980772` (observer kill-respawn),
`…171034Z-933b19`, `…171349Z-d7b575` (client-api routine),
`…171112Z-beece0`, `…171427Z-fc506b` (client-api kill-respawn) and
`…171526Z-392b7d` (login-failure). b395aee `…171528Z-a7db21`,
`…165743Z-54bd63`, `…171606Z-8a99b8`, `…165821Z-cc7ec5`, `…171706Z-d35ac3`,
`…165921Z-7dedff`, `…171744Z-fb5855`, `…165959Z-217105` and
`…170058Z-eecd32`.

Census record at the eb68b87 pin (2026-11-29), against Rust 98fc209
(`box-corrected`), with `run --census` from Stack c2d8454. The candidate was
run with `--launcher-contract required --attack-confirmation required`
before its pin. The differences found, all listed:

* **Client reliable packets: identical to 4e01bd7** in both journeys
  (sequence, opcode, first byte, length: 20 routine, 24 kill-respawn).
* **Unreliable: one update fewer in each journey** (routine 26 vs 27,
  kill-respawn 42 vs 43; server ACKs and packets one fewer to match).
  eb68b87 sent `[rest]` alone and 4e01bd7 `[moving, rest]`. In routine the
  server logged `moved` and `stopped` at −931.25 (sequence 0), against
  −931.875 (sequence 1). In kill-respawn both logged −931.875, stopping on
  sequence 0 against 1. This is the move's known timer-driven variation in
  when the moving update is sent. The stop-probe runs below sent both forms.
* No server retransmissions in any of the four runs.
* **Stop flush, re-measured** because state and events became shared
  handles on the host's publish path: in six client-api routine runs
  (`20261129T215124Z-fc7d32`, `…215203Z-7f0235`, `…215243Z-629bbd`,
  `…215322Z-8e7ab6`, `…215401Z-866ccb`, `…215440Z-808e84`) the rest went
  out 19–48 ms after the 200 ms move lease ended (accepted + 200 ms, client
  clock), 6/6 within 280 ms. The earlier figure was 12–42 ms. Four runs sent
  `[rest]` and two `[moving, rest]`. The server's stop preceded the stop
  command in all six.

| Run | eb68b87 | 4e01bd7 |
| --- | --- | --- |
| Census, routine | `20261129T214805Z-793810` | `…214845Z-d353fb` |
| Census, kill-respawn | `…214923Z-eedc0f` | `…215024Z-8809b2` |

Qualification on merged c2d8454:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T214119Z-685354` |
| Observer, kill-respawn | `…214158Z-b656d7` |
| Client-api, routine | `…214258Z-bfb74a` |
| Client-api, kill-respawn | `…214338Z-1150c3` |
| Login-failure | `…215531Z-1e48c8` |
| Motion, observer | `…214441Z-875174` |
| Motion, client-api | `…214624Z-d7b134` |

Census record at the 4e01bd7 pin (2026-11-29), against Rust 98fc209, with
`run --census` from Stack 0d705ee:

* **Kill-and-respawn:** identical to fb883ca in every client packet field,
  datagram count and server line (24 reliable, 42 unreliable).
* **Routine:** reliable packets identical (20). Unreliable 26 against 27, and
  server packets 12 against 13: one stop sample fewer. The move's send
  reasons were `[rest]` alone against `[moving, rest]`, the known variation.
* No server retransmissions. All five journeys and the corrected motion
  variant (both modes) passed on 0d705ee.

Runs:

| Run | 4e01bd7 | fb883ca |
| --- | --- | --- |
| Census, routine | `20261129T191454Z-c54261` | `…191532Z-87dbdc` |
| Census, kill-respawn | `…191611Z-842fe1` | `…191711Z-14ba47` |

Qualification runs (4e01bd7): `…190812Z-4ec048`, `…190851Z-a4eee2`,
`…190951Z-3db76c`, `…191029Z-6e77cf`, `…191127Z-ffe3f9`, and motion
`…191130Z-eaabbd`, `…191313Z-61e683`.

Census record at the fb883ca pin (2026-11-29), against Rust b395aee, with
`run --census` from Stack d09feeb. The candidate was run with
`--launcher-contract required --attack-confirmation required` before its
pin. The differences found, all listed:

* **Kill-and-respawn: identical to ca15a39** in every client packet field,
  datagram count and server line (24 reliable, 42 unreliable).
* **Routine:** client packet metadata and every datagram count are
  identical (20 reliable, 27 unreliable), and both clients sent
  `[moving, rest]`. The server's samples differ. fb883ca's moving update
  already carried X −931.875, so the server logged `moved` (sequence 0) and
  `stopped` (sequence 1) at −931.875. ca15a39's carried −931.25, so the
  server logged `moved` at −931.25, then `moved` and `stopped` at −931.875
  (sequence 1). The same reasons with a different first-sample position is
  the move's timer-driven variation in when the moving update is sent.
* No server retransmissions. `transactions_blocked_until_relog` false and
  `transactions_blocked_by` null at both session ends in all four runs.
* **Stop flush, re-measured** after the unreviewed round-3 commit: in six
  client-api routine runs (`20261129T162956Z-5ede63`, `…163034Z-382a7d`,
  `…163112Z-030319`, `…163150Z-8ca073`, `…163228Z-62442c`,
  `…163307Z-db6330`), the rest went out 12–42 ms after the 200 ms move lease
  ended (accepted + 200 ms, client clock), 6/6 within 280 ms. Three runs
  sent `[moving, rest]` and three `[rest]` alone. The server's stop preceded
  the stop command in all six. The journeys never left the ground, and no
  airborne behaviour appeared in them.

| Run | fb883ca | ca15a39 |
| --- | --- | --- |
| Census, routine | `20261129T162640Z-1f7697` | `…162718Z-77b8ff` |
| Census, kill-respawn | `…162756Z-c0c60a` | `…162856Z-ce0db0` |

Qualification on merged d09feeb:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T162323Z-9b8df0` |
| Observer, kill-respawn | `…162402Z-ba0209` |
| Client-api, routine | `…162501Z-93f8e9` |
| Client-api, kill-respawn | `…162538Z-1dd0fe` |
| Login-failure | `…162637Z-db41cf` |

Census record at the ca15a39 pin (2026-11-29), against Rust b395aee, with
`run --census` from Stack ba3f8c3. The candidate was run with
`--launcher-contract required --attack-confirmation required` before its
pin. The differences found, all listed:

* **Reliable packets identical** to a297c1a in both journeys (20 and 24).
* **Routine:** the census's client packet metadata (order, opcode, first
  payload byte and length) is identical, 26 unreliable in both, and every
  datagram count matches. Both
  clients sent the move's update as `[rest]` alone. The server's stop
  position still differs: X −931.875 for ca15a39 against −931.25 for
  a297c1a (both one sample, sequence 0). With identical send reasons, the
  move-to-rest reasons alone do not explain this one.
* **Kill-and-respawn:** 42 unreliable against 43. The server sent 25
  `packet` datagrams against 26 (8 fragments in each), and the client sent
  33 ACKs against 34. The
  reasons were `[rest]` alone against `[moving, rest]`, the known one-sample
  variation.
* There are no server retransmissions.
* **Admission:** every command in every run was admitted (202) by both
  clients. That covers the move, stop, targets, attacks, renewals, the
  dead-ID probe and the camp. No command's admission changed. The journey
  never relied on a 409: the lease keeper's lock only serializes commands.
* The census runs predate the session-end transaction check, so they do
  not record it. The branch runs below, all with ca15a39, do. In each,
  `transactions_blocked_until_relog` was false and `transactions_blocked_by`
  present and null at both session ends. a297c1a, which has no
  `transactions_blocked_by`, was not run with the check.

Runs:

| Run | ca15a39 | a297c1a |
| --- | --- | --- |
| Census, routine | `20261129T045056Z-cdd147` | `…045134Z-087faa` |
| Census, kill-respawn | `…045213Z-78ce14` | `…045312Z-b5c46f` |

With the session-end check, on Stack de8eca7 (client pinned, so both
contracts are required), all five journeys passed:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T050154Z-969333` |
| Observer, kill-respawn | `…050232Z-ae33d3` |
| Client-api, routine | `…050332Z-6d6550` |
| Client-api, kill-respawn | `…050410Z-08bada` |
| Login-failure | `…050509Z-74f295` |

The four gameplay runs record the flag false and `transactions_blocked_by`
null before camp, during camp and before the relog's logout.

Qualification on merged ba3f8c3:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T044733Z-2e143c` |
| Observer, kill-respawn | `…044811Z-1f3562` |
| Client-api, routine | `…044910Z-d1858e` |
| Client-api, kill-respawn | `…044948Z-db4a47` |
| Login-failure | `…045048Z-436935` |

Census record at the a297c1a pin (2026-11-29), against Rust b395aee, with
`run --census` from Stack def99c0. The candidate was run with
`--launcher-contract required` before its pin. The differences found, all
listed:

* **Kill-and-respawn: identical to ab56712** in every client packet field and
  every datagram count. That covers 24 reliable and 43 unreliable packets,
  and the server's first-seen trace lines.
* **Routine: reliable packets identical** (20). The unreliable count differs by
  one sample at the stop. a297c1a sent 27 `OP_ClientUpdate`, where ab56712
  sent 26. The server sent 13 reliable packets against 12, and logged two
  samples (`moved` sequence 0, `stopped` sequence 1, stop X −931.875)
  against one (sequence 0 for both, X −931.25). The client sent 21 ACKs
  against 20. The move's send `reason` was `[moving, rest]` for a297c1a and
  `[rest]` alone for ab56712. a297c1a itself gave `[rest]` alone in
  client-api routine run `20261129T012841Z-d024fd`. There are no server
  retransmissions.
* **Camp with attack on** is unchanged: `OP_Camp`, the sitting
  `OP_SpawnAppearance`, then one `OP_AutoAttack 0`. The client documents
  this order, and it is still not the off-before-camp order coordination
  asked for.
* **Attack receipt (new, kill-and-respawn, Stack 3e87f3e, runs
  `20261129T013722Z-8eaf26` observer and `…013822Z-ad6d8c` client-api).** The
  re-arm's receipt ended `confirmed`, with `ack_to_swing_ms` 3646 (observer)
  and 3643 (client-api),
  `loss_since_on {0, 0}`, and `target_command` `journey-target-1`. The first
  swing after the on, about 156 ms later, was passed over. The second swing
  confirmed the receipt about 262 ms after it arrived, which matches the 250
  ms riposte hold. In the observer that swing was wire sequence 14, server
  hit 3 on incarnation 1, 3.655 s after the on was sent. The routine
  `journey-attack-1` ends `unknown` / `superseded_by_safety_command`: its
  only swing came about 160 ms after the on, before its off. Both targets
  end `unknown` / `no_server_receipt_in_protocol`. After the respawn the
  re-arm's receipt is unchanged, still confirmed against incarnation 1. The
  resumed `OP_Damage` on incarnation 2 is untagged (`command_id` null).
  Renewals k2–k4 were accepted before the re-arm's confirmation time. On
  Stack f141624 (runs `20261129T015620Z-1e2f21` observer and
  `…015720Z-ab030f` client-api) the sampled states were `accepted`, `sent`,
  `confirmed`, and k2–k4 were sent while the re-arm read `sent`. The
  observer put the server's ACK of the on 1.1 ms after its send and the
  swing 3651.7 ms after that ACK, against the client's 3647 ms. The
  observer measured about 5 ms more than the client in every observer run
  (3652.3 vs 3647 in `…015442Z-b628bf`). The earlier swing was 151 ms
  after the ACK. On the reviewed Stack 57cd5db all five journeys passed
  with the client pinned, so attack confirmation was required:
  * observer routine `20261129T020429Z-47e7da`;
  * observer kill-respawn `…020507Z-c5580d`;
  * client-api routine `…020607Z-b40387`;
  * client-api kill-respawn `…020645Z-e6765c`;
  * login-failure `…020809Z-93ed59`.

  In the two kill-respawn runs the implied send-to-ACK was 12 and 11 ms,
  and the receipt confirmed 272 and 262 ms after its swing. The observer
  saw the ACK 1.5 ms after the send, and the swing 3652.0 ms after the ACK
  against the claim of 3646. The claim was understated by 6 ms.

Census runs: `20261129T013043Z-9e756b` (a297c1a routine),
`…013121Z-bb4f8d` (ab56712 routine), `…013200Z-2f46d9` (a297c1a
kill-respawn) and `…013259Z-7b8464` (ab56712 kill-respawn).

Census record at the ab56712 pin (2026-11-28), against Rust b395aee, with
`run --census` from Stack b651d0f. The candidate was run with
`--launcher-contract required` before its pin:

* **Identical in every client packet field and every datagram count** to
  1097f46, in both journeys. Reliable packets match in order, opcode, first
  payload byte and length (20 and 24). Unreliable packets match in order,
  opcode, first byte and length (27 and 42). There are no server
  retransmissions. The login-failure variant passed with exit 4
  (`20261128T231102Z-0dd006`).
* **Finding, unchanged from 1097f46:** at camp with attack on, the one
  `OP_AutoAttack 0` comes after `OP_Camp` (`0x28ec`) and
  `OP_SpawnAppearance` (`0x0971`), not before. There is exactly one off.
* After each session's `OP_Logout` (`0x4ac6`) the client sends nothing: no
  reliable or unreliable datagram, and nothing between session 1's logout
  and session 2's zone entry.
* Lease-renewal receipts settled to `applied_local` in 1–20 ms. A target for
  the dead ID settled to `refused` with reason `entity_not_received`.
* Census runs: `20261128T231104Z-537364` (ab56712 routine),
  `…231142Z-f0c550` (1097f46 routine), `…231220Z-bc7ef1` (ab56712
  kill-respawn) and `…231319Z-fb6d90` (1097f46 kill-respawn).

Census record at the 1097f46 pin (2026-11-28), against Rust b395aee, with
`run --census` from this harness (Stack ece5691). The comparison covers the
normal journeys only, not loss paths such as link silence:

* **Identical in every client packet field and every datagram count.**
  Reliable packets are identical in order, opcode, first payload byte and
  length (20 routine, 24 kill-and-respawn). Unreliable packets are identical
  in order, opcode, first payload byte and length (26 and 43 46-byte
  `OP_ClientUpdate`). For `OP_ClientUpdate` the first byte is the low byte
  of the client's own update sequence, which ran 0, 1, 2, … in both. Every
  datagram count matched, and there were no server retransmissions. Capture
  timestamps and zone ports differ per run, as always.
* **Kill-and-respawn: the stop position differed.** The server's `moved` and
  `stopped` lines were at X −931.25 (1097f46) against −931.875 (74394d3),
  with no count change. This is the move-to-rest variation described below.
  The routine pair's server lines matched.
* `OP_AutoAttack` in kill-and-respawn, which now camps with attack on: on,
  off (routine hit), on (re-arm), and off at the camp, tagged
  `journey-camp-1`, in both clients.
* Runs: `20261128T223927Z-55b434` (1097f46 routine), `…224006Z-7594d4`
  (74394d3 routine), `…224044Z-2c7f09` (1097f46 kill-respawn) and
  `…224145Z-22a205` (74394d3 kill-respawn).
* An earlier pair on the previous harness (Stack 1f7e7e2: `…222001Z-502a74`,
  `…222040Z-cce9a5`, `…222118Z-5cb1d7` and `…222216Z-738c4f`) had identical
  reliable sequences. Its routine runs differed by one sample at the stop:
  27 vs 26 updates, 13 vs 12 server packets, 21 vs 20 client ACKs, and stop
  X −931.875 vs −931.25. That is the move-to-rest variation described
  below.

Census record at the 74394d3 pin, against 64492b6. The only reliable
difference: 64492b6 sent an `OP_AutoAttack` (first byte 1, 4 bytes) on
every attack-lease renewal, nine per kill run, and 74394d3 sends none. That
leaves exactly one on per off-to-on transition. The routine journey showed a
one-sample stop difference (26 vs 27 updates, 12 vs 13 server packets, 20 vs
21 client ACKs). Server-to-client ACKs were 24 vs 33 in kill-and-respawn.
Runs: `20261128T213720Z-df7e89`, `…213759Z-f32fe1`, `…213837Z-28f39b` and
`…213937Z-5ed491`.

The routine one-sample difference matches the move-to-rest variation the
client's own send `reason` (bump-eqoxide PR 8) shows with 74394d3. Across 18
74394d3 runs the move command produced `[moving, rest]` 9 times (two or
three server samples) and `[rest]` alone 9 times (one sample logged `moved`
and `stopped`). Examples: `20261128T214219Z-796b96` and `…214257Z-1078ac`
(`[rest]`), and `…214335Z-376516` and `…220230Z-74f412`
(`[moving, rest]`). Camp with attack on is asserted by the kill-and-respawn
variant from this pin on.

Earlier pin censuses:

* 64492b6 removed the attack-offs that 9623e8a sent after each zone entry
  (three) and at camp with attack off. Runs: `20261128T044933Z-2225fa`,
  `…045011Z-4debb1`, `…045050Z-21c252` and `…045151Z-a5885a`.
* 9623e8a had added a third zone-entry attack-off to fea4596's two. That
  census used the pre-check-in probe at
  `~/.local/state/eqemu-rust-journey/probes/transport-census-v3/`, runs
  `20261128T023827Z-122427` (fea4596 routine), `…023906Z-c4dfaf` (9623e8a
  routine), `…023944Z-1c44cc` (fea4596 kill-respawn) and `…024045Z-a72a25`
  (9623e8a kill-respawn).

One-time preparation loads the runtime image into the harness data root:

```sh
scripts/qeynos2-journey prepare-image \
  --archive ~/.local/state/eqemu-map-translation/pr118-beb1068-20261121-v1/runtime-legacy-layout-v1.tar
```

To build one exact server commit offline and run its tests in the same image:

```sh
scripts/qeynos2-journey build-server --repo /abs/bump-eqemu-rust --commit FULL_SHA
```

This writes `build.json` with the commit, tree, source archive hash, test
summaries and binary hash, plus the binary itself, under
`~/.local/state/eqemu-rust-journey/builds/`.

## Native baseline

The pinned native server is the reference for the Rust port (central-yzof).
Reviewed, pinned, non-candidate native binaries may run in this container.
Candidate native builds run only in the disposable worker.

```sh
scripts/qeynos2-journey prepare-native \
  --bin ~/.local/share/eqemu-login/releases/bf50825/bin \
  --source-repo /abs/bump-EQEmu --source-commit bf50825db4d61a7b45026f5335975316615454f2 \
  --db ~/.local/share/eqemu-upstream/private/production-source.sql.gz \
  --quests ~/.local/share/eqemu-upstream/state/server/quests \
  --perl-image sha256:567ab88c5e9fb6632b0b3d8fd94d71083deb72aa1d7896af510d48ff256e2090 \
  --output ~/.local/state/runs/bump-akk-stack/<run>/bundle-bf50825
scripts/qeynos2-journey run --native BUNDLE --variant routine \
  --client /abs/eqoxide-headless-eb68b87 --client-revision eb68b874… --maps /abs/maps
```

For the optional `compare`, prepare the bundle once, run
`run --native BUNDLE --variant routine` twice (two native routine runs), and
then run the Rust routine run.

`prepare-native` copies `loginserver`, `world`, `zone` and `shared_memory`
and the source's RoF2 and login opcode files and login schema at the named
commit. It also copies the database dump and the quest tree. The zone refuses
to start without the quest plugins (`zone/main.cpp`
`CheckForCompatibleQuestPlugins`). The zone links Perl from
`/opt/eqemu-perl`, so the bundle also takes that directory from the
binaries' runtime image, the only use of the system Docker daemon. It writes
`manifest.json` with every file's hash. `run --native` copies the bundle and
refuses it unless every file matches the manifest and the four binaries
match the release pinned in `fixture.NATIVE_RELEASES`. It mounts the
bundle's Perl at `/opt/eqemu-perl` and records `identity.native`. A run
whose transcript is incomplete (capture budget, decode or save error) fails
its `guest_verdict`. bf50825 is
bump-EQEmu master as released for the login service. Its four binaries match
that release's manifest. The dump is the eqemu-upstream production export at
schema 9328/9055/0, which matches bf50825's `common/version.h`. It holds
player data, so it stays private: the guest imports it into a fresh MariaDB
under `output/native/db` and deletes that directory when the run ends. The
host then deletes the run's copy of the bundle (`inputs/native`) and, in
case the guest was killed, the imported database (`artifacts.native_private_removed`).
A transcript with undecoded datagrams also fails `guest_verdict`, except
in a `hold` run. The
public PEQ seed used on 2026-11-24 is no longer on disk.

`native.py` starts MariaDB, imports the dump, then runs loginserver, world
and a static Qeynos2 zone on ports 5999, 9000 and 7001. The client creates a
human monk on its first login. Content-only fixture rules:

* Qeynos2 keeps only spawns 10863 (the journey's rat) and 10865.
* A human monk created for zone 2 starts at the Rust seed pose (`start_zones`).
* The rat (NPC type 2011) has `mindmg` and `maxdmg` 1. On the wire it hits for
  0-2 (runs `050236Z-3e1af3`, `050410Z-3ecff5`). Native NPCs fight back. In run `20261130T044525Z-c96b1a` the rat hit for 7 and killed
  the level 1 monk during the camp. The rat still swings, so its combat stays
  in the transcript. This is a fixture rule on both servers: the Rust server
  adopts the same 1/1 rat with native's combat (bump-eqemu-rust
  central-yzof.13/.14). Before that its NPCs never attacked.
* The rat cannot flee (ability 21). Native NPCs flee when hurt. In run
  `051727Z-e4c0c6` the rat fled at 9% and the client could not reach it. The
  Rust rat never flees, so this is a fixture rule on both servers too.
* kill-respawn sets spawn 10863's respawn time to 10 s with no variance.

Native has no typed trace, so its milestones check outcomes only
(`fixture.NATIVE_VARIANTS`):

| Milestone | Passes when |
| --- | --- |
| `server_start` | The dump imports at the expected schema. World connects to loginserver and the zone to world. |
| `entry` | The client is Ready in Qeynos2 with the pinned geometry, spawned at the seed XY. |
| `move`, `stop` | The client's update is on the wire, and it rests west of the seed. |
| `target` | The client's target is the fixture rat. |
| `hit` | A player `OP_Damage` on the rat is on the wire. A miss (damage 0) counts. |
| `kill` | Attack is renewed every 2 s until `OP_Death` for the rat, within 120 s. |
| `respawn` | A spawn packet for an `a_large_rat` arrives 5-30 s after the death. Native sends it as `0x5089`, the Rust server as `OP_NewSpawn` `0x6097`. |
| `camp` | The client exits 0 with `camped`. Native closes the session when the camp completes, so `observed` is `server_disconnect`. |
| `restart` | Zone and world stop and start again. |
| `relog` | The client is Ready within 0.5 units of its camp position. SIGTERM ends it with `signal_logout`, `observed` `server_disconnect`, because native closes the session on `OP_Logout`. |

### Stock client hold (central-9lwd, central-ojv4.3)

```sh
docker stop eqemu-login-loginserver-1 eqemu-upstream-eqemu-server-1  # they hold 5999 and 9000 on that address
scripts/qeynos2-journey run --native BUNDLE --variant hold \
  --stock-client /home/bump/Projects/eqclient/Everquest-RoF2 \
  --client /abs/eqoxide-headless-eb68b87 --client-revision eb68b874… --maps /abs/maps
# when output/progress.json shows hold running, play; then:
touch RUN_DIR/output/hold-stop
# The Rust server instead: --server BIN --server-revision FULL_SHA in place of --native BUNDLE.
docker start eqemu-login-loginserver-1 eqemu-upstream-eqemu-server-1
```

`hold` captures one hand-played stock RoF2 session against the same pinned
bundle and fixture, or against a Rust server build. The headless client only seeds the character
(`Clientab`) on account `stockcap`, whose throwaway password the host writes
to `inputs/hold.json` and deletes after the run. Native gives clients the
address `fixture.HOLD_ADDRESS` (192.168.1.230, the one Brian approved) for
world and zone, so the login server's local-address
choice and the zone's IP-keyed auth both see one address.

The Rust server seeds `Clientab` itself and logs in the hold account from
its credentials file. The guest sets `BUMP_EQEMU_RUST_PUBLIC_HOST` to that
address for the server only. The Rust server then advertises the address
and binds 5999, 9000 and 7001 on 127.0.0.1 (bump-eqemu-rust central-ojv4.4).
Its endpoints line must report exactly those ports. A Rust hold needs
`--server-revision`, which the manifest names.

This is the one run with a network. The daemon runs without RootlessKit's
`--detach-netns`, so the container's `--network host` is RootlessKit's
private namespace (loopback and a slirp4netns tap), not the host's. The host
adds UDP 5999, 9000 and 7001 on that address only, through
RootlessKit's API (`environment.daemon.published`). The builtin port driver
delivers them from 127.0.0.1, so the loopback capture sees them unchanged.
The database and world's TCP link stay on 127.0.0.1 and are not forwarded.
The namespace can still reach out through slirp4netns, as any rootless
container network can.

The guest waits up to 45 minutes for `output/hold-stop`, with a 400,000
datagram capture budget. Undecoded datagrams stay in the transcript as
findings, with their bytes, and do not fail the run. Each row names its
`client` port: the seed client's sessions outlive the seed, so their late
traffic is in the transcript too. Their session request was not captured,
so their rows (`crc` null) are not decoded reliably and are not the stock
client's. `manifest.json` beside `result.json`
names the stock client's `eqgame.exe`, `eqmain.dll` and `EQGraphicsDX9.dll`
hashes (`--stock-client`, never copied), the native release and dump or the
Rust revision and binary hash, the
published ports, the hold's start and stop, and the Stack commit.

#### Sealed hold

`--sealed` keeps the same hold, native or Rust, with no network: the
container runs with `--network none`, nothing is published, and the server
gives clients 127.0.0.1 for world and zone (the Rust server through
`BUMP_EQEMU_RUST_PUBLIC_HOST=127.0.0.1`, on native's ports) (`manifest.json` `sealed: true`, `published`
null, `hold.address` 127.0.0.1). The live containers keep 192.168.1.230 and
need no stopping. The ready line adds `docker_host` (the run's rootless
daemon socket), `container` and `join_label`. One extra container joins on
that daemon with `--network container:NAME --label LABEL`. It sees only `lo`
and reaches login on 127.0.0.1:5999, world 9000 and zone 7001 (all UDP).
Whoever runs it touches `output/hold-stop` when done. The run's daemon
lives at most an hour (`RuntimeMaxSec`), and the whole unit, joiner
included, is capped at 4 GB memory and 1024 tasks. Images loaded into the
daemon persist in the harness data root.

`--native-rule Category:Name=value` (repeatable, native only, test use)
overrides one `rule_values` row after the import and fails unless every
ruleset then holds that value. `result.json` and the manifest record the
overrides (`native_rules`). Camp diagnostic A used
`Network:CompressZoneStream=false`.

Every hold manifest copies `fixture.HOLD_FIXTURE`: the two rats' names,
entities and spawn points, and that no NPC paths while idle or flees on
either server (a native rat still settles to the ground and turns to face
its attacker), and that both rats respawn after 10 s. The respawn is set by the harness
(central-expg): native's content SQL gives spawns 10863 and 10865 a 10 s respawn in a hold, and a Rust hold runs
`qeynos2-hunting-fast`, whose rats respawn after 10 s, so the stock client's second round has a live rat.
The harness sets neither of the others. The pinned dump's rats have no path grid or roam
box, native's content SQL gives the rat type FleeingImmunity, and the Rust
server's NPCs never path or flee.

### Scripted stock client (central-35hv)

`stock-run` is the stock RoF2 client in one command. It does four things:
1. starts a sealed hold, native or a Rust build;
2. joins one client container to the hold's namespace;
3. plays a fixed session: log in, sit, stand, run, walk, click a_large_rat001, `/attack on`, kill, camp, back to
   character select, then leave for server select. With `--relog` it first plays a second round, the log-back-in
   path (central-expg, Brian's session G): Enter World again at the camp position, target the respawned rat001
   with F8 (nearest NPC, which sends `OP_TargetMouse` as a click does), kill it, camp again;
4. compares the transcript with native.

The session was handed off by the stock-client automation thread (Brian approved, 2026-12-02).

```sh
# once: the image (system daemon, needs the network), then into the journey daemon
docker build -t eqemu-stock-client:1 tools/qeynos2-journey/stock
docker save -o /private/eqemu-stock-client-1.tar eqemu-stock-client:1
scripts/qeynos2-journey prepare-image --archive /private/eqemu-stock-client-1.tar --image eqemu-stock-client:1
# once, and again on a copy prepared without the flag (before central-igif): the client copy and Wine prefix,
# under STATE_ROOT/stock-client/
scripts/qeynos2-journey stock-prepare --opcodes /abs/bump-EQEmu/utils/patches/patch_RoF2.conf
# each run, Rust (build-server's binary) or native (--native BUNDLE in place of --server/--server-revision)
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA
```

`--client`, `--client-revision` and `--maps` default to the fixture's pinned eb68b87 headless client and the
2026-11-03 maps (central-2m8p). The hold needs them, not the stock session: native's hold logs that client in once
so native creates Clientab (`native.py`, `client0-seed`), and it must reach Ready with the maps. The Rust server
seeds Clientab itself and takes them only because `run` requires them.

**stock-prepare** reads `/home/bump/Projects/eqclient/Everquest-RoF2`, which it never modifies, and requires the
pinned `eqgame.exe` (`2a8702ad…`).
- It copies the folder (without Brian's `/eq` Proton prefix) to `stock-client/game/`.
- In `eqclient.ini` it sets a 1024x768 window at offset 0 and `Log=TRUE`, because the session reads the chat log.
  `eqhost.txt` points at 127.0.0.1:5999.
- It sets the large-address-aware PE flag in the copy's `eqgame.exe` (central-igif), never in the source;
  `--no-large-address-aware` leaves the copy as Brian's. `prepared.json` and each run's `stock-result.json`
  (`client_build`) record both hashes, and the hold manifest hashes the copy the client ran. It refuses a
  `stock-client/game` that is a link or not a directory of its own, before copying anything.
- It installs Clientab's window layout and hotbars (`stock/UI_Clientab_nativeq2.ini`, `stock/Clientab_nativeq2.ini`,
  written by the client in the session the click positions were measured in). Without them the client opens
  its Copy Layout window over the 3D view on every login.
- It records the top-level files and the `.ini` contents. `stock-run` restores them and empties `Logs/` before
  each session.
- It builds the 64-bit Wine prefix once, offline, inside the image (`stock/prefix.sh`), with two replacements:
  - DXVK on lavapipe replaces Wine's Direct3D 9, which crashes the client at character select.
  - Microsoft's `d3dx9_30.dll`, from the copy's own `redists`, replaces Wine's, which fails the client's model
    setup ("Failed to init HMD").

None of these files is in git or in the image.

**stock-run**, one command for both servers:
- **The hold:** `run --variant hold --sealed` with the copy as `--stock-client`, so the manifest hashes it.
- **The client:** once the hold is running, `stock/session.sh` runs in a container on the hold's daemon with
  `--network container:HOLD`, `--cap-drop ALL`, 1536 MB, `--cpus 16` and the hold's label. It reads the account
  from the hold's `hold.json`, read-only.
- **Sealed check:** before Xvfb or Wine starts, the session records the namespace and refuses (exit 3) unless the
  only interface is `lo` and there are no IPv4 routes.
- **No LaunchPad:** `eqgame.exe patchme` is started directly; LaunchPad.exe never is.
- **Screen steps:** clicks are by position, for the 1024x768 default UI. Enter World is retried until the client
  logs `Zone Connect`.
- **Tied to the fixture:** after a 1.2 s run and a 1.5 s walk, the click at (602, 500) lands on a_large_rat001.
  Any change to the seed, the rat or the window needs those numbers measured again from `07-before-click.png`.
- **The fight**, in each round: after `/attack on`, each "too far away" line triggers a 0.3 s forward tap, at most
  12. The fight ends on "You have slain", when the rat leaves the target window, or at `--fight-cap` (90 s).
- **Round 2 (`--relog`):** the client records `/loc` before the first camp and after logging back in
  (`summary.txt`), as evidence; the gate uses the client's own `OP_ClientUpdate` positions. The rat respawned 10 s
  after the first kill, at its spawn point beside the camp, and F8 targets it.
- **Known crash (central-igif; first taken for a freeze):** the client sometimes dies while loading its third
  character select of the session, the one after the second camp. `eqgame.exe` exits 139: a segfault inside
  lavapipe, the software Vulkan driver, which uses a failed memory mapping unchecked when the 32-bit address
  space is nearly full (3588 MB of 4 GB mapped 5 s before one crash). The fault is on the Unix side, so Wine
  logs no exception. The client's log stops at "Clearing display buffers." or "Resetting game UI.", Xvfb keeps
  showing black, and the client never sends `OP_WorldClientReady`; the server side had completed
  (`runs/bump-akk-stack/20261202-igif-repro/findings.md`). Two-round runs on 2026-12-02/03, native and Rust
  alike:
  - without the large-address-aware flag: black screen in 3 of 7, and the crash again in 3 of 3 runs made to
    reproduce it;
  - with it (`stock-prepare`'s default): 0 of 15. One of the 15 (`20261203T005802Z-native`) failed another way:
    a single Quit click went unanswered on a live character select. Quit is not retried.

  It is a known limit of the Wine/lavapipe harness (Brian, 2026-12-03). The first return to character select has
  never failed (more than 30 runs). So `stock-run` stays one round by default and the log-back-in round is opt-in
  (Brian, 2026-12-03: a player seldom logs straight back in).
- **A dead client:** the session keeps `eqgame.exe`'s exit status. When a step is not reached and the client has
  already exited, `summary.txt` ends `result=fail step=client_exited exit_status=N at=STEP` (139 for the crash
  above), where STEP is the step that was waiting. A client that is still running fails at the step itself, as
  before: the exit to server select requires the client's "Quitting normally" after the Quit click, so an
  unanswered click is a FAIL at `server_select`, never a pass.
- **Afterwards:** stock-run touches `hold-stop`, waits for the hold's result, and writes
  `stock-client/runs/STAMP-native|rust/`:
  - `stock-result.json`, `report.md`;
  - `client/`: screenshots, timeline, `summary.txt`, chat log, `dbg.txt`, network before and after.
- **Status:** `PASS` (exit 0) when the session reached every step, the hold passed, it played the rounds asked for,
  with `--relog` the log-back-in round started within 1 unit (XY) of the camp (measured, `relog_at_camp_position`),
  and each round's fight ended within the cap (the kill, or the rat's despawn on a server without the death set); otherwise `FAIL` (exit 1).
  Differences from native are listed either way.

**Comparison** (`stockcompare.py`, the rules from the 2026-12-02 native runs 1-3), against every run folder in
`stock-client/references/` (its `transcript.jsonl`). Each zone session that camped is a round, and each round is
compared with the references' same round: one round by default, two with `--relog`. Round 2's checks are named
`round2.<check>`. References may play more rounds than the run:
- **References** are native `stock-run`s promoted by hand. On a fresh state root the first native run plays and
  reports with nothing to compare; a Rust run refuses to start until a reference plays the rounds asked for
  (two for `--relog`), and only such references are compared and listed. Copy a passing run's `output/evidence/transcript.jsonl` and `manifest.json`
  into `stock-client/references/RUN_ID/`. The references are the 2026-12-02 two-round native runs
  `222211Z-403bc5`, `223303Z-2c942d` and `225007Z-c90a62`, so they serve one-round runs too.
- **Exact**, where all references agree:
  - the number of rounds: the one or two asked for;
  - the order of the required events from the target to the logout, with the client's payloads: the target,
    native's health reply, every `OP_AutoAttack`, the death set (with `OP_Death`'s fields: the target killed by
    the player, every other field exactly except the damage roll), `OP_Camp`, `OP_Logout` and the logout set;
  - the target answered with `OP_MobHealth`;
  - one `OP_AutoAttack` on;
  - `OP_Death`, and the death set's opcodes in order;
  - the death set's `OP_ExpUpdate` body: the saved experience carries into round 2;
  - the logout set;
  - the client's login and world session_disconnects answered.
- **Bounded:**
  - the kill (death or despawn) within the fight cap;
  - attack off within 1 s;
  - camp to logout 29.5-30.5 s;
  - character select within 2 s of `OP_Logout`;
  - with `--relog`, the log-back-in round's first client position within 1 unit (x, y) of the first round's last.
- **Server packet types** that every reference sent and the run did not, per stream, and the reverse. Timer-driven
  types (`OP_Stamina`) depend on the session's length and are left out.
- **Reported, not checked:**
  - the hit counts: native's are random;
  - the movement sampling: it follows the client's 20-26 fps;
  - the corpse's lifetime: an empty corpse decays after 1 s, one with loot stays.

A native run should list no differences.

## Transcripts

Every observer-mode run, Rust or native, writes
`output/evidence/transcript.jsonl` (`transcript.py`). It is one passive
capture of every datagram on the server's login, world and zone ports, with
the session layer undone: CRC checked and stripped, compression undone,
combined packets, fragments and retransmissions resolved. Rows after the
session handshake record `crc` (`ok`, `bad` or null) and `framing`, the
layers they came through (`zlib`/`uncompressed`, `combined`,
`reliable`/`fragment`, `app_combined`), and every row but a mark names its
`client` port (`transcript.py` has the details). Each row is one application packet
(`stream`, `dir`, `reliable`, `seq`, `opcode`, `len`, `body` in hex), a
session row (ACK, keepalive and so on), or a mark where a milestone started.
Login bodies and the first client world packet are redacted to their length.

`scripts/qeynos2-journey noise RUN_A RUN_B [--opcodes FILE] [--output JSON]`
prints what differs between two transcripts, in three phases: `entry`
(before the `move` mark), `gameplay`, and `relog` (from the `relog` mark).
In each phase, reliable and unreliable packets are aligned in order (apart),
and the report lists order and count changes, length changes and the body
bytes that differ.

## Native comparison

```sh
scripts/qeynos2-journey compare NATIVE_RUN RUST_RUN --native-b NATIVE_RUN_2 \
  --differences /abs/bump-eqemu-rust/native-differences.json \
  [--opcodes BUNDLE/opcodes/patch_RoF2.conf] [--output report.json] [--emit unlisted.json]
```

`compare` applies the central-yzof rules to two runs of the same journey,
one native and one Rust (`compare.py`). `NATIVE_RUN_2` sets the noise floor:
all three runs must PASS the same journey, and the first and third must be
native runs. Then, by phase (`entry`, `gameplay` and `relog`, as in
`noise`):

* Reliable rows in `entry` and `relog` are exact. An opcode native sends and
  Rust does not is `missing`, the reverse is `extra`. `count`, `length` and
  `bytes` compare the k-th copy of each opcode. Spawns (`0x5089`, `0x6097`)
  are paired by name instead, and their spawn ID is skipped (ignored), as
  are the self spawn's position words (compared by range below). Only
  server-to-client spawns count; the client's own `0x5089` is an ordinary
  packet. A spawn
  name only one server sends is `missing` or `extra`, with the name in the
  difference's `spawn` field. Order covers every copy both servers
  send (the first k of an opcode both send k times), and an order difference
  cannot be listed. A body byte that differs between the two native runs is
  never compared.
* A count that differs between the two native runs is a range: Rust must
  fall inside it (`missing` if Rust sends none).
* Unreliable rows, and all of `gameplay`, are compared for `missing` and
  `extra` only.
* Ranges, which fail the run and cannot be listed: the self spawn's position
  at entry and at relog (the saved position) and the client's last
  position, each within 1 unit per axis of native, and the self spawn's
  heading within 64 of 4096; the number of client
  position updates within half to twice the native range; and, for
  kill-and-respawn, the respawn delay within 3 s of native (native times it
  from `OP_Death`, the Rust journey from the delete). Each tolerance
  is widened by the two native runs' own spread.

Every remaining difference must match a row of the Rust repository's
`native-differences.json`, a JSON array agreed with its owner:

```json
{"phases": ["entry", "relog"], "group": "zone/s2c/reliable", "opcode": "0x6506",
 "kind": "missing|extra|count|length|bytes", "bytes": [[0, 3]],
 "rule": "deliberate|range|ignored", "range": [1, 2], "reason": "one line",
 "native_ref": "file:line or null", "way_back": "one line or null", "bead": "central-xxxx or null"}
```

Spawn differences are reported per spawn, under its name without native's
MakeNameUnique suffix (`Clientab`, `a_large_rat`), in the difference's
`spawn` field. A row with an optional `"spawn"` key covers only that spawn;
a row without it covers every packet of the opcode. `bytes` are matched byte
by byte: each differing byte must be covered by exactly one matching row, so
one packet can hold a `deliberate` and an `ignored` part. A byte no row
covers is unlisted, and a byte two rows cover is `AMBIGUOUS`; both fail. A
`bytes` row cannot be a `range` (exit 2). A spawn name only one of the two
native runs sends is noise, not `missing` or `extra`. A `range` row bounds the Rust
count or length. A `deliberate` row needs `way_back`. Anything unlisted
fails (exit 1), and so does a failed outcome. A malformed file exits 2.
Unused rows are reported but do not fail. `--emit` writes the unlisted
differences as rows to fill in.

The native guest seeds the character in a first session before capture
starts, so both servers' transcripts begin with an existing character.

## Environment

Each command starts its own `dockerd-rootless.sh` as a transient user systemd
unit, `eqemu-rust-journey-<id>.service`, on its own socket. The unit has
`RuntimeMaxSec=3600`, and a private RootlessKit state directory. If a killed
host process leaves a unit behind, later commands refuse to start until it
ends. Stop it with `systemctl --user stop 'eqemu-rust-journey-*'`. All commands share the data root
`~/.local/state/eqemu-rust-journey/docker-data`, which holds only the runtime
image. A non-blocking lock in that directory makes concurrent commands fail
instead of sharing it. The default image is the PR118 runtime image
`sha256:630e294d…`: Debian 12, Python 3.11 and OpenSSL 3 with the legacy
provider.

The container has no network (except a native `hold` run), 2 GiB memory without swap, one CPU, 256 PIDs, a
read-only root filesystem, a private `/tmp`, all capabilities dropped except
`NET_RAW`, and `no-new-privileges`. Inputs and the harness copy are mounted
read-only, and the run's `output/` is the only writable mount. Credentials and
the control token are generated inside the container. Every JSON file the
guest writes (`guest-result.json`, `progress.json`, `evidence/`) is written
with those values replaced by `[REDACTED]`. After the processes exit, the same
replacement is applied to the logs, and `log_redactions` counts it. Nothing
else in the logs is changed. A guest killed by SIGKILL can leave raw logs.

The candidates run as the same container user as the guest, so a hostile
binary could rewrite `/output`. The host reads guest JSON only as a bounded
regular file. It accepts a PASS only when the container exits 0 without OOM
or timeout and the guest report agrees. This guards against accidents, not a
deliberately forged report.

The command removes its container and stops its daemon unit in all cases,
including SIGINT or SIGTERM. Signals that arrive during cleanup are recorded
and do not interrupt it. It records each step in `cleanup`. It does not
touch `bump-akk-stack-validation`, the system Docker daemon, or other
`eqemu-*` units and data roots.

## Milestones

In order: `inputs`, `environment`, `observer_self_check`, `server_start`,
`entry`, `move`, `stop`, `target`, `hit`, `camp`, `restart`, `relog`,
`cleanup`. The journey stops at the first failure. Each later milestone is
`not_run`, except `cleanup`, which always runs. `environment` covers the
daemon and the container from start to exit. A container that is OOM-killed,
times out, or exits with a status that disagrees with the guest report fails
`environment`. If the guest dies without a report, the milestone it had
checkpointed in `progress.json` fails instead.

| Milestone | Passes when |
| --- | --- |
| `observer_self_check` | Observer mode only (`not_applicable` with `--evidence client-api`): known loopback datagrams of all seven selected opcodes (eight replies), and their ACK, are captured and decoded exactly. This check found the real observer bug in the first movement run. |
| `server_start` | The endpoint line is first, with `zone_id=2`. The empty state directory reports `load outcome=seeded` at the seed pose. |
| `entry` | The client reports Ready in zone 2, with the pinned geometry digest and ready region data. The seven `entry` stages appear in order on one attempt, all `ok`. The ACKed self spawn is at the seed pose lifted 0.75 in z, as native lifts the player's own zone-entry spawn (bump-EQEmu client_packet.cpp:1757-1759; the Rust zone from bump-eqemu-rust PR 28; servers before it fail here). |
| `move` | One 200 ms westward `move_for` runs and the client's lease ends on its own. The server reports at least one `moved` sample. |
| `stop` | After `stop`, the server reports exactly one `stopped`, within 8 s. All samples move strictly west on unchanged Y, with sequences moving forward, and the stop equals the **final** accepted sample. Z is the client's own on the server's 1/8 grid (bump-eqemu-rust PR 33) and is not compared. The client's still first sample can come in just under the seed's z (3.12497, committed as 3.0); the server then logs a `moved` and `stopped` pair at the seed's X/Y before the move, which the check skips. The server sends the player no reliable `0x7dfc` for accepted samples, as native does (bump-eqemu-rust PR 22; servers before it, 98fc209 and df0c2b1 included, echoed each sample and fail here). A rest sample at a new position (server PR 14) logs `moved` then `stopped` with one sequence.  As an observation only, `stop.evidence.move_to_rest_reasons` records `{sequence, reason}` for each outbound update tagged with the move command (bump-eqoxide PR 8). The reasons are `[moving, rest]` or `[rest]` alone. An update the client leaves untagged is not listed. |
| `target` | The rat is the live NPC named `a_large_rat` in the roster within 1 unit of spawn 10863's XY (`fixture.fixture_rats`); Qeynos2 may hold other rats. The server's `targeted` line matches its entity, incarnation, spawn and NPC type, and the client's state names the rat as its target. The server sends no `OP_TargetCommand` `0x58e2`, as native does (bump-eqemu-rust PR 23; servers before it fail here). |
| `hit` | Exactly one attributed player swing resolves, `melee_hit` or `melee_miss` (native misses about 15 %), followed by `attack_off`. A hit does 1–8 damage from 11 HP (native's formula for Clientab's club; the Rust server did 1–3 before central-yzof.13). On the wire the player's swing is one ACKed `0x6f15` from the player: a hit with type 0 (native's 1H blunt) or 4 (the Rust server before central-yzof.13), the trace's damage and a `0x37b1` at the new percent; a miss with damage 0 and no health reply. Health replies at 100 % (native answers the target with one) or repeated are allowed. The rat's own `0x6f15` at the player is not counted. The client logs a hit. |
| (session end) | In `camp` just before the camp command and once more after it (a read error there is recorded, since the client may already be logging out), and in `relog` before its SIGTERM, the state must report `transactions_blocked_until_relog: false`. When the state has `transactions_blocked_by` (ca15a39 and later), it must be `null`; its absence is recorded (`by_present`), so older clients still run. Nothing in the journey sends an inventory-changing request. The check is recorded as `transactions_at_session_end` (and `transactions_during_camp`) in the evidence. Not checked in login-failure: its client never reaches Ready and has no session state. |
| `camp` | The client exits 0 on its own within 60 s. The server logs `camp_started`, `camp_completed` and one `save outcome=ok`. The save line, the pose file and the stop pose agree. With a launcher-contract client, `EQOXIDE_EXIT` must be the last stdout line, with status `camped`, `command_id` `journey-camp-1`, and exit code 0. |
| `restart` | `server1` stops on TERM. A new process on the same state directory reports `load outcome=ok` with the saved pose. |
| `relog` | A fresh client reaches Ready. All entry stages pass again. The ACKed self spawn has the saved pose, lifted 0.75 in z (native's zone-entry lift, bump-eqemu-rust PR 28), and heading. The client then settles its feet on the ground, within a unit of Z − 3.125. The pose file is unchanged. The journey then sends SIGTERM. With a launcher-contract client this must exit 0 with `EQOXIDE_EXIT` status `signal_logout`. |

The older client d034b7e reports its resting position only at a 1300 ms
keepalive, and its first stationary packet about 1300 ms after that. The
clients fea4596, 9623e8a, 64492b6, 74394d3, 1097f46 and ab56712 send a rest update on the first step at rest. The stop
check therefore waits for the server's `stopped` line and compares against the
last sample. It passes whether the stop arrives before the stop command, as a
client that reports rest itself may do, or after it. `stop.evidence` records
`stop_seconds` and `move.evidence.stopped_before_stop_command`.

The journey never uses command receipts or client events as evidence of an
effect. Effects are proven by the server trace, by ACKed wire replies, and by
client log lines. Receipts are checked only as the client's own claims: lease
renewals in kill-and-respawn, and `attack_receipt`, which cross-checks the
client's confirmed attack against the wire and the server trace. Server trace parsing lives only in `servertrace.py`. Its shapes are
closed and mirror the server's single emitter, `src/rof2/trace.rs`. A line in
the `entry`, `gameplay`, `persistence` or `zone` family with an unknown stage,
outcome, field set or field order fails the current milestone as a trace
contract violation. This includes the exact detail of successful entry
stages. A new server line therefore needs a matching parser change. Any
`entry ... stage=gameplay outcome=rejected` line fails the milestone during
which it appears, unless that milestone names the exact rejection it expects.
A correct run logs none.

## Launcher contract

From bump-eqoxide 1097f46 (PR 11, docs/headless-player.md "Launch"), the
client's stdout carries only three kinds of record, and its logs go to
stderr:

* `API_PORT=<port>` first;
* `EQOXIDE_READY {"api_port","session","zone_epoch"}` once, at first Ready;
* `EQOXIDE_EXIT {"status","reason","command_id","observed","clock_ms"}` last,
  exactly once.

The exit code follows the status (`launcher.EXIT_CODES`): 0 `camped` or
`signal_logout`, 4 `login_failed`, and so on. The journey writes each
client's stdout to `logs/clientN.stdout.log` and its stderr to
`logs/clientN.log`. The client log text matches (
"EQ: combat: … hits") read both files, so they work for clients that log on
stdout and for those that log on stderr. `launcher.py` parses and checks the
records.

A pinned client whose `fixture.VALIDATION_CLIENTS` entry has
`launcher_contract: true` must follow the contract. `result.json` records
`launcher_contract: required`, and any violation fails the milestone:

* a stdout line that is not a launcher record;
* a missing or repeated record, or an `EQOXIDE_EXIT` that is not last;
* a READY that disagrees with the state poll on session, zone epoch or API
  port (the state poll stays as the cross-check);
* an EXIT status that does not match the exit code.

For any other client the mode is `auto`: the records are parsed and recorded
under `launcher` in `output/guest-result.json`, and problems are reported but
not enforced. `run --launcher-contract required` enforces the contract for an
unpinned candidate. Expected EXIT records are:

* camp: `camped`, `reason` null, `observed` `server_disconnect` (the server closes
  the session after `OP_Logout`, as native does, from bump-eqemu-rust PR 37);
* SIGTERM after Ready: `signal_logout`, `reason` null, `observed`
  `server_disconnect` (likewise), corroborated by the server's `logout_without_camp`;
* wrong password: `login_failed` with `reason` and `observed` null, preceded
  only by `API_PORT` (no READY).

`run --variant login-failure` starts the server, then a client whose
password is wrong. A launcher-contract client must exit 4 with `EQOXIDE_EXIT`
status `login_failed`, and the server must log exactly one
`entry ... stage=credentials outcome=rejected bad_credentials`, with no later
entry stage on that attempt.

## Wire evidence modes

`run --evidence observer` (the default) proves every reply with the external
raw-socket observer. A client ACK datagram covering the reply must be seen on
the wire, and the proof is labelled `wire_observed`. It is the only evidence
not reported by the client under test, and it keeps the known-traffic
self-check. Use it when the optional headless routine check is run for a Rust
change that touches wire or transport, and at any client pin move.

`run --evidence client-api` takes the same evidence from the running client's
`GET /v2/player/packets` (bump-eqoxide 9623e8a, docs/headless-player.md
"Packet trace") and starts no observer:

* Inbound reliable rows of the journey's opcodes are converted to the
  observer's row shapes (`wire.convert_api_row`) under the observer's own
  selection rules. Each body must have the observer's exact length. The
  delete spawn must end `00 00 01`, checked from `raw=1` payload bytes, which
  are held in memory only and never saved. The self spawn must carry the
  character's name (its entity is whatever the server assigned: 1 before
  bump-eqemu-rust PR 42, native's spawn-ID queue from then on). A new spawn must be a named NPC. Delivery is
  the client's own `acked_at_ms`/`ack_seq` report, checked for wrap-aware
  coverage. Rows still waiting for an ACK are read again. Each proof is
  labelled `client_reported`, and respawn timing uses the client-reported
  socket arrival (`arrived_at_ms`).
* `observer_self_check` is `not_applicable`, and `result.json` records
  `evidence_mode: client-api` and `known_traffic_control: false`. This mode's
  controls are offline (`tests/journey/test_wire.py`). A deliberately wrong
  server reply fails both modes, and a hit reported twice under two sequences
  fails.
* The trace lives in the client process, so session 1 is read before the
  camp command. Any page with `gap: true` fails the run, and so does a
  client session change under one cursor. The client says a retransmit never
  adds a row, and the journey still deduplicates by reliable sequence. Damage
  and health replies are counted again just before camp in both modes, so a
  late duplicate fails. `--census` opens a raw socket and is refused with
  `--evidence client-api`.
* The milestones and every assertion are the same in both modes, except in
  `attack_receipt`, and except that client-api mode does not convert an NPC
  spawn on `0x5089`: from bump-eqemu-rust PR 24 (the routine pin a869a55) a
  client-api kill-and-respawn run times out at `respawn`. In client-api mode its wire match compares the client's
  trace with itself: only the pairing with the server `melee_hit` is
  independent, and its timing rests on the client's own clock
  (`timing_independent: false`). Observer mode adds the observer's own
  timing check.

## Kill-and-respawn variant

`run --variant kill-respawn` starts the server in `qeynos2-hunting-fast`:
the same content as `qeynos2-hunting`, with a 10 s respawn. It inserts five
milestones between `hit` and `camp` and takes about 60 s. The routine run is
unchanged and remains the default `--variant`.

| Milestone | Passes when |
| --- | --- |
| `kill` | After the routine hit's `attack_off`, the variant re-arms. It renews the attack lease 1.0, 2.0 and 3.0 s after each observed hit, clear of the next swing due at 3.5 s, until `npc_died`, within 60 s. Any renewal the client refuses fails; each renewal's receipt is recorded as the client's own claim (`renewal_problem`), not asserted (central-yzof.5). Every `melee_hit`, including the routine first hit, is attributed to player→rat incarnation 1. HP falls from 11 to 0, each `hp_before` equals the previous `hp_after`, each hit does 1–8 damage, and only the last hit reaches 0. 1–11 hits are required in total (native usually needs 1–4); `melee_miss` lines are not hits. Each `melee_miss` has one ACKed player `0x6f15` with damage 0. Each hit that left the rat alive has one ACKed player `0x6f15` matching the trace and a `0x37b1` at its percent. The killing blow has either its own `0x6f15` and a 0 % health reply (the Rust server before central-yzof.14) or neither, with the death set's `OP_DeleteSpawn` (id 0, as native) on the wire. Health replies are 100 % or percents the chain reached. The client logs every hit that sent `0x6f15`, in order, with the same damage. No swing is refused before the death. |
| `attack_receipt` | Asserted only with `run --attack-confirmation required`: it checks the client's receipt, not the server, and reads the client's packet trace (central-yzof.5). Otherwise it reads nothing and is `not_applicable`. **States.** `kill` samples the re-arm `journey-attack-k1`'s receipt every 0.1 s, and once before each renewal, while the rat lives. The distinct states must be `accepted` (optional), then `sent`, then `confirmed`, with no other state and none repeated. **Fields.** The receipt has exactly the evidence keys of bump-eqoxide a297c1a ("Attack receipts"): `kind` `attributed_swing`, `target_entity` the rat, `target_command` `journey-target-1`, an integer `combat_id`, `ack_to_swing_ms` ≥ 400, `loss_since_on` `{inbound_gaps: 0, resent: n ≥ 0}` and `packets` `[on, swing]`. The on must be the client-trace row of `journey-attack-k1`'s reliable `OP_AutoAttack 1`. The swing must be a reliable inbound `OP_Damage` from the player on the rat, with a weapon type (0, 1, 4 or 36), no spell (`0xFFFF`) and damage ≥ 0. **Cross-check.** The swing's reliable sequence must name exactly one ACKed `OP_Damage` from the wire evidence with the same body, and every copy of that sequence to that peer must carry the same body. That reply's paired server `melee_hit` must be from the player on incarnation 1 with the same damage (a confirming swing that missed, possible from central-yzof.13, has no hit to pair with and fails this client check), and it must not be the routine hit before the re-arm. **Timing.** The client clock uses the trace's `at_ms`. The ACK the claim implies (swing arrival minus `ack_to_swing_ms`) must come 0–250 ms after the on's send. That is a loopback fixture assumption (live: about 11 ms), and it stops a false claim from hiding a skipped swing in client-api mode. Every earlier player swing on the rat after the on must have arrived under 400 ms after that implied ACK. The receipt's `updated_at_ms` must be at least 250 ms after the swing's arrival (the riposte hold). Receipts and trace share the client's clock origin (a297c1a `control.rs:340,391`). In observer mode the observer also captures the server's own session ACK covering the on (`observer.py` keeps server ACKs). The observed swing minus that ACK must be at least 390 ms (400 ms less 10 ms of capture jitter), while the claim itself must be at least 400. The bound on the claim is one-sided. The claim may not exceed the observed gap by more than 10 ms. It may fall up to 250 ms short, because the client stamps the ACK when it processes it (live: about 5 ms short). Every earlier swing after the on must arrive under 410 ms after the observed ACK. In this fixture nothing else disqualifies a swing (no ripostes, no casts, and no inbound gaps per `loss_since_on`), so a skipped qualifying swing fails. Every copy of the confirming sequence is checked again at camp. A mismatch is a finding against the client. **Others.** `journey-target-1` ends `unknown`. When requested, the renewals are checked as they settle: `applied_local` / `lease_extended`, never confirmed (`kill` itself records them as the client's claims). Timings are recorded before any assertion, so an `unknown` receipt still reports them. When confirmation is not required, every receipt read is best-effort: an error is recorded and the milestone stays `not_applicable`, and sampling errors during `kill` are recorded, not raised. Also recorded as observations, whose read errors are recorded and never fatal: `journey-attack-1`'s receipt, and the renewals sent while the re-arm read `sent`. In `respawn`, `journey-target-respawned` must end `unknown`. That milestone also records the re-arm's receipt after the resumed swing and the trace row of the resumed `OP_Damage`. |
| `death` | Exactly one `npc_died` occurs for the rat's entity, incarnation, spawn and NPC type on the active attempt, after the final hit. One ACKed `OP_DeleteSpawn` `0x7280` names the rat: in the death burst (the Rust server before central-yzof.14), or as native's empty corpse decays about 1 s after the death set, whose own `0x7280` is for id 0 (at most one other `0x7280`, for id 0, is allowed). No spawn under the rat's ID and no rat spawn under any ID has arrived since the first hit, and the client's ready, untruncated roster drops the rat's entry. |
| `no_swing_after_death` | For 4.5 s after the death was first seen (one 3.5 s swing interval plus margin), the client still reports `attack_on` after the full interval, and the server logs no `attack_armed`, `melee_hit`, `melee_miss` or `melee_refused`, including in the final snapshot. The rat's own `npc_hit` and `npc_miss` lines stop at its death and are not swings here. As an observation only, the variant also sends a `target` for the dead ID and records the client's answer and final receipt. Headless refuses it locally. If the client reports it as sent, the server must log exactly `rejected unpublished_target opcode=0x075d`: the kill removed the peer's binding, so the ID resolves to nothing. No `targeted` line may follow the death. |
| `respawn` | Exactly one `zone outcome=npc_respawned` occurs for the same spawn and NPC type as a new rat: a new entity ID from the spawn-ID queue, as native assigns it (bump-eqemu-rust PR 42), or, from servers before it, the same entity with a higher incarnation. From here the journey follows the respawn's entity. One ACKed NPC spawn arrives for that entity, after the delete: `0x5089` with the `OP_NewSpawn` body, as native sends a respawn (bump-eqemu-rust PR 24; `0x6097` from servers before it). It is an NPC named `a_large_rat` at 100 % HP, 5–20 s after the delete on the wire. The roster regains the rat, and re-targeting yields `targeted ... incarnation=<new>` and the client's state names the rat again, with no `0x58e2`. No swing or target is logged between the death and that re-target. **Swings then resume with no new attack-on.** The client still reports `attack_on` at the re-target. Within 4.5 s the server logs a player swing on the new incarnation: a `melee_hit` from 11 HP with ACKed damage and health replies that match, or a `melee_miss` with its damage-0 reply. The delete the respawn is timed from is the rat's own `0x7280`, which on native is the corpse's, about 1 s after the death. No `attack_armed`, `melee_refused` or `attack_off` comes in between. From the re-arm to that resumed `OP_Damage`, there is exactly one client `OP_AutoAttack 1` and no `OP_AutoAttack 0`. That one packet must be the re-arm, sent before the death (observer mode), or carry `command_id` `journey-attack-k1` (client-api mode). Any row whose on/off byte cannot be read fails. Every lease renewal must settle to `applied_local` with `lease_extended` evidence extending `journey-attack-k1`. The renewals are serialized with the variant's own commands, and the last one is made just before the re-target. This is checked on the wire by the observer (observer mode) or in the client's own packet trace (client-api mode); in observer mode no milestone of routine or kill-and-respawn reads the client's packet trace, except `attack_receipt` when it is requested (central-yzof.5). Attack stays on into `camp`. Only observer mode covers the whole camp. The client trace dies with the client, so in client-api mode the check covers the camp up to the last trace read before exit, at most about 0.1 s earlier, and records that gap as `client_trace_last_read_before_exit_s`. Before the camp command the variant makes one settled renewal and confirms `attack_on`. Camping with attack on must then send exactly one `OP_AutoAttack 0` and no `OP_AutoAttack 1`, checked by the observer (observer mode; the camp command must follow the renewal within 1 s, and the attack-off must come within 2 s of the camp command and before the renewed lease could expire, so a lease expiry cannot stand in for it) or the client trace (client-api mode). |

Server facts at bump-eqemu-rust `75e8ffdf8393be1e6a38697c4798e13d7818073c`:

* Swings repeat every 3.5 s (`src/rof2/melee.rs:10`). A repeated
  `OP_AutoAttack` while armed is ignored (`src/rof2/play.rs:177-179`), so
  lease renewals do not change the cadence.
* The fast mode is in `src/main.rs:22-29`, with a 10 s respawn
  (`src/rof2/content.rs:166`). The ordinary mode respawns after 640 s
  (`src/rof2/content.rs:137`).
* After the kill the peer's binding for the wire ID is removed
  (`src/rof2/front/zone.rs:437-439`). A later `OP_TargetMouse` for it
  resolves to nothing (`front/zone.rs:486-493`) and is rejected as
  `unpublished_target` (`src/rof2/play.rs:159-161`). An attack-on after the
  kill is rejected as `no_target` (`play.rs:180`), so the variant never renews
  the lease near a swing.
* Death sends `OP_DeleteSpawn` `0x7280`, 5 bytes `[id_lo, id_hi, 0, 0, 1]`
  (`src/rof2/wire.rs:37`, `wire.rs:252-255`). Respawn sends `OP_NewSpawn`
  `0x6097` built by the same `spawn_packet` as the zone-entry spawn, at hp 100
  (`wire.rs:38`, `wire.rs:152-189`, `src/rof2/front/zone.rs:436-444`).
* `zone outcome=npc_respawned ...` has no attempt field
  (`src/rof2/trace.rs:233-240`). `npc_died` is a gameplay line
  (`trace.rs:264-271`).
* `kill()` clears the target of every player who had the dead NPC targeted,
  without a trace line. At 75e8ffd it also cancelled their auto-attack
  (`src/rof2/zone.rs:524-531`). From b395aee it keeps auto-attack waiting
  without a target (`zone.rs:535`, `melee.rs:48`), so no swing resolves
  until a new target. A client therefore cannot reach the server's three
  `stale_target` paths after a kill: no due swing has a target, and headless refuses a
  `target` or `attack` for an entity missing from its roster. The three server
  `stale_target` paths (`OP_TargetMouse`, `OP_AutoAttack` and a due swing) are
  covered by the server's own tests, not by this journey.
* After the kill the server keeps auto-attack waiting without a target
  (`src/rof2/zone.rs:535`, `melee.rs:48`). A re-target resumes it from the
  existing timer (`play.rs:168`, `melee.rs:58`). Native does the same on an
  NPC kill: the kill path clears only the killer's target and leaves
  `auto_attack` on (zone/attack.cpp:2994-2995), and the attack timer swings
  again once there is a target (zone/client_process.cpp:406). The variant keeps the client's attack on across the
  10 s respawn by renewing the 5000 ms lease every 2 s from the death, which
  needs bump-eqoxide 74394d3 or later. There a renewal while attack is on
  sends nothing on the wire and needs no target. Older clients refuse the
  renewal without a target, or re-send `OP_AutoAttack 1`, so they fail
  `respawn`.

## Motion variant (retired)

The `motion` variant checked `goto`, `face` and `jump` against a model of
the Rust server's accepted movement area (strip, box, box-corrected). From
bump-eqemu-rust PR 33 (central-ly44.3) the server has no such area, so the
variant and its model were removed (Brian, 2026-11-30: retire it or reduce
it to plain movement, whichever is simpler). `ctl-wait` still drives goto,
`move_for` and face on request. The last motion runs are in Stack's history
before this change.

## Control CLI variants

`run --variant ctl --ctl /abs/eqoxide-headless-ctl` drives one session entirely
through `eqoxide-headless-ctl` (bump-eqoxide 4e01bd7, docs/headless-player.md
"Local control CLI") instead of the harness's own HTTP calls. The host stages
the CLI beside a copy of the verified staged client, named `eqoxide-headless`,
which the CLI starts. `identity.ctl` records the CLI's hash, and `matches_client_pin`
compares it with the pin's `ctl_sha256`; a pinned client with a different CLI
is refused (exit 2). Cleanup stops every session with `ctl stop`, then sweeps
`/proc` for anything whose command line names a run directory (the CLI's
`__supervise` and its client) and kills survivors. `guest_processes_reaped`
is false if any survived. The run
directories stay in the container's private `/tmp`, because they hold
`profile.json` with the credentials by design. The evidence keeps only
listings, modes, scan results and scrubbed outputs.

| Milestone | Passes when |
| --- | --- |
| `ctl_launch` | `launch` exits 0. Its `dir` is the requested directory, and its `api_port`, `session` and `zone_epoch` equal `ready.json` (`EQOXIDE_READY`) and `ctl state`'s. State is Ready in Qeynos2, and the server logs every entry stage. |
| `ctl_goto` | `ctl command goto` to (−940, 1194). `ctl events` from the receipt's cursor yields `command_completed` `arrived`. The first `ctl state` snapshot that shows the body at rest holds the completion's final position exactly; state publication is not an event and can trail it. `ctl packets --command` holds the named rest, the server stops once on that sequence, and the observer saw it. |
| `ctl_resume` | Observer mode. `ctl command move_for` starts. When `pending/ID.json` appears (the CLI has read state and saved the body), the client is frozen. When the CLI's connection to the API port exists, the CLI is killed 100 ms later, before any reply, and the client resumes. The attempt counts only if the client then holds that command's receipt: the interrupted PUT reached it. `command --resume ID` must then return the same ID and the receipt the client already held (same `accepted_at_ms`): a replay. The events are read again after a 1 s drain. From a cursor taken before the command, exactly one accepted and one completed (`expired`) event exist for it. The server logs one stop, on the one rest the command owns, and travels at most one 200 ms move (35 u/s, +1). The observer saw each owned update sequence exactly once. The killed CLI must have exited by SIGKILL with no output. |
| `ctl_wait` | `ctl wait` exits 0 with result `satisfied` for a true predicate and `timeout` for a false one, and 2 for a predicate that is not JSON. For a pinned client without `wait_route` (4e01bd7), it must exit 8 with `wait_not_available` instead (the host passes `--no-wait-route`). The `ctl-wait` variant covers the route. |
| `ctl_camp` | `ctl command camp`, then `ctl wait-exit` exits 0 with status `camped` and the camp's `command_id`, as `exit.json` also says. The server logs `camp_started` and `camp_completed`. |
| `ctl_bad_password` | Two wrong passwords: a hex one, and one with `"`, `\`, `/`, a space, `+`, `%` and a non-ASCII letter. Each launch exits 4 with status `login_failed`, as `exit.json` also says. **Dependence test:** the two outputs and the two `exit.json` have the same scalar fields, and no number, boolean or null changes between them apart from declared volatile fields (`clock_ms`, `*_at_ms`, `pid`, `start_time`, `api_port`, `zone_epoch`). |
| `ctl_stop` | A second session: `launch`, then `ctl stop` exits 0 with status `signal_logout`, as `exit.json` also says. |
| `ctl_files` | Each run directory (and `pending/`) is 0700, every file 0600, and the expected records exist (`ready.json`, `process.json`, `profile.json`, `client.stderr.log`, `exit.json`). The harness's account files are 0600. |
| `ctl_redaction` | Neither password nor any API token (registered from every attempted launch's `profile.json` before anything is reported) appears in any CLI stdout or stderr (including a timed-out call's partial output), file or file name, except `profile.json` and `client.stderr.log` at the top of a run directory. JSON is checked in its string values and object keys only, each decoded (JSON, percent, form). Other text is checked decoded and for every encoded form: raw, JSON-escaped, percent (either case, and every byte), form-encoded, `\u`-escaped. Strings are decoded, including mixed or partial escapes in text. Duplicate JSON keys and JSON lines are kept. A hit names the place and form, never the value, and any file name the scanner flags is withheld from the listings. The scan runs again after cleanup, covering cleanup's own calls and any launch that failed earlier; a hit there fails the run. Not covered: a launch the CLI refuses locally (`password_too_short`) generates a token without writing `profile.json`, so that token cannot be checked. |

**Redaction rule (coordination's ruling, 2026-11-29).** A first scan searched
all output text, and with `--allow-short-password` and the password `true` it
found the password raw in `ctl launch` and `ctl state`. Those were the JSON
booleans `"allow_short_password": true` and state flags. The CLI redacts string
values and object keys only (`ctl/redact.rs` `fields`). Coordination ruled
that this is not a leak, because a scalar such as `true` or a number is printed
whatever the password is, and tells a reader nothing about it. Redacting it
would be worse: the marker would appear only when the password equals that
value. The scan therefore checks strings, keys and plain text, and the
dependence test checks that no scalar changes with the password. The client's
docs say the same.

Acceptance on Stack 82b9df5 with client 4e01bd7 and Rust 98fc209: `ctl`
`20261129T194349Z-2fb6ee` (14/14) and `ctl-short` `…194428Z-9611c2` (6/6).
The resume held the interrupted PUT on the first try. The client held its
receipt before `--resume`, and the resume returned it. The ID had one accepted
and one completed event, the server one stop, and travel within one move's
bound. The dependence test found no password-dependent scalar. The leak scan
found no hit before or after cleanup, and every CLI-supervised process was
gone. The five journeys and the motion variant (both modes) passed on the same
head: `…194433Z-4d298e`, `…194512Z-e1f04b`, `…194613Z-d329f1`,
`…194652Z-da7fe6`, `…194752Z-bc4185`, `…194755Z-15e9cb` and
`…194939Z-25527e`.

`run --variant ctl-short` starts the server with a per-run 7-letter lowercase
password (never a JSON literal, never committed). `launch` without
`--allow-short-password` must exit 2 with `password_too_short`. With the
flag, the launch reports `"allow_short_password": true`, and a `face`
command, its events, its packets and `stop` work, with the modes checked and
the same leak scan. Every `[redacted]` and `[hidden]` marker in the outputs and
files is recorded (the over-redaction), as are any `api-port.json` and
`exit-code.json` sidecars. In an earlier probe the password was part of the
run directory's name, and `launch` printed `"dir": "[redacted]"`: the CLI
replaces the whole string, not just the matching part.

## Predicate waits

Client eb68b87 adds `POST /v2/player/wait` and `ctl wait` (bump-eqoxide
docs/headless-player.md "Waiting for a predicate"). Two harness uses:

**`run --variant ctl-wait --ctl /abs/eqoxide-headless-ctl`** (observer mode;
the host refuses `--evidence client-api`)
drives the journey's hand-polled steps through `ctl wait`, using the
predicates of bump-eqoxide docs/headless-qeynos2-journey.md, in one CLI
session. Every wait must exit 0 with the wanted result. Each is timed on the
guest clock against the wire packet for its condition, from the observer,
and flagged if it returned before that packet was captured or more than
0.5 s after its own timeout. A step whose packet the observer did not see
fails. Two times are kept per wait: `after_cause_ms`, from the packet to the
CLI's exit (so it includes the CLI's exit), and `route_after_cause_ms`, from
the packet to the route's own decision (`at_ms`, mapped through `clock_ms`
within one round trip plus 1 ms). Either one before the packet flags the
wait, and a reply without an integer `at_ms` fails. `packet_after_cli_start`
lists the waits whose packet came after the CLI started: necessary for the
wait to have been parked when it came, not proof that it was. The observer dates a packet
when it reads it, so a late read makes a return look earlier, never later. Packets the server sends are causes: a return
before one fails the run. Packets the client sends because of the
condition (its rest update, `OP_AutoAttack`) are consequences, because the
client publishes the condition and then sends. A return before one is
flagged `before_wire_consequence` and recorded as a finding, not a failure.

| Milestone | Passes when |
| --- | --- |
| `wait_launch` | `ctl launch`, as in `ctl_launch`, then a state-leaf `all` wait on phase `ready`, zone `qeynos2`, `on_ground` and not `in_water` is `satisfied`. |
| `wait_motion` | goto (−940, 1194), goto (−940, 1198), `move_for` 100 ms east, goto to the rat's north side (−935, 1198), and face 90°. Each waits `completed` with its result (`arrived`, `expired`, `heading_sent`) and is timed against the update the completion names. For `move_for`, which names none, that is its owned rest. Between the first two legs, a goto to (−980, 1194) with a 300 ms timeout. A 30 s wait for `arrived` on it must come back `impossible`, within 2 s, and the completion must be `timeout`. |
| `wait_combat` | target the rat: `terminal` plus `/self/target_id`, timed against the server's target reply. Attack (5 s lease): `attack_on` true (against the client's `OP_AutoAttack 1`), then `status: ["confirmed"]`. The confirmed receipt must pass the kill-respawn checks (`attributed_swing` evidence naming the on and the swing in the client trace). The wait is timed against the server OP_Damage with the named swing's reliable sequence, as the observer captured it, and the route must decide at least the 250 ms hold after it, less 20 ms and the clock
mapping's uncertainty (the CLI's exit too). On the client clock, exactly: the receipt's
`updated_at_ms` is at least 250 ms after the swing's arrival, and the route's `at_ms` is not
before it. The server's melee_hit lines after the attack pair with the player's hits by order,
and the one for the named swing must carry its damage. A named swing that missed (damage 0) pairs
the same way with the player's `melee_miss` lines (native's combat, from central-yzof.13). A 500 ms renewal waits `applied_local` (local: nothing on the wire). Its lease expiry waits on an `attack_lease_expired` event leaf, `after` a cursor read before the renewal's PUT, timed against the client's `OP_AutoAttack 0`. Then `attack_on` false, `attack_off` `terminal`, and sit and stand: `terminal` plus `/self/sitting`. Posture is timed against the client's own send record (client-reported, mapped through `clock_ms` within one round trip), because the observer does not decode it. The server must log the named swing's `melee_hit` or `melee_miss`. |
| `wait_timeout` | A state-leaf wait with a 500 ms timeout returns `timeout`, and its `notes` say state leaves are level-triggered. The route's own `at_ms`, against the CLI's start mapped to the client clock (`clock_ms`, within one round trip), must be at least 500 ms, and so must the CLI's wall time. Both overstate the wait by the CLI's spawn, connect and body read, so a 500 ms wait the guest POSTs itself must also take at least 500 ms from the end of its request to the end of its reply. |
| `wait_limit` | 16 `ctl wait`s are parked (16 established connections to the API port). The 17th exits 4 with `wait_limit_reached`. Killing the 16 frees every slot: 16 new waits (8 s) all connect and stay pending while a 17th again exits 4 with `wait_limit_reached`, then each exits 0 with `timeout`. Every started CLI is reaped and its output scanned, also when a start fails. |
| `wait_cli` | `ctl wait` exits 0 for `satisfied`, `timeout` and `impossible` (the first goto `completed` with `blocked`). It exits 2 for a predicate that is not JSON, for `--timeout-ms` 0 and 120001, and for a missing predicate. It exits 4 with `invalid_predicate` for the refused pointer `/clock_ms`. |
| `wait_report` | Every wait's timing is recorded, `ctl stop` ends the session, and the leak scan of `ctl_redaction` (every CLI output, `ctl wait`'s and the 16 killed ones' included) finds nothing. No wait is flagged, apart from `before_wire_consequence`. |

Not covered: a `gap` result (it needs more than 65 536 events between two
reads), and an evicted receipt.

**`run --parked-waits 16`** (any variant with the journey's own client:
`routine`, `kill-respawn`; either evidence mode; only 16, the
route's limit, since only a full set can be verified) holds 16 waits on the
journey's own client for the whole run. Each waits up to 120 s on an `any` of
state, event and unknown-command leaves that never decide. Each re-registers
when it times out or its client goes away, so it parks again on the relog
client. After every milestone, and when each client reaches Ready (retrying
for up to 3 s while the waits reconnect), a 17th wait (1 ms) must get 429
`wait_limit_reached`, and all 16 parker threads must hold their own pending
waits across the probe (`parkers_parked`), while the journey's client process
is running. A 429 with fewer parked means a slot the route did not free; at each
Ready nothing else passes. Elsewhere a refused connection means the client's API has closed for its logout, and is
recorded; a timeout or any other reply fails. With the client down the probe
only records. A parker whose re-registration meets a probe's 1 ms wait in the
16th slot gets 429; it is counted (`contended`) and retries. The probes run between milestones, outside
their recorded durations (`probe_ms_total`). `parked_waits` in the guest and
host results has the registrations, the replies and the probes. The run fails
(`guest_verdict` row) if a parked wait gets any reply but a timeout, if a
worker dies, if a probe with the client up does not get that 429, if no probe
ran with the client up, or if a parker does not stop. The figures to compare
with and without parked waits are the journey's own: its verdict, the stop
flush (move lease end to rest, client clock, from `wire-session1.json` in
client-api mode) and renewal settle times (receipt `updated_at_ms` −
`accepted_at_ms`).

Acceptance on Stack b29ca45 with client eb68b87 and Rust 98fc209
(`box-corrected`), all PASS: `ctl-wait` `20261129T222544Z-c8259f`, `ctl`
`…222605Z-ef08b1`, `ctl-short` `…222644Z-a948e5`.

* **Satisfied waits (13):** the route decided 9–259 ms after the wire packet
  for the condition, and the CLI exited 2–3 ms after the route. Two waits came
  before a client-sent consequence, a finding: `move_for`'s `expired`
  completion 10.5 ms before its rest, and `attack_lease_expired` 3.6 ms before
  `OP_AutoAttack 0`. Earlier runs gave 1.3 and 11.3 ms. The client publishes
  first and sends after.
* **No wait** was decided before a server-sent cause or returned after its
  deadline.
* **Confirmation:** the confirmed attack named the second damage packet (the
  first swing did not qualify). The route decided 259 ms after it, and the
  receipt confirmed 254 ms after the swing's arrival.
* **The impossible goto** returned 13 ms after its timeout rest.
* **The plain timeout** took 502 ms on the direct POST and 504 ms by the
  route.
* **Limits:** the 17th wait exited 4 `wait_limit_reached` both times, and 16
  waits after the kill all timed out.
* **Redaction:** the scan covered 205 sources with no hit.
* **Explicit `attack_off`** after the lease had expired sent a second
  `OP_AutoAttack 0`, and the server logged `attack_off` twice: a finding.

With `--parked-waits 16` on kill-respawn (4 client-api, 2 observer:
`…223338Z-c36d87`, `…223438Z-74f35d`, `…223538Z-db637b`, `…223638Z-69546e`,
`…223738Z-b54b98`, `…223838Z-a4b161`), all six passed:

* All 12 probes with the client up, Ready included, found the 16 parked.
* Each run made 32 registrations, 16 per client. Every parked connection
  closed without a reply when its client exited.
* Renewals settled in 0–21 ms (97 renewals). Without parked waits (`…222907Z-691f72`,
  `…223939Z-465552`, `…224039Z-7c9c15`, `…224139Z-faa278`, `…222727Z-701ed4`)
  they settled in 0–20 ms (81 renewals).
* The stop flush was 12–45 ms with parked waits and 4–35 ms without, all
  within 280 ms.
* Camp took 30.2–30.8 s either way.

The host's `guest_verdict` row also fails a run whose guest reports a run-level
failure outside any milestone: the parked-wait checks, or a credential found by
the final leak scan after cleanup (before this, only the guest's own status
showed that).

## Result

`<run-dir>/result.json`, schema `qeynos2-journey-result/v1`:

* `status` is `PASS` or `FAIL`, and `exit_code` is the process exit code.
* `argv` is the command's arguments, and `server_kind` is `rust` or `native`.
* `guest.transcript` (in `output/guest-result.json`) gives the transcript's row and datagram counts.
* `first_failed_milestone` and `failure` (`milestone`, `type`, `message`)
  name the first failure. `guest_traceback` holds the guest traceback.
* `milestones` lists every milestone with its `status` (`pass`, `fail` or
  `not_run`) and `seconds`. Guest milestones also carry `evidence`.
* `identity` records the hashes, sizes and paths of the server and client,
  their revision labels, and the hash of each map with whether it matches the
  pin.
* `fixture` records the fixture constants used.
* `harness` records the Stack commit, whether the harness files were dirty,
  and the hash of each harness file that ran.
* `image`, `environment` (daemon record and container argv), `container`
  (exit, OOM, timeout), and `cleanup` (container and daemon) describe the
  environment.
* `guest` holds the process exits, redaction counts, trace contract
  violations and command receipts.
* `artifacts` gives the paths to the raw logs (`output/logs/server1.log`,
  `client1.log`, `server2.log`, `client2.log`), `guest.log`, observer evidence
  and the state directory.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every milestone passed, including cleanup. |
| 1 | A journey milestone failed. Cleanup completed. |
| 2 | Invalid arguments or inputs. Nothing was started. |
| 3 | The environment failed: daemon, image, container, guest crash, timeout, OOM or interruption. |
| 4 | Cleanup could not be confirmed, whatever the journey verdict. Check `cleanup`. |

## Tests

```sh
python3 -B -m unittest discover -s tests/journey -v
```

These tests cover the trace contract, the movement and wire checks (including
the old first-sample assertion as a red control), pose parsing, input identity
and the result table. Live observer tests run in `unshare -rn`, including a
negative control that reproduces the historical outgoing-only filter. No test
runs a candidate binary.
