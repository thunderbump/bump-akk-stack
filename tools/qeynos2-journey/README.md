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
- `--clients 2`: two players on two accounts in the zone at once (central-enys, for central-obxs); see
  [Two clients](#two-clients-central-enys).
- `--kick`: Kick during the fight (central-k2i1, for central-kjew); `--target-change`: switch to the other rat
  mid-fight, clear the target and target the rat again, without a new `/attack on` (central-k2i1, for
  central-dhsr). See [Kick and target change](#kick-and-target-change-central-k2i1).
- `--clients 2 --shared-fight`: both players fight the same NPC, and an NPC respawn reaches one of them mid-entry
  (central-0kxp, for central-166k); see [Two clients, one fight](#two-clients-one-fight-central-0kxp).
- `run --variant routine`: saving across a server restart (`restart`, then `relog` at the saved pose), on the
  headless client.
- `compare`: the byte-level, per-opcode comparison with native, against bump-eqemu-rust's
  `native-differences.json`, for changes to the wire bytes. It compares routine transcripts (Rust against two native
  ones); see [Native comparison](#native-comparison). Since central-trsp native's routine rolls loot too: its
  spawns and `OP_WearChange` carry rolled loot; rows for them belong in `native-differences.json` until the Rust
  port matches.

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
headless client can go, is central-90mp. The headless journey's client-api evidence mode has been removed.

## Older client pins

Routine runs against Rust 4056f6e (`05e6144d…`) on 2026-11-30, using observer evidence:

| Client | Routine |
| --- | --- |
| eb68b87 (routine pin) | PASS `041735Z-309ae1` |
| 74394d3 | PASS `041915Z-6043b3` |
| d034b7e | PASS `042055Z-8108d6` |

## Run

```sh
scripts/qeynos2-journey run \
  --server BIN --server-revision FULL_SERVER_SHA \
  --client /abs/eqoxide-headless --client-revision FULL_CLIENT_SHA \
  --maps /abs/dir-with-qeynos2.map-and-qeynos2.wtr
```

The script hashes every input and records those hashes. The server and client
binaries are kept once in `inputs-store/<sha256>` beside the runs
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
binary SHA-256 `76c7d51109020c95015916c428a73d0658f5867775fd42855bb42392097e19b8`.
Both this client and the previous routine client
`4e01bd7345576ef511e86f928a5015eeed828653` implement the launcher contract below
(`launcher_contract: true`).
fb883ca (binary `e95528a7…`) was the first client with `goto`, `face` and `jump`.
It and ca15a39 (binary
`d9ac239ec71e5d08cc611d51ff249e1b3d85963714af5934b3483b59c67551bc`) are
historical, along with a297c1a (binary
`a946b53487819d8f84c87dbec09d642850fb7e162b492f6c713ce948fc7e159c`) and ab56712
(binary `a58dcdcdec6130e36b19192b745b337fd753ae02fb98eebc5f36e57b9ef9cb6b`).
Until central-3ohd the older client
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
pin move is planned.

Server move to f44aee1 (2026-11-29), client fb883ca, Stack a9dcfe6.
The routine runs on f44aee1 were compared with runs on b395aee.

* **Every server line other than the movement samples is identical** across
  the routine runs on both servers. The 22 lines cover entry, target, melee,
  camp and logout.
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

Runs: f44aee1 `20261129T170855Z-c0877b` and `…171211Z-4c2a6b` (observer routine).
b395aee `…171528Z-a7db21`,
`…165743Z-54bd63`, `…171606Z-8a99b8`, `…165821Z-cc7ec5`, `…171706Z-d35ac3`,
`…165921Z-7dedff`, `…171744Z-fb5855` and `…165959Z-217105`.

Qualification on merged c2d8454:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T214119Z-685354` |
| Motion, observer | `…214441Z-875174` |

Qualification runs for 4e01bd7 on Stack 0d705ee: `…190812Z-4ec048`, `…190851Z-a4eee2`,
`…190951Z-3db76c`, `…191029Z-6e77cf`, `…191127Z-ffe3f9`, and motion
`…191130Z-eaabbd`, `…191313Z-61e683`.

Qualification on merged d09feeb:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T162323Z-9b8df0` |

The observer routine run with the session-end check passed on Stack de8eca7:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T050154Z-969333` |

The run records the flag false and `transactions_blocked_by`
null before camp, during camp and before the relog's logout. a297c1a has no
`transactions_blocked_by` and was not run with the check.

Qualification on merged ba3f8c3:

| Journey | Run |
| --- | --- |
| Observer, routine | `20261129T044733Z-2e143c` |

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
`~/.local/state/eqemu-rust-journey/builds/`. With `build-server --patch FILE`,
the patch is applied to the export before building. `build.json` records its
path and hash and records the unit test exit as `test_exit` without withholding
the binary.

## Native baseline

The pinned native server is the reference for the Rust port (central-yzof).
Native binaries pinned in `fixture.NATIVE_RELEASES` run in this container.
A candidate native build uses the pinned release's builder image and recipe,
`build-native-release.sh REPO COMMIT OUT` in this folder;
its hashes become the pin on the PR branch that moves it, it runs from that
branch, and that PR's review covers the pin with its proof runs (central-6480).

The spec is bump-EQEmu `3486590`: `bf50825` plus two exit fixes on `spec/bf50825` (central-jlnx). `bf50825`
aborted at exit with heap corruption in two ways. Its SIGTERM handler tore the zone down in signal context, so a
signal that landed mid-tick left the tick writing freed NPCs; PR 121 tears down at the next tick boundary. At
`exit()` the thread-local event loop was freed before the static world connection closed its handles on it;
PR 123 leaks the loop when handles remain. Nothing else differs, so source citations to `bf50825` elsewhere in
this README hold for `3486590`, except line numbers in `zone/main.cpp` and `common/event/event_loop.cpp`.
It is built with `bf50825`'s release recipe (the October 30 builder image, `RelWithDebInfo`). Its binaries and
`release-manifest.json` are in `~/.local/state/eqemu-rust-journey/native-releases/34865907d/`. `bf50825` stays in
`fixture.NATIVE_RELEASES` for the runs and references recorded with it.

```sh
scripts/qeynos2-journey prepare-native \
  --bin ~/.local/state/eqemu-rust-journey/native-releases/34865907d/bin \
  --source-repo /abs/bump-EQEmu --source-commit 34865907d684df571c568948730f2ddadf520fe3 \
  --db ~/.local/share/eqemu-upstream/private/production-source.sql.gz \
  --quests ~/.local/share/eqemu-upstream/state/server/quests \
  --perl-image sha256:567ab88c5e9fb6632b0b3d8fd94d71083deb72aa1d7896af510d48ff256e2090 \
  --output ~/.local/state/runs/bump-akk-stack/<run>/bundle-3486590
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
its `guest_verdict`. The dump is the eqemu-upstream production export at
schema 9328/9055/0, which matches `common/version.h` in `bf50825` and `3486590`. It holds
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

* Qeynos2 and the Hills carry their full spawn content under a shared fixture: every NPC stands still, never
  aggroes, casts nothing and no NPC quest script runs (central-w70t; see
  [Populated zones](#populated-zones-central-w70t)). The journey's rats are spawns 10863 and 10865.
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

Native has no typed trace, so its milestones check outcomes only
(`fixture.NATIVE_VARIANTS`):

| Milestone | Passes when |
| --- | --- |
| `server_start` | The dump imports at the expected schema. World connects to loginserver and the zone to world. |
| `entry` | The client is Ready in Qeynos2 with the pinned geometry, spawned at the seed XY. |
| `move`, `stop` | The client's update is on the wire, and it rests west of the seed. |
| `target` | The client's target is the fixture rat. |
| `hit` | A player `OP_Damage` on the rat is on the wire. A miss (damage 0) counts. |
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
to `inputs/hold.json` and deletes after the run. A sealed hold with `--second-account` (central-enys) also writes
`inputs/hold2.json` for a second client: account `stockcap2`, character `Clientcd`, also deleted after the run.
Native's guest seeds `Clientcd` with a second headless login (`client0-seed2`) before the capture starts; the ready
line adds `hold2`. The Rust guest adds that account as the second username/password pair of the server's
credentials file (account 2, which plays the `Clientcd` the Rust fixture seeds; central-obxs). Rust servers
before central-obxs refuse a two-account file. Native gives clients the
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
included, is capped at 4 GB memory (6 GB with `--second-account`) and 1024 tasks. Images loaded into the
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
The harness sets the others too (central-w70t): native's content SQL gives every spawn in both zones path grid 0
(none has a roam box), and the rat type FleeingImmunity, and the Rust
server's NPCs never path or flee.

### Scripted stock client (central-35hv)

`stock-run` is the stock RoF2 client in one command. It does four things:
1. starts a sealed hold, native or a Rust build;
2. joins one client container to the hold's namespace;
3. plays a fixed session: log in, sit, stand, run, walk, click a_large_rat003 (spawn 10865), `/attack on`, kill, loot the corpse, camp, back to
   character select, then leave for server select. With `--relog` it first plays a second round, the log-back-in
   path (central-expg, Brian's session G): Enter World again at the camp position, target the respawned spawn 10865
   with F8 (nearest NPC, which sends `OP_TargetMouse` as a click does), kill it, loot its corpse, camp again;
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

`--client`, `--client-revision` and `--maps` default to the fixture's pinned eb68b87 headless client and the pinned
maps in `~/.local/state/eqemu-rust-journey/maps`. Native's hold logs the headless client in once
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

It also makes the second client's instance, `stock-client/client2/` (central-enys), from the first: its own
`game/` (the archives `.eqg .s3d .mp3 .zon .pfs`, 7.8 of 9.1 GB, hardlinked to the first copy, which the client only
reads; every other file copied, so what the client writes stays in its own copy), Clientcd's layout files (the same
two files under the second character's name), its own `pristine/`, a copy of the first's Wine prefix and its own
home. `prepared.json` records it under `client2`. It is remade on every `stock-prepare`.

**stock-run**, one command for both servers:
- **The hold:** `run --variant hold --sealed` with the copy as `--stock-client`, so the manifest hashes it.
- **The client:** once the hold is running, `stock/session.sh` runs in a container on the hold's daemon with
  `--network container:HOLD`, `--cap-drop ALL`, 1536 MB, `--cpus 16` and the hold's label. It reads the account
  from the hold's `hold.json`, read-only.
- **Sealed check:** before Xvfb or Wine starts, the session records the namespace and refuses (exit 3) unless the
  only interface is `lo` and there are no IPv4 routes.
- **No LaunchPad:** `eqgame.exe patchme` is started directly; LaunchPad.exe never is.
- **Screen steps:** clicks are by position, for the 1024x768 default UI. Enter World is retried until the client
  logs `Zone Connect`. At character select, the session tries Quit up to three times, waiting up to 5 s
  after each click for `Quitting normally`.
- **Tied to the fixture:** after a 1.2 s run and a 1.5 s walk, the click at (602, 500) lands on spawn 10865
  (a_large_rat003; a_large_rat001 before central-w70t). The populated zone left it unchanged: no NPC stands between.
  Any change to the seed, the rat or the window needs those numbers measured again from `07-before-click.png`.
- **The fight**, in each round: after `/attack on`, each "too far away" line triggers a 0.3 s forward tap, and each
  new "You cannot see your target" (a tap carried the client past the rat; central-iezo) a 0.3 s back-up tap, at
  most 12 in all. The fight ends on "You have slain", when the rat leaves the target window, or at `--fight-cap` (90 s).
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
  - without the large-address-aware flag: black screen in 3 of 7;
  - with it (`stock-prepare`'s default): 0 of 15. One of the 15 (`20261203T005802Z-native`) failed another way:
    a single Quit click went unanswered on a live character select. That run predates the retries (central-g7o3).

  It is a known limit of the Wine/lavapipe harness (Brian, 2026-12-03). The first return to character select has
  never failed (more than 30 runs). So `stock-run` stays one round by default and the log-back-in round is opt-in
  (Brian, 2026-12-03: a player seldom logs straight back in).
- **A dead client:** the session keeps `eqgame.exe`'s exit status. When a step is not reached and the client has
  already exited, `summary.txt` ends `result=fail step=client_exited exit_status=N at=STEP` (139 for the crash
  above), where STEP is the step that was waiting. A client that is still running fails at the step itself.
  Three Quit clicks without `Quitting normally` produce a FAIL at `server_select`.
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
  (two for `--relog`), and only such references are compared and listed. Copy a passing run's `output/evidence/transcript.jsonl`, `output/evidence/spawn-roster.json`,
  `output/evidence/loot-roster.json` and `manifest.json` into `stock-client/references/RUN_ID/` (every
  `references*` folder alike). All references in a folder must carry the same rosters; stock-run refuses a missing
  or differing one. The references are three two-round
  native runs in the populated zones ([Populated zones](#populated-zones-central-w70t)), so they serve one-round
  runs too. Before central-w70t they were the 2026-12-02 runs `222211Z-403bc5`, `223303Z-2c942d` and
  `225007Z-c90a62` (now in `references-retired/pre-w70t/`).
- **Exact**, where all references agree (the death set leaves out the aggro meter's timer packets,
  `OP_AggroMeterTargetInfo` and `OP_AggroMeterUpdate`: in 1 of 6 populated native deaths the tick joined it):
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
- **Facing (central-k2i1, for central-yzof.16).** The first server `OP_Damage` involving the target after attack-on
  marks engagement. Within 1 s the NPC must face the player's latest position to within 2 heading units per 512-unit
  circle. Its last update through death must also meet that heading bound. Each hit by the NPC must carry its latest
  announced heading, including updates from zone entry, and each hit after the turn must face the player within the
  same bound (native's swing in the turn's own tick still carries the old heading). The pre-engagement update count and the distinct combat
  positions (x, y) and motion values (deltas and animation) must match wherever all references agree.
  Across more than 140 native fights in one-client, relog, two-zoning and shared runs and the references, no NPC
  update fell between attack-on and engagement. The turn took 0.016-0.78 s (under 0.3 s in Qeynos2). The final
  heading offset was -1.33 to -0.22 units: `MobMovementManager::FixHeading` (`zone/mob_movement_manager.cpp:1075`)
  truncates the turn to a whole unit. Every hit heading matched, and the 91 hits after the turn in 74 rounds were
  within 1.23 units of the player (review round 1). The Qeynos2
  rat stayed at (-928, 1279) with zero deltas. The combat update count is report-only. Native sometimes sends a
  mid-turn update as the rat settles in z, and sends same-heading pairs every swing round. See native `bf50825`,
  `RotateToCommand` in `zone/mob_movement_manager.cpp` and `FloatToEQ12` in `common/misc_functions.cpp`.
- **Server packet types** that every reference sent and the run did not, per stream, and the reverse. Timer-driven
  types such as `OP_Stamina` depend on session length. The comparison omits those types and the loot-exchange
  packets checked by the [looting rules](#looting-central-6zzx).
- **Reported, not checked:**
  - the hit counts: native's are random;
  - the movement sampling: it follows the client's 20-26 fps;
  - the corpse's lifetime, beyond the `corpse` rule ([Loot](#loot-central-trsp)).
- **Loot** ([Loot](#loot-central-trsp)), in every mode and every zone session, against the rosters alone.

A native run should list no differences.

#### Zoning (central-5xob)

`stock-run --zoning` checks one player crossing a zone line and back (Brian approved zoning, 2026-12-03):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --zoning
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --zoning
```

One client, one login, no `--relog`. The hold is `run --variant hold --sealed --zoning`. Native also runs Qeynos
Hills (`qeytoqrg`, zone 4) as a static zone on UDP 7002, and the transcript records that port as stream `qeytoqrg`.
`--maps` must hold both zones' `.map` and `.wtr` files (`fixture.PINNED_MAPS`, `fixture.ZONING_MAPS`).
The Hills files in `~/.local/state/eqemu-rust-journey/maps` were copied by hand from the akk-stack server's maps
install (`server/maps/base/qeytoqrg.map` and `server/maps/water/qeytoqrg.wtr`, git-ignored; Akkadius/eqemu-maps
1.0.2).

The flow, read from native's `zone_points`, the pinned maps and their water maps (`.wtr` zone-line regions), not
guessed:

| Choice | Value | Why |
| --- | --- | --- |
| Neighbour | Qeynos Hills (`qeytoqrg`) | It joins Qeynos2 by a zone line. |
| Zone line out | Qeynos2 north line: a region over the whole width at y >= 1399.5 (`qeynos2.wtr`). Zone point qeynos2 #9 lands the player in the Hills at (x kept, -220, 4). | It is the line nearest the hunting area, and it keeps x, so the arrival follows from the crossing. |
| Start | Qeynos2 (-625, 1300, 3.125), heading 0 (north). A separate fixture: native's `start_zones` row in a zoning hold; on Rust a pre-written `state/clientab.pose` (`qeynos2-pose-v2 Clientab 2 -625 1300 3.125 0 0`), which Rust main loads. The seed pose of the other runs is unchanged. | About 100 units of open ground (floor 0, no wall or tree on x -630..-620 in `qeynos2.map`) to the line: a straight 3.4 s run. x -625 sets the Hills arrival beside a usable mob (next row). |
| Path | Hold Up (run north) until the client logs its next `Zone Connect -- 0`, then release (`CROSS_CAP`, 20 s). | No turning or aiming: the line covers the whole width. |
| In the Hills | Arrive at (-625, -220, 4) facing north. F8 targets spawn 4451 (entity 130, NPC 4024, level 3, its spawngroup's only entry; a_large_field_rat with a suffix that varies per run since central-w70t), 91 units straight ahead; the red target bar and native's `OP_MobHealth` show it. | The Hills arrival mirrors Qeynos2: spawn 10865 is 85 units straight ahead of the seed. central-iezo can play the routine (sit/stand, run/walk, target, melee, camp) from here. At the seed's x the nearest Hills mob is a level 10 will-o-wisp immune to unenchanted melee. |
| Hills content | Since central-w70t the full spawn content under the [populated-zone fixture](#populated-zones-central-w70t); FleeingImmunity, damage 1/1 and 11 HP for NPC 4024. Its shared loottable 5283 rolls 1000–1999 copper (avgcoin 0), yielding one platinum plus change in every zoning hold (bf50825 `zone/loot.cpp:76-113`). The zone stays awake when empty. Same faction (38) as the Qeynos2 rat. | Identical on both servers. Before central-w70t only spawn 4451. |
| Return | Hold Down (back up south) until the next `Zone Connect -- 0`: the Hills line is y <= -351, and zone point qeytoqrg #1 lands the player in Qeynos2 at (x kept, 1395, 4). | Backing up needs no turn. |
| End | Camp in Qeynos2, then Quit to server select, as the one-client run does. | The logout set and the return to character select are checked as before. |

Spawn 4326 (a field or giant field rat, by roll) is 87 units from the arrival, 4 nearer than 4451 but behind the player; F8 picks 4451 in front (central-w70t native runs).

- **Status:** `PASS` when the session reached every step, the hold passed, the zone sessions were Qeynos2, the
  Hills, Qeynos2 (`path`), both crossings got native's success reply to the right zone, and the last session camped.
- **Comparison** (`stockcompare.compare_zoning`), against `stock-client/references-zoning/` (promoted by hand; a Rust
  run refuses to start without one; the current ones are listed under
  [Populated zones](#populated-zones-central-w70t)). Rules from native runs 1-3 (`20261203T202436Z-4a111b`, `202822Z-ebcd8d`,
  `203158Z-8644a9`), which agreed on all of these:
  - exact, where every reference agrees: the path; per session, the client's `OP_ZoneChange` zone, the server's
    whole reply (destination zone, success 1, no position), the target's name and native's health reply, the camp;
    the start pose (session 1's first position) and each arrival's y and z (-220, 4 in the Hills; 1395, 4 back
    in Qeynos2); the start's z may be one 1/8 step lower (central-iezo); the logout set; the login and world disconnects answered;
  - the entry profile per session (central-4ahh, for central-lhyc): `OP_PlayerProfile`'s level (byte 22), `cur_hp`
    (byte 948) and endurance (the u32 12 bytes before the 64-byte name's length field), from bf50825
    `common/patches/rof2.cpp` `ENCODE(OP_PlayerProfile)`. The level exact where every reference agrees, and the max
    HP of the first own `OP_HPUpdate` after `OP_ClientReady` (`ready_max_hp`: 31 at level 1, 58 at level 2). HP and
    endurance after a crossing are what the previous session last told the client in its own `OP_HPUpdate` and
    `OP_EnduranceUpdate` (`profile_hp_carried`, `profile_endurance_carried`), because the fight's damage is a roll;
    on the first entry, exact where every reference agrees (31 HP, endurance 0). In the exploration run
    (`20261204T190405Z`) the return carried 35 of 58 HP and 43 endurance, the Hills' last values. Each is its own
    check, so a varying HP never hides the level. When every reference's level is higher than its first
    session, compare each agreed field in the RoF2 body: level1 (byte 23), unspent skill points (u32 at 940),
    each of the 100 u32 skills (count at 4612, array at 4616), exp (u64 at the name length field + 202), and
    level3 (u32 at body length - 1046). Single-client zoning stays at level 1;
  - `profile_coin_carried` compares each entry after the first with that character's previous entry plus
    every successful server `OP_MoneyOnCorpse` in the previous session. Native credits platinum, gold,
    silver and copper separately (bf50825 `zone/corpse.cpp:1292-1298`, `zone/client.cpp:2933-2959`).
    The profile stores four little-endian u32s at byte 13269, immediately after the buff count at 9905
    and 42 records of 80 bytes (bf50825 `common/patches/rof2.cpp:2761-2809`). Each server's own roll
    determines its expected balance.
  - bounded: the zone-change reply within 1 s (native 7-33 ms); each arrival's x within 1 unit of the x the client
    crossed at (native: the crossing x on the 1/8 grid, -628.125 after backing up from -628.2); camp to logout
    29.5-30.5 s; character select within 2 s of `OP_Logout`;
  - server packet types per stream (login, world, zone, qeytoqrg) that every reference sent and the run did not,
    and the reverse, without the timer types;
  - reported, not checked: where the client sends its `OP_ZoneChange` from and the coordinates in it (the client's
    own zone-line data: it asks for y -340 in the Hills; native uses its zone point's -220).

#### Two clients (central-enys)

`stock-run --clients 2` checks concurrent players from two accounts (central-obxs, Brian, 2026-12-02):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --clients 2
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --clients 2
```

- **The hold:** `run --variant hold --sealed --second-account`: a second login (`stockcap2`, character `Clientcd`,
  seeded by native) in `hold2.json`, and a 6 GB unit for two 1536 MB clients.
- **The clients:** two containers join the hold, each with its own instance (`stock-client/` and
  `stock-client/client2/`), Xvfb display (:99 and :100: X's abstract socket belongs to the network namespace
  they share) and `/out` (`client/`, `client2/`). Both run the sealed check. `--cpus` is per client.
- **The session:** the first client logs in as before and enters the zone. The second launches only once the first
  is in the zone. Each then waits for the other in the zone, targets the nearest NPC with F8 (both get
  spawn 10863, a_large_rat001), waits for the other's target, and exits. No fight and no camp. They meet through files in a
  shared `barrier/` folder (`CHARACTER.zone`, `.target`, `.failed`); a client that fails touches `.failed`, so the
  other stops waiting.
- **One transcript per client:** `transcript-Clientab.jsonl` and `transcript-Clientcd.jsonl` beside the report,
  split from the hold's (`stockcompare.split`, also used by the two-zone run below):
  - a zone session (Qeynos2 or the Hills) belongs to the character its `OP_ZoneEntry` names;
  - a world session belongs to the one character whose name its bodies carry (native's `OP_SendCharInfo`,
    `OP_EnterWorld`, `OP_ZoneChange`). Zoning opens a world session for each crossing;
  - a login session belongs to the named world session it hands over to, or that hands over to it when the client
    quits to server select, within 2 s (native 0.2-0.7 s);
  - otherwise, as before central-iezo: login and world sessions that start before the first client's zone session
    are the first client's, the rest the second's (the second launches only after the first is in the zone).

  Rows without a checked CRC are the native seeds' leftovers and in neither. All two-client transcripts recorded
  before central-iezo (3 native references, 15 runs) split exactly as under the old rule.
  Each session ends at its client's last packet (Brian, 2026-12-03), plus 0.1 s for native's answer to a final
  `session_disconnect` (central-iezo's clients quit cleanly): what the server sends after that reached a client that
  had exited, such as native's world-shutdown kick (`OP_GMKick`, `OP_SimpleMessage`) when the hold
  stops. References and runs are cut the same way.
- **Status:** `PASS` when both sessions passed, the hold passed and each client was sent the other's spawn under
  the ID the other client's own `OP_ClientUpdate`s carry (`peer_seen`: the live client, not a stale spawn).
- **Comparison** (`stockcompare.compare_two`), per client, named `CHARACTER.check`, against `stock-client/references-two/`
  (promoted by hand as above; a Rust run refuses to start without one):
  - exact: one zone session; `peer_seen`; the target's name and native's `OP_MobHealth` reply, where every
    reference agrees;
  - the server packet types per stream that every reference sent this client and the run did not, and the reverse,
    without the timer types.
- A Rust server before central-obxs refuses the two-account credentials file, so the hold fails at its start.
  Before the guest wrote the second account (`20261203T062343Z-rust-two`, Rust edee725), the login
  server refused it ("username and/or password were not valid"): the second client failed at
  `charselect`, the first at `peer_zone`, and the report listed both clients' peer and target checks and the second
  client's missing login, world and zone packet types.

#### Two clients in two zones (central-iezo)

`stock-run --clients 2 --zoning` plays the routine with the two players in different zones at the same time (Brian,
2026-12-03: "do what we currently do in the current zone, just with the move to the zone, then proceed from the
zone-in point"):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --clients 2 --zoning
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --clients 2 --zoning
```

The hold is `run --variant hold --sealed --second-account --zoning`: both accounts, Qeynos2 and the Hills, a 6 GB unit.

| Decision | Value | Why |
| --- | --- | --- |
| Who zones | Clientab crosses to the Hills; Clientcd stays in Qeynos2 at the seed pose. | Clientab already has the zoning start (central-5xob); Clientcd's run is the one-client run unchanged. |
| Clientab's start | (-625, 1300, 3.125), heading 0. Native: both characters are created at the seed by the shared `start_zones` row; after both seed clients exit, the guest writes Clientab's `character_data` x, y, z and heading and checks them (`seed_character`, `zoning_start` evidence). Rust: the `state/clientab.pose` the zoning hold already writes. | Native's `start_zones` applies per class, race and deity, so it cannot start two identical monks in two places. The one-client `--zoning` hold keeps its `start_zones` row. |
| Order | Clientab logs in and enters Qeynos2 first; Clientcd launches only then (`AFTER_PEER`), enters, and plays the routine. | Both players are in Qeynos2 together, so each is sent the other's spawn (`peer_seen`). |
| Stagger | Clientab waits in Qeynos2 for Clientcd's `/attack on` (`barrier/Clientcd.attack`), then crosses (hold Up until the next `Zone Connect -- 0`, as in central-5xob). | Clientab zones while Clientcd fights; Clientab's routine in the Hills then overlaps Clientcd's kill, camp and quit. In native run 3 Clientab crossed 1.6 s after Clientcd's attack and was in the Hills 11 s before Clientcd's kill. |
| Clientab's routine | From the zone-in point (-625, -220, 4), facing north: sit, stand, run 1.2 s, walk 1.5 s, F8, `/attack on` to the kill; then the return below; camp in Qeynos2, Quit to server select. | The one-client routine from the zone-in point. F8, because the click position is measured only for Qeynos2's spawn 10865; the Hills rat is 91 units ahead (F8 picks it in the populated Hills too). |
| Clientcd's routine | The one-client routine: sit, stand, run, walk, click spawn 10865 at (602, 500), fight, camp, Quit. | Same seed, same rat, same layout files. |
| Hills rat | Spawn 4451 (only spawn until central-w70t), held still, FleeingImmunity (central-5xob), and now damage 1/1 and 11 HP (`ZONING_FIXTURE`), in every zoning hold. The Rust export applies the same (bump-eqemu-rust central-4s69). | The Qeynos2 rat's rules. With the dump's 39 HP, the level 1 monk missed half its swings on the level 3 rat and left it at 3 HP after 65 s (native run 2, `20261203T234626Z`); the near-empty health bar read as a despawn and the client camped mid-fight. |
| Return after the level-up (central-4ahh, for central-lhyc) | The kill brings Clientab to level 2. It then waits until Clientcd is back at character select after its camp (`barrier/Clientcd.camped`), backs up south over the Hills line (hold Down until the next `Zone Connect -- 0`, `BACK_CAP` 40 s) and arrives in Qeynos2 at (x kept, 1395, 4), as `--zoning`'s return. It camps there. | Brian asked for a step after the level-up that zones back or relogs. Zoning back reaches the same zone-entry profile with no third character select for the client, where the known lavapipe crash happens, and takes about 20 s instead of a 30 s camp and a log-in. Waiting for Clientcd keeps the return from meeting the other player, so Qeynos2's second session is the same in every run. In the exploration run (`20261204T190405Z`) the return took about 20 s from about 80 units north of the arrival. |
| Fight end | The "target gone" check reads the health bar's first 6 pixels, not the whole bar, in every mode. | An 11 HP rat at 1 HP (9%) left the whole bar's mean below the threshold: Clientab took it for a despawn, camped mid-fight and the camp was abandoned (native run 5, `20261204T000743Z`). The first pixels stay red to the last hit point and read -0.03 to -0.06 with no target. |
| Clicks | Hover 0.4 s and hold 0.3 s (was 0.25 s and 0.12 s), in every mode; the routine's target step is tried up to 3 times until the red target bar shows. | Two clients share the CPU: in zone Clientcd ran at 10-12 fps and its single rat click sent nothing (native run 1, `20261203T234136Z`); at 5 fps character select its Quit press went unanswered (run 2). |

With `--clients 2 --zoning --relog` (central-6uof), Clientab enters Qeynos2 a fourth time after
camping at level 2. Its first position must be within one unit in the horizontal plane of its last
position before camp. The fourth entry gets the same level-up profile checks as the third.
Clientab camps again without fighting and quits. PASS requires this fourth session and its camp.
Use `stock-client/references-two-zoning-relog/` for this combination.

- **Status:** `PASS` when both sessions passed, the hold passed, each saw the other in Qeynos2 (`peer_seen`), the
  paths are Clientab `zone, qeytoqrg, zone` and Clientcd `zone`, Clientab's crossings got native's success replies to
  the Hills and back to Qeynos2, and each client's round killed its rat within the cap and logged out.
- **Comparison** (`stockcompare.compare_two_zoning`), per client (`CHARACTER.check`), against
  `stock-client/references-two-zoning/` (promoted by hand; a Rust run refuses to start without one):
  - the round under the one-client rules (`round_checks`): Clientab's fight in the Hills with its camp, logout and
    return from the last Qeynos2 session (the sequence runs from the Hills target to that logout); exact sequence,
    target reply, attack on, death and death set, experience, logout set where every reference agrees; kill within
    the cap, attack off within 1 s, camp to logout 29.5-30.5 s, character select within 2 s;
  - each zone session under the zoning rules (`zoning_session_checks`): the start pose, the crossing's zone and whole
    reply, the reply within 1 s, each arrival's y and z, x kept within 1 unit, and the entry profile's level, HP
    and endurance. In Clientab's third session every reference shows a level-up since the Hills, so the
    entry-profile checks above also compare level1, points, each skill, exp and level3. All 14 native level-up
    runs agreed on level 2, level1 2, 10 unspent points, skill 9 (Bind Wound, u32 at 4652) at 1, exp 1688,
    and level3 2. These include references `20261204T233355Z-b47936`, `20261205T000719Z-c09a6e` and
    `20261205T004059Z-cc21ea`, plus eleven other runs including `20261204T190405Z`;
  - the path, `peer_seen`, the login and world disconnects answered, and server packet types per stream (login,
    world, zone, qeytoqrg), without the timer types.
  - the stagger, measured (`stagger`): Clientab's `OP_ZoneChange` request falls between Clientcd's last
    `OP_AutoAttack` on and its target's `OP_Death`; the status requires it too.

  Rules from native runs 3, 4 and 6, the references until central-w70t (`20261203T235456Z-3c2ccc`, `20261204T000145Z-4ae591`,
  `20261204T002427Z-b25d0e`), which agreed on all of these. Each compared with the other two lists no differences:
  - both clients: the whole sequence from the target to the logout set, the death set and its `OP_ExpUpdate`, the
    start pose (-625, 1300, 3.125) and (-925, 1194, 3.125), login and world disconnects answered. The start's z
    is the client's own first update and may be one 1/8 step lower: acceptance run 3 (`20261204T004314Z`) sent 3.0
    for Clientcd, as did 5 of the 63 first updates at the seed in the hold transcripts of the native stock-runs on
    disk on 2026-12-04 (`FIRST_Z_STEP`, also for `--zoning`'s start). Arrivals stay exact: all 22 were z 4.0;
  - Clientab: the crossing reply in 21-33 ms, the Hills arrival at (-625, -220, 4); its kill brings level 2, so its
    death set adds `OP_SkillUpdate`, `OP_LevelUpdate`, `OP_SpawnAppearance` and the tribute packets;
  - the stagger: Clientab asked to cross 3.9-4.3 s after Clientcd's attack on and 8.1-13.8 s before its kill;
  - bounded, as in the one-client run: kills 12-42 s, attack off 0.19-0.35 s, camp to logout 29.97-30.05 s,
    character select 0.78-1.14 s after `OP_Logout`.

  With the return after the level-up (central-4ahh), the references are the native runs `20261204T195940Z-84552b`,
  `201218Z-fa03a7` and `202448Z-029f17`; each compared with the other two lists no differences, and so does a fourth
  native run (`20261204T190405Z`). In all four, Clientab's third session entered at level 2, with the HP and endurance
  the Hills had last sent (35/43, 33/42, 31/42, 33/42) and max HP 58 at its ready.

#### Two clients, one fight (central-0kxp)

`stock-run --clients 2 --shared-fight` has both players fight the same NPC, and reaches a mid-entry case: an NPC
respawn that happens while one player is between its `OP_ZoneEntry` and its `OP_ClientReady` (Brian, 2026-12-04,
for central-166k):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --clients 2 --shared-fight
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --clients 2 --shared-fight
```

The hold is the `--clients 2` hold (`--sealed --second-account`). Not with `--zoning` or `--relog`. The flow, from
the native runs (the measurements are from the populated-zone native runs on disk and the shared-fight native
runs 1-6, `20261204T083151Z`, `083908Z`, `084505Z`, `085308Z`, `092432Z`, `093637Z`, as the flow was settled, and
the three references, which play it as below):

| Decision | Value | Why |
| --- | --- | --- |
| NPC | Spawn 10865 (a_large_rat003), the one-client routine's rat. | It is straight ahead of the seed. Spawn 10863 is nearer the seed (10 units), but 90° to the left (west, the player faces north), and the stock script has no reliable turn. |
| Targeting | Both clients: run 1.2 s, walk 1.5 s (the routine without sit and stand), then F8, checking the red target bar, up to 3 tries. | After the walk the player is 29-32 units from 10865 and 54-57 from 10863 (native transcripts), so F8 picks 10865. No click: with both players on one path, the other's body could block the measured click at (602, 500). |
| Solo kill | Clientab targets, waits until Clientcd is at character select, then kills 10865 alone; it writes the chat log's "You have slain" second to `barrier/Clientab.slain`. | The respawn of a kill is the only server event with a known time (10.1-10.9 s after `OP_Death` on native), and only Clientab can kill before Clientcd enters. |
| Mid-entry | Clientcd sends Enter World 7.0 s after that second (`ENTER_DELAY`). The respawn then reaches it between `OP_ZoneEntry` and `OP_ReqClientSpawn`; the status requires it. | Native, 29 two-client runs: `OP_EnterWorld` to `OP_ZoneEntry` 0.32-0.45 s; the second client's `OP_ZoneEntry` to `OP_ReqClientSpawn` 5.58-6.03 s, then `OP_ClientReady` 30-70 ms later. Enter World at kill + about 7.3 s leaves about 2 s each side; the nine native shared-fight runs had the respawn 1.27-3.02 s after the zone entry. Native holds a packet that needs the connected state until the client's ClientReady (bf50825 `zone/client.cpp:1169`, flushed by `CompleteConnect`, `client_packet.cpp:521`): the respawn's `OP_ZoneEntry` comes after it, its two `OP_ClientUpdate`s before. What the client gets, and when, is checked. |
| Positions | Both close in on the rat at (-928, 1279) by `/loc` before the shared attack, at most 8 taps each. Clientab, after F8 on the respawn (12 s after the kill second), takes 0.05 s taps while below y 1269.5, so it ends in 1269.5-1272.7. Clientcd waits for that, then takes 0.2 s taps to y >= 1268 or until Clientab holds it (a tap that moves under 0.5 units), and fails below 1265.8 (13.6 units). If its first tap moves 0.5-4 units it is still walking, so it toggles run once (held 0.3 s). | Both must swing from the start: in native run 1 Clientcd was still approaching when Clientab killed, so it never swung and only Clientab could land the kill. Melee reach is 14.0 units on both servers (bf50825 `zone/aggro.cpp:1113` `CombatRange`: the larger size, the rat's 7, squared times 4), y 1265.4 on x -925. From y 1276 the rat is too far to the side ("You cannot see your target", native run 6); 1272.8 hit (native run 1). Players do not walk through each other: on one line the second stops 3.1-3.5 units behind where it was last told the first is (native runs 2-6), and Clientab's solo kill leaves it at y 1266.6-1272.8, so Clientab must step into 1269.5-1273 for Clientcd to reach. A 0.05 s tap is at most one frame, 3.2 units. In Rust `20261204T091227Z` the run toggle after Clientcd's walk went unregistered and its taps walked 1.3-4.7 units; only the first tap is checked, since later ones can be partly blocked. |
| Who attacks when | Each touches `barrier/CHARACTER.target`, waits for the other's, then `/attack on`: both start together. | Either can land the final blow, and each sees the other swing. |
| Fight end | "You have slain", or "has been slain by" (the other player's kill: "a large rat has been slain by Clientab!"), or the target-gone check. Neither client sends `/attack off` after a kill: the client stops its own auto attack. | |
| End | Clientcd camps when its fight ends and touches `barrier/Clientcd.camp`; Clientab camps 5 s after that marker (`CAMP_STAGGER`). Each then Quits to server select. (central-4ahh, for central-vvlo.) | The one-client routine's end, staggered. Clientab is then still in the zone when Clientcd's camp completes, and Clientcd is still there when Clientab sits to camp. Without the stagger both camped within 0.8 s of each other (13 native runs), so which client was still connected at the other's logout, and got its `OP_DeleteSpawn`, varied by tens of milliseconds. |

How native shares out the kill (bf50825 `zone/attack.cpp`, `NPC::Death`): `OP_Death` goes to every client and names
the final blow as `killer_id`; the experience goes to the top damager on the hate list (`GetDamageTopOnHateList`,
the final blow's damage included), so the two can differ (native run 3: Clientcd landed it, Clientab got the
experience); every client on the hate list gets its own rest state and extended-target clear (`RemoveFromTargets`).
Native sends no client an `OP_Damage` of the other player's: each sees the other's swings as `OP_Animation`.

The central-0kxp references had each client land the final blow, and the experience go to the other player in two
of the three. Each compared with the other two listed no differences; so did native runs 2-5 of the earlier flows
(`references-retired/0kxp-early-flow/` holds runs 2-4). Run 6 listed Clientab's missing swing: its approach overshot.
Since central-4ahh the references play the staggered camps (`20261204T195401Z-9e831f`, `201912Z-1a3699`,
`203201Z-3ba4ee`); each compared with the other two lists no differences. Of the four native runs of that flow, one
(`20261204T200628Z`) missed the mid-entry window, and so cannot be a reference. Its camps matched the
references. The central-0kxp references are in `references-retired/pre-4ahh-shared/`.

- **Status:** `PASS` when both sessions passed, the hold passed, each saw the other (`peer_seen`) in one zone session,
  both were sent the shared target's `OP_Death` within the fight cap of the later attack on, the mid-entry case was
  reached, and both camped and logged out.
- **Comparison** (`stockcompare.compare_shared`), against `stock-client/references-two-shared/` (promoted by hand; a
  Rust run refuses to start without one that reached the shared kill and the mid-entry case). References are pooled
  by role, not by character, so either client may land the kill:
  - every reference client, exact where they all agree (the fight is read by time from the target, not row order:
    rows sharing a timestamp are not in causal order): the target and native's health reply, one attack on, the
    death, the death set without the experience packets: what follows `OP_Death` within 0.1 s, as a multiset (`OP_Death`,
    `OP_MobRename`, `OP_RestState`, `OP_XTargetResponse`, `OP_DeleteSpawn`; native run 5 sent one client's
    `OP_XTargetResponse` 32 ms late, after the id-0 `OP_DeleteSpawn`), the packets up to 2 s after the death
    (`OP_TargetHoTT`; not the player's own regeneration tick, `OP_HPUpdate`, nor the corpse's `OP_DeleteSpawn`,
    whose timing follows the roll and is the `corpse` rule's), the logout set, no `OP_Damage` naming the other player, the other's swings seen as
    `OP_Animation` with the same actions (05, a monk's swing; counted from the client's target on: the other's first
    swing can come before this client's attack on, native run 5), the bodies of the death set's packets that carry no
    spawn ID (`OP_RestState`, `OP_XTargetResponse`, the id-0 `OP_DeleteSpawn`), attack off and the client's own
    target clear (`OP_TargetMouse` 0) each within 1 s, and the server types per stream (missing: every reference client got it, apart from
    `OP_Damage`, `OP_SimpleMessage` and `OP_AggroMeterUpdate`, which follow the rolls and the role; extra: none did);
  - every reference client, where they all agree: the other player where it is (`peer_position_current`): the last
    position this client was sent for it, before this client's attack on, within 1 unit of the other's own last
    update. Native relays each move (offset 0.0-0.11 units, 4-36 updates after ready); Rust 7d72cf2 relayed none
    after the entry (offset 3.2-8.1), so its Clientcd was held behind a stale Clientab and never reached the rat;
  - the final blow's role (self or the other player): `OP_Death`'s fields and the sequence from the target to the
    logout;
  - the two clients agree on the final blow: one sees its own, the other the other player's (native sends both the same
    `OP_Death`);
  - the experience's role: its packets (`OP_SimpleMessage`, `OP_ExpUpdate`) and `OP_SimpleMessage`'s body; and its `OP_ExpUpdate` body against the
    same character's references that got the experience, when any did (the body is the character's total: Clientab's
    includes its solo kill, 0x75 against Clientcd's 0x3a);
  - exactly one client gets the experience;
  - mid-entry: reached; the respawn before `OP_ReqClientSpawn`; what Clientcd was sent about the respawned rat from
    its `OP_ZoneEntry` to 1 s after its `OP_ClientReady`, by opcode and before or after the ready, as a multiset (the
    last two share a tick, in either order): two `OP_ClientUpdate`s about 3.2 s before it, then `OP_ClientUpdate`
    and the held `OP_ZoneEntry` 20-40 ms after it;
  - per character: the zone-entry spawn list, `peer_seen`, the login and world disconnects answered;
  - bounded: the kill within the cap, camp to logout 29.5-30.5 s, character select within 2 s;
  - the other player's camp (`peer_camp`, central-4ahh, for central-vvlo), per character: the id-masked bodies of
    the `OP_SpawnAppearance`s naming the camper from its sit (its own type 14, value 110, just before `OP_Camp`) to
    its `OP_Logout`, and of the `OP_DeleteSpawn`s naming it after its `OP_Camp`, each exact where every reference
    agrees (with the stagger: both get the sit twice, `0e006e000000`; Clientab also gets `000001`); each sit relay
    within 0.5 s of the sit (native 0.01-0.04 s, 13 shared runs); a delete 0-0.5 s after the camper's `OP_Logout`
    (native 0.01-0.05 s). Native relays the sit in `Handle_OP_SpawnAppearance` (bf50825
    `zone/client_packet.cpp:14815`, `:14848`) and sends the delete when the camp completes (`zone/mob.cpp:5555`);
  - the standing re-send (`standing_resend`, central-4ahh, for central-lzdq), per character. Native sends a player
    that is not moving to the clients near it every 10 s: `OP_ClientUpdate` with zero deltas and animation 0
    (bf50825 `zone/client_process.cpp:115`, `Client::BroadcastPositionUpdate` in `zone/client.cpp:13155`); a
    client's own update is relayed only when its position, deltas or animation change (`Handle_OP_ClientUpdate`).
    A window is a stretch in which the other player's own updates stay at one position, while this client is in the
    zone (from its `OP_ClientReady` to its last packet), at least 20 s long. Checks: at least one window; the
    longest silence in each (from its start, between the updates about the other player, to its end) at most
    10.3 s; the gaps between updates more than 2.5 s after the stop, apart from the first (it may start at this
    client's own entry update), 9.9-10.2 s; those updates motionless and within 1 unit (x, y, z) of the other's own position.
    Calibrated on the 31 native two-client runs on disk on 2026-12-04 (`--clients 2` and shared fight, 62 windows):
    longest silence 8.75-10.04 s, gaps 9.99-10.04 s, and 0-4 relays in the first 2.5 s after a stop. The zone's
    `client_update_range` limit is not reached: the players stand within 50 units of each other.
- **Reported, not checked:** the hit and swing counts; the same-tick packets before `OP_Death` (`death_tick`: with two
  attackers native sends the last swing round in the death's tick, such as `OP_Animation`, `OP_PlayerStateAdd`,
  `OP_TargetHoTT`, `OP_HPUpdate` and the rat's `OP_Damage`; native run 3); the solo kill's death set.

#### Kick and target change (central-k2i1)

Two one-client modes, each a variant of the routine (Brian approved the three combat Beads, 2026-12-04):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --kick
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --target-change
```

Not with each other, `--relog`, `--zoning` or `--clients 2`. The hold is the one-client hold. The facing check
applies to both, as to every one-client round.

| Decision | Value | Why |
| --- | --- | --- |
| Modes | Two new one-client modes. Facing went into the existing one-client comparison (PR #98). | The default flow already has the turn, so facing needed no new steps. Kick and the target change each need steps the default flow does not play, and each serves one Rust Bead, so a gap in one does not hide the other. In one fight they would race: the rat has 11 HP and a hit does up to 8, so a kick can end the fight before the switch. |
| Start | The routine's run, walk and click on spawn 10865 (with sit and stand). | The measured click position; nothing new to calibrate. |
| Kick | Hotbar button 3, the Kick skill already on Clientab's hotbar (`Clientab_nativeq2.ini` `Page1Button3=J30`, skill 30), as Brian used it in session G. | No new layout. |
| Approach for Kick | By `/loc` without auto attack (the shared fight's `approach`): 0.2 s taps to y >= 1262, then 0.05 s taps to y >= 1266, so the player ends in 1266-1269.2. | The kicks are then the player's only damage until `/attack on`, and the "too far away" taps need auto attack. Kick reaches 14.0 units (y 1265.4); a 0.2 s tap moved up to 6.75 units, and from y 1274.1 the client could not see the rat and refused every Kick itself (Rust run `20261204T151904Z`, which sent none). |
| Two kicks | Kick once in reach, then press Kick once a second for 11 s; then `/attack on` to the kill. | The client sends the next Kick only when its own reuse time ends: 8.69-8.74 s after the first on native, so exactly one more goes out. Native's server timer is shorter, so it accepts it: 2 s, `KickReuseTime` 5 - 1 halved by the haste modifier `10000 / (100 + GetHaste())`, where an unhasted client's `GetHaste()` is 100 (bf50825 `zone/special_attacks.cpp:412-420, 615-620`, `zone/mob.cpp:5425-5505`). The chat log lags by seconds, so presses follow a schedule, not the chat. |
| No Kick refusal | None is played. | The stock client refuses a Kick out of reach ("Your target is too far away, get closer!") or within its reuse time itself and sends nothing (native exploration run 1, `20261204T115418Z`). Native's refusals (a silent return out of range, "Ability recovery time not yet met." within the timer; `special_attacks.cpp:403-410`) are unreachable from this client. |
| Switch | `/tar a_large_rat001` (spawn 10863) at the first hit on 10865, read from the target bar: its right end (x 556-561) turns dark once the rat is below full health. | The next swing comes 3 s after the first, and two hits can kill the rat. The chat log lagged 1.7 s in exploration run 1 (`20261204T124934Z`), leaving 1.2 s; the bar is polled every 0.3 s. `/tar` by name, because 10863 is about 85 units behind the player, out of F8's choice and the click. |
| While switched | 7 s with no input. | 10863 is out of reach, so native's swings show as "too far away" messages, one per 3 s round. |
| Clear | Esc, then 6 s. | The client sends `OP_TargetMouse` 0; native then swings at nothing. |
| Re-target | F8: 10865 is the nearest NPC, in reach. Then the fight to the kill with no `/attack on`. | Native swings at the new target on its next round, with auto attack still on from the start. |

**Comparison**, against `stock-client/references-kick/` and `references-target-change/` (promoted by hand; a Rust run refuses to start without one), with the one-client rules and these:

- **Kick (`--kick`, for central-kjew):**
  - exact where every reference agrees: the number of `OP_CombatAbility` requests (2) and their bytes, with the
    target by role (`640000001e000000`: attack 100, skill 30); the player's `OP_Animation` within 5 ms of each reply
    (`010a`, Kick at speed 10);
  - each Kick answered with an `OP_Damage` of type 30 from the player on the target within 1 s (native 5-24 ms);
  - a hit's damage 1-6: Kick's base 3 times native's mitigation roll, 0.1-2.0, rounded, at least 1
    (`Combat:KickBaseDamage`; bf50825 `zone/attack.cpp:1037-1107`); a level 1 monk has no critical hits;
  - the replies' bytes after the force (heading, pitch and the rest), where every reference Kick agrees (all zero);
    `OP_MobHealth` for the target within 5 ms of every hit and of no miss;
  - the one-client rules and the facing check, the fight starting at the first Kick: it engages the rat.
  - Two kicks can rarely kill the 11 HP rat (6 + 5). Native sends that final blow as `OP_Death` naming the player,
    with no `OP_Damage`; it counts as the Kick's reply (outcome `kill`). Its attack skill (`Death_Struct` offset 20,
    `SkillDamageTypes[Kick]`) must be 30 (`kick.kill_skill_30`) and its damage 1-6, never 0 (central-7q0u; bf50825
    `zone/attack.cpp:2595`, `common/eq_constants.h`; native's melee kills carry 0). No native reference has a Kick
    kill yet. The fight
    then starts at the first Kick, and the round has no `/attack on`, so it lists the attack's differences: run it
    again.
  - Reported, not checked: the damage roll within that bound, the interval between kicks (native 8.69-8.74 s, the client's own reuse time), and the force. Native sets the force only on a hit that
    wins `Combat:MeleePushChance`, at 0.02; otherwise its static damage packet keeps the last force, 0.0 before any
    push and 0.1 after the rat's (bf50825 `zone/attack.cpp:4511-4553`; found by the bump-eqemu-rust kjew review).
- **Target change (`--target-change`, for central-dhsr):**
  - exact where every reference agrees: the switched spawn (`a_large_rat (spawn2 10863)`), its `OP_MobHealth`, the
    echo of the client's `OP_TargetCommand`, no player swing at the first rat while the other is targeted, the
    target clear (`OP_TargetMouse` 0), no swing while cleared, and no new `OP_AutoAttack` on from the switch to the
    death;
  - native swings at the switched rat, out of reach, as "too far away" (`OP_SimpleMessage` string 124,
    `TARGET_TOO_FAR`, colour 303): the first within 3.5 s of the switch (native 1.47-1.76 s), at least 2 in all
    (native 3);
  - after the re-target, the player's first swing at 10865 (`OP_Damage`, or `OP_Death` naming the player) within
    3.5 s (native 42-52 ms: the swing timer had long run out).

References until central-trsp (Stack 5a2f409's flows, no loot; now in `references-retired/pre-trsp/`; the current
ones are under [Loot](#loot-central-trsp)), each PASS with nothing dropped; each compared with the other two lists no
differences:

| Folder | Runs |
| --- | --- |
| `references-kick/` | `20261204T132016Z-845a9b`, `132928Z-3a4ff2`, `133723Z-b2cac8` |
| `references-target-change/` | `20261204T132420Z-54cfee`, `133324Z-054d8d`, `134131Z-6671ae` |

#### Populated zones (central-w70t)

Qeynos2 and Qeynos Hills carry their full spawn content in every hold (Brian, 2026-12-04): 184 NPCs in Qeynos2,
166 in the Hills. NPC movement, aggro, casting and quests are later work, so a shared fixture keeps every NPC
still and quiet, identically on native (`native.content_sql`) and Rust (bump-eqemu-rust central-oftr mirrors the
SQL). After zone-in, native sends nothing from its NPCs: per spawn one `OP_ZoneEntry`, one `OP_ClientUpdate` at
the client's ready, a few `OP_ChangeSize` and `OP_SendFindableNPCs`, and `OP_Untargetable` in the Hills.

The fixture's parity-limiting rules are named switches (Brian, 2026-12-04: parity is the objective; a switch comes
off when its behaviour is ported, and turning it off is how that port is checked). `fixture.PARITY_SWITCHES` lists
the ones that are on, and every hold manifest records them (`fixture.parity_switches`); `native.PARITY_SQL` holds each one's
SQL, applied in that order; bump-eqemu-rust's content export mirrors them by name.

| Switch | What native does with it on | The native behaviour it hides | Why it is on |
| --- | --- | --- | --- |
| `no_day_night_spawns` | Deletes the zones' spawn2 rows with a spawn condition (7 Hills rows). | Day/night spawns, toggled by spawn events on the EQ clock. | The EQ clock follows the wall clock, so which spawns exist would vary per run. |
| `no_npc_movement` | `spawn2.pathgrid=0` (no spawn has a roam box). | NPCs walking their path grids. | NPC movement is not ported. |
| `no_aggro` | Every zone NPC type: `aggroradius=1`, `assistradius=1`, `npc_aggro=0`. | Proximity aggro on players and NPCs, and assist calls. | Not ported. bf50825 checks the aggro radius per axis (`CheckWillAggro`) and the assist radius (`AIYellForHelp`); 0 loads as 70 (`zone/zonedb.cpp:1782-1789`), so 1 is the smallest. With `npc_aggro` on, a Hills gnoll walked to a grizzly and fought it (run `20261204T043118Z`). |
| `no_npc_spells` | `npc_spells_id=0`. | NPC spell casting, such as idle self-buffs. | Not ported; idle casts come at random times. |
| `fixed_npc_level` | `maxlevel=0`. | A per-spawn level roll (Gnasher_Furgutt, 10-11). | Not ported. |
| `no_loot` (off since central-trsp) | `loottable_id=0`, `skip_global_loot=1`, the rats included, so corpses are empty. | Loot, and its effect on a spawn: worn drops and light sources show in the spawn's bytes (a klicnik worker's Fire Beetle Eye, 61%; light 12). | Off: native rolls loot, compared under [Loot](#loot-central-trsp). Its SQL stays in `native.PARITY_SQL`, so adding it back to the tuple turns it on again. |
| `no_npc_quests` | Native's hold deletes the NPC scripts in `quests/qeynos2/` and `quests/qeytoqrg/`; each zone's `player.lua` and `quests/global/` stay. No SQL. | Quest-driven NPC timers, shouts, emotes, proximity and waypoint events. | The Rust server runs no quests. |

Not switches:
- Full spawn2/spawngroup/spawnentry/npc_types content, under native's own expansion and content-flag gates
  (`Expansion:CurrentExpansion` 9; about 40 Qeynos2 rows stay out): Brian's scope.
- The spawn-entry chance rolls stay: a rolled spawn may be a different NPC each run (21 Qeynos2 rows, 83 Hills).
- The rat rules: held still, no flee, damage 1/1, the Hills rat 11 HP, spawns 10863 and 10865 respawn in 10 s in a
  hold.

Names carry native's MakeNameUnique suffix, which follows spawn order and earlier rolls. Spawngroup 7678 also
spawns 10862 and 10864 first, so 10863 is a_large_rat001 and 10865 a_large_rat003; the Hills rat's suffix varies
per run (009, 008). Spawn IDs do not: 10863 is entity 163, 10865 entity 165, 4451 entity 130.

Each mode's flow, re-decided against the populated zones from the first native runs (one of each mode, all PASS):

| Mode | Step | Decision | Why |
| --- | --- | --- | --- |
| One client, `--relog` round 1, Clientcd in two zones | Click at (602, 500) after the run and walk | Unchanged: lands on spawn 10865. | No NPC between the walk's end and the rat; the nearest new NPCs (a klicnik worker 64 units, skeletons 78-128) are south of the seed, behind the player. |
| `--relog` round 2 | F8 at the camp position | Unchanged: the respawned 10865 (new entity, name a_large_rat003 again). | It respawns beside the camp; nothing else is near. |
| `--clients 2` | F8 at the seed | Unchanged: both pick spawn 10863 (a_large_rat001). | 10 units away; the next NPC is 64. |
| `--zoning`, Clientab in two zones | F8 at the Hills arrival or after the walk | Unchanged: spawn 4451. | Spawn 4326 is 87 units from the arrival, 4 nearer, but behind the player; F8 picks 4451 in front. |
| `--zoning` | Paths over the zone lines | Unchanged. | No spawn within 100 units of the Qeynos2 run north at x -625 (the nearest, a klicnik worker, is 109 from (-625, 1350)). |

**Comparison**, in every mode (`stockcompare.spawn_checks`), per zone session (per client in two-client runs):
- **Zone-entry spawn list:** the first `OP_ZoneEntry` per NPC spawn ID (a name with a 3-digit suffix) before the
  session's first `OP_Death` or `OP_DeleteSpawn`, in any order. Native sends a bulk batch and a delayed one, so only
  25-30 of Qeynos2's 184 (8 of the Hills' 166) have arrived at the client's `OP_ClientReady`; the order is
  hash-table order and is not checked.
  - `spawn_ids`: the set of spawn IDs, exact where every reference agrees;
  - only spawns that existed at zone boot: an entity ID below the stream's first player ID (the lowest own player
    ID across the client's sessions in that zone). A respawn, such as round 2's rat (entity 260 on native, whose
    seed client takes 258; 259 on Rust), is checked through its target label instead;
  - `spawn_names`: each spawn's name without its suffix, with its level byte, is a pair its spawn2 row allows
    (`spawn-roster.json`, the native guest's query after the fixture SQL: spawn2 rows and their entries with
    chance > 0, with each NPC type's name and level). A spawn maps to the rows within 1 unit of its decoded x, y
    (10722 and 10796 share a point: either's NPCs);
  - `spawn_bodies`: the body with the suffix masked matches, on every byte they agree on, the references that sent
    the same ID with the same name and level. A rolled spawn no reference rolled the same way is checked by name
    and level only. A group's same-name entries differ only in level (12 groups, such as the Hills a_gnoll at 3
    or 5).
- **Targets** are named by NPC and spawn point, `a_large_rat (spawn2 10865)`, not by suffix or entity, so a
  respawned rat or a re-rolled suffix compares equal.
- The server types per stream are compared as before; the populated zones add `OP_ChangeSize`,
  `OP_SendFindableNPCs` and, in the Hills, `OP_Untargetable`.

**References** until central-trsp (fixture v4 with no loot, Stack 26eb278; now in `references-retired/pre-trsp/`;
the current ones are under [Loot](#loot-central-trsp)), each checked before promotion: PASS, the
capture dropped nothing, and every zone-entry NPC within 1 unit of a spawn point. Old references are in
`references-retired/pre-w70t/`. Each compared with the other two lists no differences, apart from the aggro meter
tick in one death set, now left out:

| Folder | Runs |
| --- | --- |
| `references/` (one client and `--relog`) | `20261204T044234Z-e926fa`, `050127Z-0482ba`, `052024Z-2ffe12` |
| `references-zoning/` | `20261204T043851Z-9cb724`, `045746Z-c05a1d`, `051642Z-0958e7` |
| `references-two/` | `20261204T044725Z-bc7436`, `050632Z-ea1180`, `052521Z-d563f3` |
| `references-two-zoning/` (central-4ahh: the return after the level-up) | `20261204T195940Z-84552b`, `201218Z-fa03a7`, `202448Z-029f17` |
| `references-two-shared/` (central-4ahh: the staggered camps) | `20261204T195401Z-9e831f`, `201912Z-1a3699`, `203201Z-3ba4ee` |

The two-zone and shared-fight flows changed in central-4ahh, so those references were re-recorded with the flows
of Stack `8d2ea32`. Their earlier references are in `references-retired/pre-4ahh-two-zoning/` (central-w70t's) and
`references-retired/pre-4ahh-shared/` (central-0kxp's).

Earlier fixture versions, each found by a native run: v1 left loot worn (spawn bytes varied with the roll); v2 left
loot carried (a light source changed the light byte); v3 left aggro on (an aggro radius of 0 loads as 70: a Hills
gnoll fought a grizzly). The capture also lost the tail of a Rust zone-in burst (about 225 datagrams in 0.5 ms)
until it took a large buffer and began failing on any kernel drop (`transcript.py`, `dropped` and `rcvbuf` in
`guest-result.json`).


#### Loot (central-trsp)

Native rolls loot in every hold (Brian, 2026-12-04: parity is the objective; the no-loot switch was for testing, and
testing gets rethought as features are ported). The `no_loot` switch is off; the other switches stay on. The initial checks covered the roll at spawn and the lifetime of an untouched corpse. The rules below come from bf50825's source and three
native exploration runs with no_loot off (`20261204T224855Z` `--relog`, with native's Loot log on to see the rolled
items; `230321Z` `--clients 2 --zoning`; `231012Z` `--clients 2 --shared-fight`).

What native shows of a roll:
- It rolls at spawn, before the spawn is added (`zone/spawn2.cpp:299`), so the roll is in the spawn body
  (`common/patches/rof2.cpp` `ENCODE(OP_ZoneSpawns)`): weapons as their IDFile number (a guard's Rusty Long Sword,
  IT10649), PlayerState 0x40 for a primary weapon with damage, the light byte (a klicnik's Fire Beetle Eye, 12) and,
  for player races, armour as the slot's tint. Armour material is not loot in the spawn: `FillSpawnStruct`
  (`zone/mob.cpp:1371-1410`) overwrites slots 0-6 with the npc_types textures whenever `texture` is not 255.
- At each client's zone-in, one `OP_WearChange` per equipped slot of each player-race NPC
  (`SendArmorAppearance`, `zone/entity.cpp:1393`, `zone/mob_appearance.cpp:342`), with the item's own material.
- A corpse keeps the NPC's entity ID and is renamed `<name>'s_corpse<id>` (already in the death set). An empty one
  decays 1 s after the death (`zone/corpse.cpp:172`; native 1.002-1.034 s, twelve deletes); one with items or coin stays (450 s for a
  rat). A later zone-in lists it as ``<name>`s_corpse<id>``. About 60% of rats roll an item; their table has no coin.
- Global loot: only `global_loot` 20 (GLB-RawHide, 36 armour items at 0.75%) passes the content filter
  (`Expansion:CurrentExpansion` 9), for 12 races in the Hills.

The comparison (`loot.py`, used by every mode's `stockcompare` facts), per zone session and per client, against the
references' `loot-roster.json`: each NPC type's appearance columns, its own and its passing global loot tables, their
lootdrops and items, and armour tint sets, as the native guest reads them after the fixture SQL.

| Check | Rule | Why |
| --- | --- | --- |
| `loot_allowed` | Each spawn's light, weapon PlayerState bits, tints, elite materials and weapon materials (armour materials when `texture` is 255) are the NPC type's own or what an item its tables can roll gives in that slot. Its HP percent is 100, or under 100 only with an HP item shown or one that fits a slot its packet does not carry: native raises max HP for an equipped item after the spawn's HP is set (a Hills skeleton with a Rusty Ulak, +5 HP, at 68%, 11/16). Respawns too. | Each rolled item is checked against its loot tables, as far as the wire shows it. The rule is a set of values, not a reference's bytes: the rolls differ per run. |
| `loot_consistent` | The primary PlayerState bit is set exactly when the primary shows an item with damage (the secondary bit also needs the dual-wield roll, so a clear one is always allowed); the light is at least that of an equipped light-giving item shown; an item takes the first empty slot, primary before secondary, so a secondary weapon that also fits the primary needs the primary taken, and two weapons need two picks: two lootdrops, two picks of a limited lootdrop or two entries of an unlimited one (`zone/loot.cpp:117-246, 390-436`; a Hills will-o-wisp's three lightstones share one model in a one-pick lootdrop). | The appearance and light agree with one roll. |
| `loot_guaranteed` | An NPC type whose tables always roll an item that can only go to a displayed slot (a table entry of probability 100 whose lootdrop has droplimit 0 and mindrop 0 and an entry of chance 100, or whose lootdrop always picks, through a mindrop or an entry of chance 100 under a droplimit, among displayed items only) shows loot. | A server that rolls nothing passes the two checks above; the guards' swords cannot be missing. Roll probabilities are not bounded: a stock run sees too few rolls to tell a wrong chance from luck. |
| `wear_changes` | Each NPC `OP_WearChange` matches an allowed item's material and colour for its slot and the spawn's tint or weapon; each loot tint or weapon a player-race spawn shows has one. | The zone-in appearance packets follow the roll. |
| `corpse` | A corpse deleted within 1.5 s of `OP_Death` is empty: the NPC showed no loot and its tables allow an empty roll. One not deleted in the session holds loot, so its tables must allow an item or coin. A later delete follows the player emptying the corpse (central-6zzx). In the shared fight both clients see the same fate (`corpse_agreed`). | Corpse contents, as far as a stock run sees them without looting. Native's twelve empty deletes in the references came at 1.002-1.034 s; 1.5 s leaves room for a slow zone tick, and a corpse with loot stays 450 s. For the rats the flows kill, both fates are allowed (no visible loot, an optional roll), so this check mostly bounds the delete; `corpse_carried` ties the fate to what later clients see. |
| `corpse_carried` | Across the run's sessions and clients: a corpse in a zone-in spawn list (by the client's `OP_ClientReady` + 2 s) is one a client saw kept in that zone, by entity and the dead NPC's name; a kept corpse is in each zone-in to that zone within 400 s of death until looting removes it; a corpse spawn later in a session is a violation. | A kept corpse stays in the zone (`--relog` round 2, the two-zone return and the shared fight's late entry meet it); an empty one is gone. |
| `corpse_spawns` | A corpse in a zone-in spawn list: its suffix is its spawn ID, its name is a zone NPC, whose tables allow loot. It is left out of `spawn_ids`, `spawn_names` and `spawn_bodies`. Its position is not checked. | A lingering corpse joins later spawn lists (`--relog` round 2, the two-zone return, the shared fight's late entry). Its position follows the NPC's settle in z, not loot. |

These are absolute: they run on every run, a native run without references included. `spawn_bodies` compares the
other bytes as before, with the loot fields masked. The shared fight's `after_death` leaves out the dead target's own
`OP_DeleteSpawn`: whether it comes is the `corpse` check's. No other check followed the roll in the explorations: the
death set, `OP_MobRename` and the experience are unchanged, and `corpse_removed_s` stays report-only.

In the central-trsp references, F8 in `--relog` round 2 and in the shared fight picks the respawned rat, not the corpse
beside it (exploration runs `224855Z`, `231012Z`); the corpse in a later spawn list is handled as above.

**References** until central-6zzx (Stack c5f4cb5, no_loot off, no looting; now in `references-retired/pre-6zzx/`; the
current ones are under [Looting](#looting-central-6zzx)), recorded in three rounds over the seven folders on 2026-12-04/05.
Each was checked before promotion: PASS, the capture dropped nothing, no loot violation, and (shared fight) the
shared kill and the mid-entry case reached. Each compared with the other two lists no differences. Across them native's
kills left 15 corpses kept and 12 deleted, 7 corpses in later spawn lists and 329 NPC wear changes: the `corpse` and
`corpse_carried` checks met both outcomes. The pre-loot references are in
`references-retired/pre-trsp/`.

| Folder | Runs |
| --- | --- |
| `references/` (one client and `--relog`) | `20261204T232102Z-908f76`, `235426Z-19687e`, `20261205T002805Z-297fb9` |
| `references-zoning/` | `20261204T232603Z-46d267`, `235930Z-9b6097`, `20261205T003308Z-100c07` |
| `references-two/` | `20261204T232946Z-a90a0b`, `20261205T000311Z-d551f7`, `003650Z-42e0ea` |
| `references-two-zoning/` | `20261204T233355Z-b47936`, `20261205T000719Z-c09a6e`, `004059Z-cc21ea` |
| `references-two-shared/` | `20261204T234044Z-ca2912`, `20261205T001413Z-b7814f`, `004749Z-5fcade` |
| `references-kick/` | `20261204T234624Z-b8b27c`, `20261205T002000Z-eae2b8`, `005328Z-c4afda` |
| `references-target-change/` | `20261204T235024Z-e4fbb2`, `20261205T002407Z-c17e13`, `005732Z-c6a081` |

#### Looting (central-6zzx)

The default run, both relog rounds, Kick and target change loot each rat. In two-zone fights,
Clientcd loots in Qeynos2 and Clientab in the Hills. In the shared fight Clientab loots its solo
kill before targeting the respawn. Both clients leave the shared corpse alone. Native gives loot
rights to the top damage dealer, and the nearest-corpse key could select either corpse if the solo
one remained. Single-client zoning and the plain two-client run make no kills.

The session waits until the slain chat timestamp plus 2.5 seconds. Chat timestamps have whole-second
precision, so even a kill late in the second gets the 1.5 seconds allowed for empty-corpse decay.
The stock client clears its target on death. F8 selects live NPCs and the corpse name fails with
`/tar`. Each run binds Target nearest corpse to the ISO keyboard's extra key (X keycode 94,
DirectInput 86) in the restored game copy. F12 also toggles mouse control. A mouse-control chat
message fails the session. Clientcd's shared entry still uses the original slain timestamp plus
7 seconds, and Clientab targets the respawn at plus 12 seconds.

After targeting, `/loot` either logs “You must first target a corpse to loot!” or opens the loot
and inventory windows. The session clicks Loot All at (63, 432). Native probe 5 closed both windows
after the last item. While Inventory stays visible it clicks Loot All again, up to 3 clicks in all
(`loot_all_triesN`). If Inventory is still visible it clicks Done and closes
Inventory if still open. The timeline records the key, command, clicks and finish. The summary records `loot1=empty`
or the number of “You have looted” lines, with `loot2` for relog and `lootsolo` for the shared fight.

| Check | Rule | Why |
| --- | --- | --- |
| `loot_opened` | Each killer opens its kept corpse once. Empty corpses and the shared kill receive no request. Native responds with MoneyOnCorpse(1), the offers, the request echo and MoneyOnCorpse(6). Coin falls within the NPC table's cash range. | The open names the corpse and brackets its contents. Bytes 1–3 of the money packet vary. |
| `loot_items` | Corpse slots start at 23. Every item ID and quantity must fit one roll of the dead NPC's active lootdrops, including Hills global loot. A kept corpse has an item or coin. | One pick can produce repeated copies of one item. Two different items cannot consume that same pick. |
| `loot_taken` | Each takeable slot receives its auto-loot request, echo, item delivery to a worn or general slot, formatted message 467 and item link. A corpse wear update can follow the landing. Loot All skips NO DROP offers (nodrop 0 in the item body), leaving them on the corpse (native runs `20261205T054123Z` and `20261205T145743Z`). An already-held lore item stays on the corpse, which survives Done. If the client requests the duplicate, native sends message 371, echoes the request and closes the window, so that offer and every later one stay on the corpse. Loot All still requests each later slot that permits auto-loot, and native answers each with only the echo and LootComplete (reference `20261205T072723Z`). The end request receives LootComplete, then deletion of the emptied corpse, within 0.5 s of the request. | Probe 5 took two items in the first round and one in the second. Both end replies arrived within 28 ms and both deletes within 61 ms. A stack landing includes the previous quantity. |
| `loot_carried` | The next zone inventory contains the prior inventory plus the items taken by ID and quantity, across relog or Clientab's return from the Hills. | The next connection reads what the server saved. |
| `loot_item_body` | For a matching ID, packet type, slot and quantity, compare the serialized item when matching references agree. Mask both serial fields. Compare the exchange order for matching offers. | Rolls, destination slots and serials can differ between runs. |

Per-corpse facts list offered and landed item IDs, roster names, quantities and slots. Live NPC
appearance checks end at death. Corpse wear, the final loot target and the delete following
LootComplete belong to the loot exchange. A later client can see the corpse if it enters before
deletion. The nonempty corpse in the earlier open-only probe stayed after Done.

**References** (Stack 96d2d9c's flows, native bf50825), recorded round-robin over the seven folders on 2026-12-05.
Each was checked before promotion: PASS, the capture dropped nothing, and each compared with the other two of its
folder lists no differences under 6adfa16's rules. One `--kick` hold failed its cleanup at native's exit
(central-jlnx; `20261205T082632Z`, comparison clean) and was replaced. `20261205T072723Z` met a lore refusal in
round 2 (a held Rat Foot). The references before central-6zzx are in `references-retired/pre-6zzx/`.
The three zoning folders were re-recorded for central-6uof and central-6t4s (Stack 02f5588, native 34865907d,
round-robin on 2026-12-05; each compared with the other two lists no differences), because loottable 5283's cash
changes the zoning rosters. Their central-6zzx runs are in `references-retired/pre-6t4s/`.

| Folder | Runs |
| --- | --- |
| `references/` (one client and `--relog`) | `20261205T072723Z-74be5c`, `080111Z-74c05c`, `083512Z-7fd0db` |
| `references-zoning/` (central-6t4s) | `20261205T220549Z-6db7c2`, `222404Z-afab63`, `224232Z-94a3bd` |
| `references-two/` | `20261205T073624Z-4101b4`, `081002Z-91896e`, `084355Z-8b232a` |
| `references-two-zoning/` (central-6t4s) | `20261205T220933Z-571291`, `222746Z-ea34d2`, `224615Z-7cff75` |
| `references-two-zoning-relog/` (central-6uof) | `20261205T221614Z-1d4959`, `223425Z-1a6f85`, `225309Z-8b5fc9` |
| `references-two-shared/` | `20261205T074716Z-fc2706`, `082051Z-1bea97`, `085443Z-d8ea68` |
| `references-kick/` | `20261205T075256Z-5f05e4`, `090026Z-8cde34`, `091529Z-46ec5e` |
| `references-target-change/` | `20261205T075706Z-94cc57`, `083107Z-1c6d3a`, `090432Z-02b451` |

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
  position updates within half to twice the native range. For archived
  kill-respawn runs, the respawn delay must be within 3 s of native. The
  native run times it from `OP_Death` and the Rust run from the delete.
  The two native runs' own spread widens each tolerance.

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
| `observer_self_check` | Known loopback datagrams of all seven selected opcodes (eight replies), and their ACK, are captured and decoded exactly. This check found the real observer bug in the first movement run. |
| `server_start` | The endpoint line is first, with `zone_id=2`. The empty state directory reports `load outcome=seeded` at the seed pose. |
| `entry` | The client reports Ready in zone 2, with the pinned geometry digest and ready region data. The seven `entry` stages appear in order on one attempt, all `ok`. The ACKed self spawn is at the seed pose lifted 0.75 in z, as native lifts the player's own zone-entry spawn (bump-EQEmu client_packet.cpp:1757-1759; the Rust zone from bump-eqemu-rust PR 28; servers before it fail here). |
| `move` | One 200 ms westward `move_for` runs and the client's lease ends on its own. The server reports at least one `moved` sample. |
| `stop` | After `stop`, the server reports exactly one `stopped`, within 8 s. All samples move strictly west on unchanged Y, with sequences moving forward, and the stop equals the **final** accepted sample. Z is the client's own on the server's 1/8 grid (bump-eqemu-rust PR 33) and is not compared. The client's still first sample can come in just under the seed's z (3.12497, committed as 3.0); the server then logs a `moved` and `stopped` pair at the seed's X/Y before the move, which the check skips. The server sends the player no reliable `0x7dfc` for accepted samples, as native does (bump-eqemu-rust PR 22; servers before it, 98fc209 and df0c2b1 included, echoed each sample and fail here). A rest sample at a new position (server PR 14) logs `moved` then `stopped` with one sequence. |
| `target` | The rat is the live NPC named `a_large_rat` in the roster within 1 unit of spawn 10863's XY (`fixture.fixture_rats`); Qeynos2 may hold other rats. The server's `targeted` line matches its entity, incarnation, spawn and NPC type, and the client's state names the rat as its target. The server sends no `OP_TargetCommand` `0x58e2`, as native does (bump-eqemu-rust PR 23; servers before it fail here). |
| `hit` | Exactly one attributed player swing resolves, `melee_hit` or `melee_miss` (native misses about 15 %), followed by `attack_off`. A hit does 1–8 damage from 11 HP (native's formula for Clientab's club; the Rust server did 1–3 before central-yzof.13). On the wire the player's swing is one ACKed `0x6f15` from the player: a hit with type 0 (native's 1H blunt) or 4 (the Rust server before central-yzof.13), the trace's damage and a `0x37b1` at the new percent; a miss with damage 0 and no health reply. Health replies at 100 % (native answers the target with one) or repeated are allowed. The rat's own `0x6f15` at the player is not counted. The client logs a hit. |
| (session end) | In `camp` just before the camp command and once more after it (a read error there is recorded, since the client may already be logging out), and in `relog` before its SIGTERM, the state must report `transactions_blocked_until_relog: false`. When the state has `transactions_blocked_by` (ca15a39 and later), it must be `null`; its absence is recorded (`by_present`), so older clients still run. Nothing in the journey sends an inventory-changing request. The check is recorded as `transactions_at_session_end` (and `transactions_during_camp`) in the evidence. |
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
client log lines. Server trace parsing lives only in `servertrace.py`. Its shapes are
closed and mirror the server's single emitter, `src/rof2/trace.rs`. A line in
the `entry`, `gameplay`, `persistence` or `zone` family with an unknown stage,
outcome, field set or field order fails the current milestone as a trace
contract violation. This includes the exact detail of successful entry
stages. A new server line therefore needs a matching parser change. Any
`entry ... stage=gameplay outcome=rejected` line fails the milestone during
which it appears.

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
  `server_disconnect` (likewise), corroborated by the server's `logout_without_camp`.

## Wire evidence

The external raw-socket observer captures the server replies and client ACKs.
For each checked reply, a covering ACK must be seen on the wire. The proof is
labelled `wire_observed`. The `observer_self_check` uses known loopback traffic
to verify capture and decoding.

## Motion variant (retired)

The `motion` variant checked `goto`, `face` and `jump` against a model of
the Rust server's accepted movement area (strip, box, box-corrected). From
bump-eqemu-rust PR 33 (central-ly44.3) the server has no such area, so the
variant and its model were removed (Brian, 2026-11-30: retire it or reduce
it to plain movement, whichever is simpler). The last motion runs are in Stack's
history before this change.

## Result

`<run-dir>/result.json`, schema `qeynos2-journey-result/v1`:

* `status` is `PASS` or `FAIL`, and `exit_code` is the process exit code. The
  host records a `guest_verdict` failure when the guest reports a run-level
  failure such as an incomplete transcript.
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
