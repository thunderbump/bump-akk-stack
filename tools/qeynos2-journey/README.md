# Headless Qeynos2 journey

`scripts/qeynos2-journey` runs the Rust server's Qeynos2 journey with the
headless EQOxide client in a disposable rootless container. The journey is
login, zone entry, move, stop, target, one hit, camp, server restart, and relog
at the saved position. It replaces the hand-copied `worker.py` and `capture.py`
directories under `~/.local/state/eqemu-rust-*`. Those directories remain
historical evidence.

Routine runs do not seal artifacts and do not run the native C++ comparison.
Those remain separate, explicit steps.

## Default server check

For a Rust server change, run the routine journey and the kill-and-respawn
variant, both with the default independent observer (`--evidence observer`),
on the frozen client eb68b87. That is the whole default check. The
client-qualification variants (`ctl`, `ctl-short`, `ctl-wait`,
`--evidence client-api`, `--parked-waits`, `--census`, `motion` and
`login-failure`) run on request only.

```sh
rc=0
for v in routine kill-respawn; do
  scripts/qeynos2-journey run --variant $v \
    --server /abs/bump-eqemu-rust --server-revision FULL_SERVER_SHA \
    --client /abs/eqoxide-headless-eb68b87 \
    --client-revision eb68b874a8cc2eb785511f712b4a572e23616e1c \
    --maps /abs/dir-with-qeynos2.map-and-qeynos2.wtr || rc=1
done
test $rc = 0  # either journey failing fails the check
```

### The check can fail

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

### Older client pins

The same day, the default check against 4056f6e (`05e6144d…`), observer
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
  --server /abs/bump-eqemu-rust --server-revision FULL_SERVER_SHA \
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

The routine Rust server is bump-eqemu-rust PR 30's merge commit
`78f2d4505acf54c42fdf421a30b170571e9c3a7a` (binary
`6c95f5381e70c2766ed2343858a19ba0b8434048b1b0c0a3069e1c777af8cdd8` from
`build-server` at the same tree, 23b46f3). Like native, it sends no self
echo for an accepted sample and no `OP_TargetCommand`, sends a respawn on
`0x5089`, names NPCs uniquely, lifts the player's own zone-entry spawn 0.75
in z, and calls its world `Native Qeynos2` (`fixture.WORLD_NAME`, shared
with the native fixture). Servers before PR 30 advertise `Rust Qeynos2` and
no longer match. The previous pin 4070fad (PR 28, binary `6f26f9ed…`) has
the same wire with the old world name. Its box reaches y 1339 (PR 21), but no goal goes past y 1244, so
`box-corrected` models it. Servers before PR 28, a869a55 (binary
`07135a76…`) included, send the unlifted spawn and now fail `entry`. The
older server
`98fc209e1e8e07bddf2d1a5d575319aa097b132b` (binary `05e6144d…`) accepts
movement across a box over Qeynos2's flat field and answers a rejected
position with its own pose (`box-corrected`); it echoes accepted samples and
now fails `stop`. The historical
`f44aee173cc9dde6c730018aac724f270507d17f` (binary `ca977b73…`) has the
same box without corrections (`box`). The historical
`b395aee6ac435a8c4e166b7add2557264125c4b1` (binary `c680d052…`) accepts
movement only on a 10-unit strip (`strip`). `fixture.SERVER_REVISIONS` maps each
revision to its area; `run --server-area strip|box|box-corrected` overrides it, and the
motion variant refuses to run without one (exit 2). `result.json` records
`server_area` and `server_pin` (with `binary_matches`). The other variants do
not depend on the area: on f44aee1 their server lines match b395aee's apart
from the move-to-rest timing variation (census record below).

### Clients

Routine runs use headless EQOxide `eb68b874a8cc2eb785511f712b4a572e23616e1c`,
binary SHA-256 `76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8`,
with `eqoxide-headless-ctl` SHA-256
`6394bc0b51943b5a8785d219e2c31c98089ceb7bb8da263d64f64f7835060c29` (the
`ctl` variants). It is the first client with `POST /v2/player/wait` and a
working `ctl wait` (`wait_route: true`; the `ctl-wait` variant and
`--parked-waits`). 4e01bd7 (binary `453b5413…`) was the first with
`eqoxide-headless-ctl`, and fb883ca (binary `e95528a7…`) the first with
`goto`, `face` and `jump` (the `motion` variant).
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
is on sends nothing and needs no target. Also run the older client
`d034b7eafae6a0c9cbd4461da6a09a847d61ba4a` (binary
`6271c614d1668d2966f68867e2cdab50df6b94f4c8339a37c1750c564c460505`) with the
routine journey when a server change touches wire or transport.
`fixture.VALIDATION_CLIENTS` lists both. It also lists the previous routine
client and the historical a297c1a, ab56712, 1097f46 (binary
`ae3b5fbb3abadee6b87f174c05636713ec2641ca3b40a4c1df26aab06554e5fd`, a
launcher-contract client), 74394d3, 64492b6, 9623e8a and fea4596, so that older results still name their role. `identity.client.validation_pin` in `result.json` names the
matching role, or is null for any other client. Any client still runs. The
routine journey keeps the 200 ms move. In the stop-timing probes, a longer
move with client fea4596 stopped past the fixture's accepted strip at
X −934.1 (the strip is X −934 to −924).

The client is frozen at eb68b87 as a test instrument (central-yzof.4), so no
pin move is planned. If one is ever approved, run the routine journey and the kill-and-respawn variant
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
scripts/qeynos2-journey run --native BUNDLE --variant routine|kill-respawn \
  --client /abs/eqoxide-headless-eb68b87 --client-revision eb68b874… --maps /abs/maps
```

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
A transcript with undecoded datagrams also fails `guest_verdict`. The
public PEQ seed used on 2026-11-24 is no longer on disk.

`native.py` starts MariaDB, imports the dump, then runs loginserver, world
and a static Qeynos2 zone on ports 5999, 9000 and 7001. The client creates a
human monk on its first login. Content-only fixture rules:

* Qeynos2 keeps only spawns 10863 (the journey's rat) and 10865.
* A human monk created for zone 2 starts at the Rust seed pose (`start_zones`).
* The rat (NPC type 2011) has `mindmg` and `maxdmg` 1. On the wire it hits for
  0-2 (runs `050236Z-3e1af3`, `050410Z-3ecff5`). Native NPCs fight back. In run `20261130T044525Z-c96b1a` the rat hit for 7 and killed
  the level 1 monk during the camp. The rat still swings, so its combat stays
  in the transcript. The Rust server's NPCs never attack, and that is a
  difference for the comparison.
* The rat cannot flee (ability 21). Native NPCs flee when hurt. In run
  `051727Z-e4c0c6` the rat fled at 9% and the client could not reach it. The
  Rust rat never flees, and that is a difference for the comparison.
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

## Transcripts

Every observer-mode run, Rust or native, writes
`output/evidence/transcript.jsonl` (`transcript.py`). It is one passive
capture of every datagram on the server's login, world and zone ports, with
the session layer undone: CRC stripped, compression undone, combined packets,
fragments and retransmissions resolved. Each row is one application packet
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

The container has no network, 2 GiB memory without swap, one CPU, 256 PIDs, a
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
| `stop` | After `stop`, the server reports exactly one `stopped`, within 8 s. All samples move strictly west on unchanged Y/Z, with sequences moving forward, and the stop equals the **final** accepted sample. The server sends the player no reliable `0x7dfc` for accepted samples, as native does (bump-eqemu-rust PR 22; servers before it, 98fc209 and df0c2b1 included, echoed each sample and fail here). A rest sample at a new position (server PR 14) logs `moved` then `stopped` with one sequence.  As an observation only, `stop.evidence.move_to_rest_reasons` records `{sequence, reason}` for each outbound update tagged with the move command (bump-eqoxide PR 8). The reasons are `[moving, rest]` or `[rest]` alone. An update the client leaves untagged is not listed. |
| `target` | The rat is the live NPC named `a_large_rat` in the roster within 1 unit of spawn 10863's XY (`fixture.fixture_rats`); Qeynos2 may hold other rats. The server's `targeted` line matches its entity, incarnation, spawn and NPC type, and the client's state names the rat as its target. The server sends no `OP_TargetCommand` `0x58e2`, as native does (bump-eqemu-rust PR 23; servers before it fail here). |
| `hit` | Exactly one attributed `melee_hit` occurs with 1–3 damage from 11 HP, followed by `attack_off`. The `0x6f15` and `0x37b1` replies match the trace and are ACKed. The client logs the hit. |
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

* camp: `camped`, `reason` null, `observed` `camp_timer_completed_logout_sent`;
* SIGTERM after Ready: `signal_logout`, `reason` null, `observed`
  `logout_sent`, corroborated by the server's `logout_without_camp`;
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
self-check. Use it for Rust changes that touch wire or transport and at every
client pin move.

`run --evidence client-api` takes the same evidence from the running client's
`GET /v2/player/packets` (bump-eqoxide 9623e8a, docs/headless-player.md
"Packet trace") and starts no observer:

* Inbound reliable rows of the journey's opcodes are converted to the
  observer's row shapes (`wire.convert_api_row`) under the observer's own
  selection rules. Each body must have the observer's exact length. The
  delete spawn must end `00 00 01`, checked from `raw=1` payload bytes, which
  are held in memory only and never saved. The self spawn must carry the
  character's name and entity 1. A new spawn must be a named NPC. Delivery is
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
  client-api kill-and-respawn or box motion run times out at `respawn`. In client-api mode its wire match compares the client's
  trace with itself: only the pairing with the server `melee_hit` is
  independent, and its timing rests on the client's own clock
  (`timing_independent: false`). Observer mode adds the observer's own
  timing check.

## Kill-and-respawn variant

`run --variant kill-respawn` starts the server in `qeynos2-hunting-fast`:
the same content as `qeynos2-hunting`, with a 10 s respawn. It inserts five
milestones between `hit` and `camp` and takes about 60 s. The routine run is
unchanged and remains the default.

| Milestone | Passes when |
| --- | --- |
| `kill` | After the routine hit's `attack_off`, the variant re-arms. It renews the attack lease 1.0, 2.0 and 3.0 s after each observed hit, clear of the next swing due at 3.5 s, until `npc_died`, within 60 s. Any renewal the client refuses fails; each renewal's receipt is recorded as the client's own claim (`renewal_problem`), not asserted (central-yzof.5). Every `melee_hit`, including the routine first hit, is attributed to player→rat incarnation 1. HP falls from 11 to 0, each `hp_before` equals the previous `hp_after`, each hit does 1–3 damage, and only the last hit reaches 0. 4–11 hits are required in total. Each hit has one ACKed `0x6f15` and `0x37b1` matching the trace, and the last health is 0 %. The client logs every hit, in order, with the same damage. No swing is refused before the death. |
| `attack_receipt` | Asserted only with `run --attack-confirmation required`: it checks the client's receipt, not the server, and reads the client's packet trace (central-yzof.5). Otherwise it reads nothing and is `not_applicable`. **States.** `kill` samples the re-arm `journey-attack-k1`'s receipt every 0.1 s, and once before each renewal, while the rat lives. The distinct states must be `accepted` (optional), then `sent`, then `confirmed`, with no other state and none repeated. **Fields.** The receipt has exactly the evidence keys of bump-eqoxide a297c1a ("Attack receipts"): `kind` `attributed_swing`, `target_entity` the rat, `target_command` `journey-target-1`, an integer `combat_id`, `ack_to_swing_ms` ≥ 400, `loss_since_on` `{inbound_gaps: 0, resent: n ≥ 0}` and `packets` `[on, swing]`. The on must be the client-trace row of `journey-attack-k1`'s reliable `OP_AutoAttack 1`. The swing must be a reliable inbound `OP_Damage` from the player on the rat, with a weapon type (0, 1, 4 or 36), no spell (`0xFFFF`) and damage ≥ 0. **Cross-check.** The swing's reliable sequence must name exactly one ACKed `OP_Damage` from the wire evidence with the same body, and every copy of that sequence to that peer must carry the same body. That reply's paired server `melee_hit` (this server logs no misses) must be from the player on incarnation 1 with the same damage, and it must not be the routine hit before the re-arm. **Timing.** The client clock uses the trace's `at_ms`. The ACK the claim implies (swing arrival minus `ack_to_swing_ms`) must come 0–250 ms after the on's send. That is a loopback fixture assumption (live: about 11 ms), and it stops a false claim from hiding a skipped swing in client-api mode. Every earlier player swing on the rat after the on must have arrived under 400 ms after that implied ACK. The receipt's `updated_at_ms` must be at least 250 ms after the swing's arrival (the riposte hold). Receipts and trace share the client's clock origin (a297c1a `control.rs:340,391`). In observer mode the observer also captures the server's own session ACK covering the on (`observer.py` keeps server ACKs). The observed swing minus that ACK must be at least 390 ms (400 ms less 10 ms of capture jitter), while the claim itself must be at least 400. The bound on the claim is one-sided. The claim may not exceed the observed gap by more than 10 ms. It may fall up to 250 ms short, because the client stamps the ACK when it processes it (live: about 5 ms short). Every earlier swing after the on must arrive under 410 ms after the observed ACK. In this fixture nothing else disqualifies a swing (no ripostes, no casts, and no inbound gaps per `loss_since_on`), so a skipped qualifying swing fails. Every copy of the confirming sequence is checked again at camp. A mismatch is a finding against the client. **Others.** `journey-target-1` ends `unknown`. When requested, the renewals are checked as they settle: `applied_local` / `lease_extended`, never confirmed (`kill` itself records them as the client's claims). Timings are recorded before any assertion, so an `unknown` receipt still reports them. When confirmation is not required, every receipt read is best-effort: an error is recorded and the milestone stays `not_applicable`, and sampling errors during `kill` are recorded, not raised. Also recorded as observations, whose read errors are recorded and never fatal: `journey-attack-1`'s receipt, and the renewals sent while the re-arm read `sent`. In `respawn`, `journey-target-respawned` must end `unknown`. That milestone also records the re-arm's receipt after the resumed swing and the trace row of the resumed `OP_Damage`. |
| `death` | Exactly one `npc_died` occurs for the rat's entity, incarnation, spawn and NPC type on the active attempt, after the final hit. One ACKed `OP_DeleteSpawn` `0x7280` names the rat, no `OP_NewSpawn` has arrived yet, and the client's ready, untruncated roster drops the rat's entry. |
| `no_swing_after_death` | For 4.5 s after the death was first seen (one 3.5 s swing interval plus margin), the client still reports `attack_on` after the full interval, and the server logs no `attack_armed`, `melee_hit` or `melee_refused`, including in the final snapshot. As an observation only, the variant also sends a `target` for the dead ID and records the client's answer and final receipt. Headless refuses it locally. If the client reports it as sent, the server must log exactly `rejected unpublished_target opcode=0x075d`: the kill removed the peer's binding, so the ID resolves to nothing. No `targeted` line may follow the death. |
| `respawn` | Exactly one `zone outcome=npc_respawned` occurs for the same entity, spawn and NPC type with a higher incarnation. One ACKed NPC spawn arrives for that entity, after the delete: `0x5089` with the `OP_NewSpawn` body, as native sends a respawn (bump-eqemu-rust PR 24; `0x6097` from servers before it). It is an NPC named `a_large_rat` at 100 % HP, 5–20 s after the delete on the wire. The roster regains the rat, and re-targeting yields `targeted ... incarnation=<new>` and the client's state names the rat again, with no `0x58e2`. No swing or target is logged between the death and that re-target. **Swings then resume with no new attack-on.** The client still reports `attack_on` at the re-target. Within 4.5 s the server logs a `melee_hit` from the player on the new incarnation, from 11 HP, with ACKed damage and health replies that match. No `attack_armed`, `melee_refused` or `attack_off` comes in between. From the re-arm to that resumed `OP_Damage`, there is exactly one client `OP_AutoAttack 1` and no `OP_AutoAttack 0`. That one packet must be the re-arm, sent before the death (observer mode), or carry `command_id` `journey-attack-k1` (client-api mode). Any row whose on/off byte cannot be read fails. Every lease renewal must settle to `applied_local` with `lease_extended` evidence extending `journey-attack-k1`. The renewals are serialized with the variant's own commands, and the last one is made just before the re-target. This is checked on the wire by the observer (observer mode) or in the client's own packet trace (client-api mode); in observer mode no milestone of routine or kill-and-respawn reads the client's packet trace, except `attack_receipt` when it is requested (central-yzof.5). Attack stays on into `camp`. Only observer mode covers the whole camp. The client trace dies with the client, so in client-api mode the check covers the camp up to the last trace read before exit, at most about 0.1 s earlier, and records that gap as `client_trace_last_read_before_exit_s`. Before the camp command the variant makes one settled renewal and confirms `attack_on`. Camping with attack on must then send exactly one `OP_AutoAttack 0` and no `OP_AutoAttack 1`, checked by the observer (observer mode; the camp command must follow the renewal within 1 s, and the attack-off must come within 2 s of the camp command and before the renewed lease could expire, so a lease expiry cannot stand in for it) or the client trace (client-api mode). |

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

## Motion variant

`run --variant motion` drives `goto`, `face` and `jump` (bump-eqoxide
fb883ca, docs/headless-player.md "Completions", "goto", "No rest update in
mid-air" and "face and jump") and checks every client claim against the
client's own packet trace, the observer's capture of the client's
`OP_ClientUpdate` datagrams, and the server trace. It needs fb883ca or later.

**Server area profiles.** The goals and checks below follow the server's
accepted movement area (`--server-area`, see Servers). Every motion check
also compares the server's own lines with a model of its position rule
(`checks.simulate_server`, mirroring `src/rof2/play.rs` at b395aee and
f44aee1): each goto window, each jump window and, at camp, the whole
session must match line for line, rejections included. On the box profile
the model is what makes the arc assertions server-side.

**On the strip profile (b395aee) the server limits distance and jump coverage.** It accepts a position
only on the fixture's flat strip, x in [−934, −924], |y − 1194| ≤ 0.5 and z
within 1 of 3.125 (bump-eqemu-rust b395aee `src/rof2/play.rs` `hunting_xy`),
and rejects anything else as `outside_hunting_approach`. Every goal here is
on the strip, so the longest goto is about 9 units, not 30–60
(central-87y2.13 tracks taking the area from zone data). The server rejects a
jump's arc above z 4.125, so the jump milestones' arc assertions are
**client-wire-only** on this server (`arc_assertions` in their evidence). Only
those two milestones allow that rejection reason. They account for it
one-for-one: every update in their window is on the strip in x/y, and there are exactly
as many rejection lines on the attempt as updates above the ceiling
(`server_acceptance` lists which updates the rule accepts and rejects; the
server's line names no packet). A rejection is tolerated only if it is first
read during that window.

The observer decodes the client's own 48-byte unreliable `OP_ClientUpdate`
(`observer.decode_client_update`, the server's `position_sample` layout):
its own `update_sequence` (the trace's `fields.sequence`), position, delta,
heading (wire units, 2048 per circle, clockwise from north) and animation.
Its self-check now includes a moving and a resting update. In client-api
mode the client's trace stands in for the observer: those comparisons are
labelled `independent: false`, and only the server trace is independent.

Every packet check uses the command's own window: the updates captured
after the last one before its PUT, in capture order, whose own sequences
must advance by one. In observer mode each window is read only once the
capture holds exactly the client trace's outbound sequences (waiting up to
1 s for it to drain), so a dropped or undecoded update fails rather than
passing a check vacuously. Before each later command, and 0.35 s after the last
motion, every update captured after the previous rest must still be a rest.

Every goto is checked the same way. Its receipt events from the PUT's cursor
include `applied_local` with `completion_pending: true`.
The completion has the documented keys, `corrections` 0 and `fell` false
(except across a jump), and a `command_completed` event carries the same
completion. Its `rest_update {n, seq}` names a client-trace
`OP_CLIENT_UPDATE` row owned by the goto with that `fields.sequence`, reason
`rest` or `rest_requested`, zero delta and animation 0. Exactly one observed
update in the window has that sequence and the same position, delta, heading
and animation, with heading delta 0 and, when grounded, wire z 3.125. The server's last `stopped` line
after the goto is the only one and carries that sequence, at the rest
position truncated to 1/8. Each milestone's distance thresholds are applied
to the observed rest's x/y as well as the completion's `distance_2d`.
Recorded for each: the overshoot (server stop minus goal, along the travel,
positive past the goal) and the time from the last moving update to the rest.

| Milestone | Passes when |
| --- | --- |
| `goto_stopped` | A goto 8.75 units west, and `stop` 0.1 s after the goto's claim was read. The completion is `stopped`, `by` the stop, short of the goal. Within 280 ms of the stop (the stop-flush figure from fea4596): the server's `stopped` line on the named rest's sequence, first seen by polling its log every 5 ms (an upper bound: the trace has no timestamps), the rest after the stop's acceptance on the client clock and, in observer mode, the rest after the stop's PUT on the observer's clock. |
| `goto_arrived` | A goto to (−932.5, 1194), tolerance 1.0. The completion is `arrived` with `distance_2d` ≤ 1.0, the observed rest is within 1.0 of the goal, and the server stop within 1.125. |
| `goto_timeout` | A goto 7–8 units east with `timeout_ms` 100. The completion is `timeout`, short of the goal, after at least 100 ms of physics time. |
| `goto_z_mismatch` | A goto on the strip with a goal z 10 above the feet and `z_tolerance` 1. The completion is `arrived_z_mismatch` with `distance_2d` ≤ 1.0 and `dz` about −10. |
| `face_heading` | `face` 180° (south). The completion is `heading_sent` and names a trace row with reason `heading`, zero delta and animation 0. The observed update carries wire heading 1024 (`trunc((360 − ccw) × 2048 / 360) & 0xfff`) at the previous update's position. The server logs no motion: it does not report a heading-only update. |
| `face_entity` | `face` the rat. The completion's heading is within 1° of the rat's bearing from the player (west: 90°, wire 1536), with the same update checks. |
| `jump` | A jump in place. The receipt is `applied_local` with `controller_jump` and owes no completion. Until 1 s after the landing rest (the next keepalive is 1.3 s after it), the window has at least one update above the ground z, each with vertical delta and none with zero delta, every update at the start x/y, and exactly one rest, on landing, at ground z with heading delta 0; its trace reason is `rest`. A server `stopped` on any sequence but the landing rest's is a finding. The landing rest is at the same x/y, so the server accepts it without logging (`landing_rest_logged`). |
| `jump_stop` | A goto (strip: first to the east end, then toward the west end, about 9 units; box: 20 units west), a `jump`, and a `stop` once the client reports `on_ground: false`. The stop's receipt is `applied_local`, and the completion is `stopped` with its final feet z above the landing rest's: the goto ended in the air. The completion names the landing rest: this command's window has an airborne update (with vertical delta) before it and no rest-shaped update. On the client clock: jump ≤ off-ground report ≤ stop accepted < rest sent, the stop under 450 ms after the jump and the rest at least 450 ms after it (the documented arc is 0.52 s). The rest and server stop pass the goto checks. |

Motion runs on the reviewed Stack 8107374 with client fb883ca: observer
`20261129T165623Z-7e1fe6` and client-api `…165703Z-8b9b09`, 17/17 each.
Observer figures:

| Case | Figures |
| --- | --- |
| goto stopped | The server stop was first seen 48 ms after the stop. The rest went out 42 ms after it on the observer clock, 41 ms on the client clock. |
| goto arrived | Rest 0.50 from the goal. Overshoot −0.5: the client stops on entering the tolerance. Last moving update to rest: 60 ms. |
| goto timeout | `elapsed_ms` 100. |
| goto z mismatch | `dz` −10. |
| face | 180° is wire 1024, and the rat (due west) is 90°, wire 1536. |
| jump | Updates 9 and 10 (z up to 6.32) are rejected by the rule, against 2 `outside_hunting_approach` lines. The landing rest (11) is accepted and not logged, since it is at the same x/y. Airborne 0.53 s. |
| jump + stop | Update 12 (takeoff) was logged `moved`. Update 13 (airborne) was rejected. The landing rest 14 was logged `moved` plus one `stopped` on sequence 14. Client clock: jump at 4721 ms, stop at 4745 ms, first airborne update at 5046 ms, rest at 5272 ms. |

The other five journeys also passed on 8107374:

| Journey | Run |
| --- | --- |
| Observer, routine | `…165743Z-54bd63` |
| Observer, kill-respawn | `…165821Z-cc7ec5` |
| Client-api, routine | `…165921Z-7dedff` |
| Client-api, kill-respawn | `…165959Z-217105` |
| Login-failure | `…170058Z-eecd32` |

**Box profile (f44aee1).** The jump milestones' arcs are accepted. Each
airborne sample logs `moved` at its z truncated to 1/8 (a raw z just above the
1-unit grounded band, such as 4.2158, logs 4.125). The milestones then also
require (`checks.arc_on_server`) the airborne `moved` lines in one unbroken
run before the only `stopped`, which is on the landing rest's sequence right
after the grounded `moved` on it, with airborne z on the 1/8 grid within
floor + 8. The path from the floor through the airborne z back to the floor
must rise to one peak and fall. The client sends at most every 280 ms, so a
0.53 s jump shows one or two airborne samples, and the floor ends are what
make the rise and the fall visible. Each window first waits (up to 1 s) for
the server to log what its rule predicts so far, so an update and its line
cannot fall on opposite sides of the marks; rejection lines name no packet
and are placed by order. In `jump_stop` the stop goes as soon as the client
reports `on_ground: false` (client-reported). It must then be accepted
before the documented landing (450 ms after the jump; the arc lasts 0.52 s),
and the rest sent at or after it; on the box profile the goto walks 20 units,
so it outlasts the stop. The variant then adds:

| Milestone | Passes when |
| --- | --- |
| `goto_long` | A goto 50 units north on the field (then `jump_running`, then `goto_outside`, then the rat). The goto checks hold at distance: `arrived` within 1.0, the observed rest within 1.0, and the server stop within 1.125. Recorded: the client's moving updates against the server's `moved` lines. A `movement_too_fast` reject (planar budget 45 u/s against the goto's 35) would fail the model check. |
| `jump_running` | A goto 40 units west with a `jump` 0.4 s in. It arrives within 1.0 (completion and observed rest), and its airborne updates have vertical and planar delta: the run did not stop for the jump. The server's arc assertions hold with the single stop on the goto's rest. |
| `approach_rat` | A goto to the rat's north side (the old approach was from the east, along the strip). The server stop is north of the rat and within the 3-D melee reach of 8 (`melee.rs`); the rat's origin is at z 9.125. From there `target`, `hit` and the whole kill-and-respawn tail (`kill`, `attack_receipt`, `death`, `no_swing_after_death`, `respawn`, then a camp with attack on) run their usual checks, in the fast-respawn mode (`fixture.variant_server_mode`). |
| `goto_outside` (`box`, f44aee1) | A goto to x −995, 10 past the box's west edge, then one back to −975. The server rejects at least one sample as `outside_walkable_area` and logs no stop outside the box, all per the model. An observed grounded update west of the edge, with y in range, proves the crossing. Any server stop must be inside the box. The client's completion and the server's last accepted sample are recorded as a finding (`finding`): with no server correction, the client reports `arrived` outside while the server holds the player at its last accepted sample, up to one 280 ms send inside the edge. The return goto passes the goto checks. |

Acceptance on f44aee1 with client fb883ca, Stack acfd357, in the
fast-respawn mode. The runs were `20261129T174439Z-1ac4e3` (observer) and
`…174549Z-704ec0` (client-api), 28/28 each. Observer figures:

| Case | Figures |
| --- | --- |
| goto 50 units | Arrived 0.996 from the goal in 1.4 s, overshoot −1.0. Last moving update to rest: 0.24 s. Client moving updates 5, server `moved` lines 6 (counting the rest's). No rejection. |
| jump in place | `moved` z 4.125 and 6.5, then `moved` and one `stopped` on the landing rest, sequence 11. |
| running jump | One airborne `moved` (z 6.625) between grounded ones, then the only stop, on the goto's rest. |
| stop while airborne | The client reported off-ground at 4664 ms. The stop was accepted at 4665 (62 ms after the jump), with completion feet z 1.57. The rest went out at 5149. The server's arc z was 6.625, with one stop on the rest. |
| goto outside | The client completed `arrived` at x −994.32 with 0 corrections. The server rejected 2 samples as `outside_walkable_area` and holds the player at x −983.75, its last accepted sample. That is a finding about the pair. |
| rat from the north | Server stop 4.13 planar / 7.28 in 3-D from the rat. Hit for 2; killed in 5 hits (2, 2, 2, 3, 2); the attack receipt `confirmed`; the resumed hit came on the respawn. |
| whole session | 58 updates and 47 server lines, including 3 rejections, match the rule model. |

On b395aee the strip profile still passes: `…174658Z-e61484` (observer)
and `…174738Z-9ccbfb` (client-api), 17/17. The five journeys pass on
f44aee1 with this Stack: `…174818Z-d38817` (routine), `…174857Z-dd55fd`
(kill-respawn), `…174956Z-8f712c` (client-api routine), `…175035Z-ddf783`
(client-api kill-respawn) and `…175134Z-483ed0` (login-failure).

**`box-corrected` profile (98fc209).** A rejected position
(`outside_walkable_area`, `movement_too_fast`, or `camp_in_progress` for a
move) is answered with a reliable self `OP_ClientUpdate` at the server's
pose and a `position_corrected reason=… x= y= z=` line right after the
rejection, at most once a second until a sample is accepted. The model
(`checks.align_model`) expects an optional correction after each such
rejection, at the server's stored pose. `checks.correction_schedule` then
times them by the observed capture of the rejected samples (±20 ms; the
trace has no timestamps, so a violation smaller than that is not detectable):
corrections at least 1 s apart with no accepted sample between, and a
rejection left uncorrected only within 1 s of the last correction. This runs
over the whole session at camp and after `goto_outside`.

| Milestone | Passes when |
| --- | --- |
| `goto_outside` (`box-corrected`) | **Near:** a goto 30 units past the west edge; its completion is recorded, not asserted (live: `arrived`, 0 corrections). Within 6 s the pair settles: the client at rest, its x/y equal to `server_position` and the server's last trace pose exactly, both feet z within 0.01 of the server's z − 3.125, re-checked after a 0.2 s settle. Then the client adopted at least one correction during this goto, its `corrections.last` is this adoption (to the server's pose, after the goto's PUT), and the server logged `position_corrected reason=outside_walkable_area`. **Wire:** every reliable self `0x7dfc` of the session is matched in order to what the trace implies, one per correction and none for accepted samples (bump-eqemu-rust PR 22), so an unsolicited or missing self update fails. This goto's corrections are identified by that match and must be ACKed (observer; client-reported in client-api mode). Recorded: the server's corrections, the client's adoptions and so the ignored ones (counted at one time after the settle), and the time from the first rejected sample to the successful convergence poll. **Far, five times:** a goto 80 units past the edge with a 4 s timeout; the completion (`timeout`), the counts and whether the pair converged are recorded, not asserted. Each near and far goto is followed by a return goto at least 5 units east, which must arrive with the goto checks. Outside the motion variant any `position_corrected` line fails the run. |

Acceptance on 98fc209 with client fb883ca, Stack 7ed6985. The runs were
`20261129T185004Z-c7afe8` and `…185329Z-e6dc8b` (observer) and
`…185147Z-fa92b2` (client-api), 28/28 each.

* **Near goal (30 out).** The completion was `arrived` with 0 corrections.
  The server rejected 5 samples and sent 2 corrections; the client ignored 1
  and adopted 1. The pair converged at rest on the server's pose (for
  example x −983.625, y 1243.625; client feet z 0.0), 1.98–2.22 s after the
  first rejected sample. The two corrections were matched to their reliable
  self updates and ACKed. The whole session's 86 self updates matched the
  trace (86/86 again on the final capture after the camp).
* **Far goal (80 out, 4 s timeout).** 15 of 15 runs ended `timeout`. The
  server sent 6 or 7 corrections and the client adopted 3 or 4, and every
  run converged, after the settle too. Across all corrected runs on this
  server, 45 of 45 converged. With this timeout every far goto ends 24–30
  units out, beyond the client's 12-unit adoption window, so the
  out-of-step ending the server's authors estimated at about 20% did not
  occur. That is an observation of this timing, not a rate for others.
* **Rate limit.** The smallest gap between corrections with no accepted
  sample between was 1.123 s, and 45–46 rejections per run were held back
  by the limit.
* f44aee1 (`box`) `…185512Z-e2fdee` and b395aee (`strip`) `…185623Z-586a3b`
  still pass. The five journeys pass on 98fc209: `…185703Z-fad8dd`,
  `…185741Z-d92526`, `…185841Z-b983dc`, `…185919Z-94a937` and
  `…190018Z-57921d`.
* **Regression of the unchanged journeys on 98fc209** (Stack 81204c2,
  `20261129T181618Z-acdefa` … `…182249Z-592f33`, against f44aee1): no
  `position_corrected` line and no rejection appeared, and every
  non-movement server line is identical. One new move/stop shape (`…78642f`)
  matches f44aee1's rule model exactly for what the client sent, so it is
  send timing. The census (`…182718Z-fb82bf` against `…182757Z-56fa4d`, and
  `…182835Z-3c7783` against `…182935Z-a66c8c`) shows kill-and-respawn
  identical. Routine differs only by one sample (13 against 12 server
  packets: the echo of the extra accepted sample).

A rest's wire z may differ from 3.125 by float noise of the client's
collision floor (live 3.1249924); `GROUND_Z_NOISE` (0.01) bounds that.

Not reachable on the strip profile: a 30–60 unit goto (the strip). Not reachable on either:
`blocked` (no obstacle on the strip or the field's goto paths), `fell` and
deep drops (flat ground), water, server corrections during a goto (the
server never corrects), and death during a goto (nothing attacks the
player). Not covered: a camp started mid-air (f44aee1 rejects samples as
`camp_in_progress` until it ends); it was optional and is left out.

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
before it. The server's melee_hit lines after the attack pair with the player's hits by order
(this server logs no misses), and the one for the named swing must carry its damage. A 500 ms renewal waits `applied_local` (local: nothing on the wire). Its lease expiry waits on an `attack_lease_expired` event leaf, `after` a cursor read before the renewal's PUT, timed against the client's `OP_AutoAttack 0`. Then `attack_on` false, `attack_off` `terminal`, and sit and stand: `terminal` plus `/self/sitting`. Posture is timed against the client's own send record (client-reported, mapped through `clock_ms` within one round trip), because the observer does not decode it. The server must log a `melee_hit`. |
| `wait_timeout` | A state-leaf wait with a 500 ms timeout returns `timeout`, and its `notes` say state leaves are level-triggered. The route's own `at_ms`, against the CLI's start mapped to the client clock (`clock_ms`, within one round trip), must be at least 500 ms, and so must the CLI's wall time. Both overstate the wait by the CLI's spawn, connect and body read, so a 500 ms wait the guest POSTs itself must also take at least 500 ms from the end of its request to the end of its reply. |
| `wait_limit` | 16 `ctl wait`s are parked (16 established connections to the API port). The 17th exits 4 with `wait_limit_reached`. Killing the 16 frees every slot: 16 new waits (8 s) all connect and stay pending while a 17th again exits 4 with `wait_limit_reached`, then each exits 0 with `timeout`. Every started CLI is reaped and its output scanned, also when a start fails. |
| `wait_cli` | `ctl wait` exits 0 for `satisfied`, `timeout` and `impossible` (the first goto `completed` with `blocked`). It exits 2 for a predicate that is not JSON, for `--timeout-ms` 0 and 120001, and for a missing predicate. It exits 4 with `invalid_predicate` for the refused pointer `/clock_ms`. |
| `wait_report` | Every wait's timing is recorded, `ctl stop` ends the session, and the leak scan of `ctl_redaction` (every CLI output, `ctl wait`'s and the 16 killed ones' included) finds nothing. No wait is flagged, apart from `before_wire_consequence`. |

Not covered: a `gap` result (it needs more than 65 536 events between two
reads), and an evicted receipt.

**`run --parked-waits 16`** (any variant with the journey's own client:
`routine`, `kill-respawn`, `motion`; either evidence mode; only 16, the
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
