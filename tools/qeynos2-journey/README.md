# Qeynos2 journey and the stock-client check

`scripts/qeynos2-journey` runs the Rust server (or the pinned native server) for the Qeynos2 fixture in a disposable
rootless container. Its check for Rust changes is `stock-run`: the real stock RoF2 client, scripted, against a
sealed hold, compared with native ([Scripted stock client](#scripted-stock-client-central-35hv)).

## The check for Rust changes

For a bump-eqemu-rust change, build the exact commit, then run the stock client against it (central-3ohd, Brian,
2026-12-03). One round, about 3.2 minutes. It needs a one-time `stock-prepare` and a native reference (see
[Scripted stock client](#scripted-stock-client-central-35hv)). Its status covers the session, the hold, the number of
rounds played (`rounds`), the fight within the cap (`kill_within_cap`) and, with `--relog` or `--restart`, the log-back-in position
(`relog_at_camp_position`). Those gates fail the run. Every other difference from
native it lists does not, so read them (`stock-result.json`, `report.md`):

```sh
scripts/qeynos2-journey build-server --repo /abs/bump-eqemu-rust --commit FULL_SERVER_SHA
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SERVER_SHA  # BIN from build-server's JSON
```

Optional checks, only for changes that touch them (Brian, 2026-12-03):

- `--merchant` exercises selling, buying and persistence across relog. See [Merchant trade](#merchant-trade-central-vgod).
- `--death` exercises player death, return to bind and the corpse on Hills re-entry. See [Player death](#player-death-central-vgod).
- `--create` exercises character creation, first zone-in and camp. See [Character creation](#character-creation-central-vgod).
- `--relog`: logging back in (camp, character select, the saved state on re-entry).
- `--clients 2`: two players on two accounts in the zone at once (central-enys, for central-obxs); see
  [Two clients](#two-clients-central-enys).
- `--kick`: Kick during the fight (central-k2i1, for central-kjew); `--target-change`: switch to the other rat
  mid-fight, clear the target and target the rat again, without a new `/attack on` (central-k2i1, for
  central-dhsr). See [Kick and target change](#kick-and-target-change-central-k2i1).
- `--clients 2 --shared-fight`: both players fight the same NPC, and an NPC respawn reaches one of them mid-entry
  (central-0kxp, for central-166k); see [Two clients, one fight](#two-clients-one-fight-central-0kxp).
- `--zoning --relog` and `--zoning --restart` check the level-up, consider reply and corpse on re-entry.
  See [Hills hunt](#hills-hunt-central-azh0).
- `--restart` checks persistence across a server restart. The second round starts with a fresh stock client.
- `compare` checks wire differences against the Rust repository's `native-differences.json`. See
  [Native comparison](#native-comparison).

The native guest inserts the account and character rows measured in probe `20261206T162457Z` before starting the servers.

## Run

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

The workspace's default members include the client core's crate (`crates/rof2-client`), so once a commit has its
bin target (central-00d6.2.7) the same `cargo build` also makes `target/release/rof2-client`. When it does,
build-server copies it to `rof2-client` beside the server's binary and records it in `build.json` as `core_binary`
(path, sha256, bytes); a commit without the bin target records none. The build commands are unchanged.
`core-run --build` takes the core binary from there.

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
scripts/qeynos2-journey stock-run --native BUNDLE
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
its `guest_verdict`. The dump is the eqemu-upstream production export at
schema 9328/9055/0, which matches `common/version.h` in `bf50825` and `3486590`. It holds
player data, so it stays private: the guest imports it into a fresh MariaDB
under `output/native/db` and deletes that directory when the run ends. The
host then deletes the run's copy of the bundle (`inputs/native`) and, in
case the guest was killed, the imported database (`artifacts.native_private_removed`).
Undecoded datagrams remain in the hold transcript.
The
public PEQ seed used on 2026-11-24 is no longer on disk.

`native.py` starts MariaDB, imports the dump, then runs loginserver, world
and a static Qeynos2 zone on ports 5999, 9000 and 7001. The fixture applies these rules:

* Qeynos2 and the Hills carry their full spawn content under a shared fixture: every NPC stands still, never
  aggroes, casts nothing and no NPC quest script runs (central-w70t; see
  [Populated zones](#populated-zones-central-w70t)). The journey's rats are spawns 10863 and 10865.
* The guest seeds a level 1 human monk in zone 2.
* The rat (NPC type 2011) has `mindmg` and `maxdmg` 1. On the wire it hits for
  0-2 (runs `050236Z-3e1af3`, `050410Z-3ecff5`). Native NPCs fight back. In run `20261130T044525Z-c96b1a` the rat hit for 7 and killed
  the level 1 monk during the camp. The rat still swings, so its combat stays
  in the transcript. This is a fixture rule on both servers: the Rust server
  adopts the same 1/1 rat with native's combat (bump-eqemu-rust
  central-yzof.13/.14). Before that its NPCs never attacked.
* The rat cannot flee (ability 21). Native NPCs flee when hurt. In run
  `051727Z-e4c0c6` the rat fled at 9% and the client could not reach it. The
  Rust rat never flees, so this is a fixture rule on both servers too.

### Stock client hold (central-9lwd, central-ojv4.3)

```sh
docker stop eqemu-login-loginserver-1 eqemu-upstream-eqemu-server-1  # they hold 5999 and 9000 on that address
scripts/qeynos2-journey run --native BUNDLE \
  --stock-client /home/bump/Projects/eqclient/Everquest-RoF2 \
  --maps /abs/maps
# when output/progress.json shows hold running, play; then:
touch RUN_DIR/output/hold-stop
# The Rust server instead: --server BIN --server-revision FULL_SHA in place of --native BUNDLE.
docker start eqemu-login-loginserver-1 eqemu-upstream-eqemu-server-1
```

`hold` captures one hand-played stock RoF2 session against the same pinned
bundle and fixture, or against a Rust server build. The host writes the throwaway password for
`stockcap` to `inputs/hold.json` and deletes the file after the run. With `--second-account` it does
the same for `stockcap2` in `inputs/hold2.json`, and the ready line includes `hold2`. Native seeds
`Clientab` and, for the second account, `Clientcd`. The Rust guest adds the second login to its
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
`client` port. Older native references include late traffic from the headless seed. The
splitter drops rows whose session handshake was outside the capture. `manifest.json` beside `result.json`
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
(central-expg): native's content SQL gives spawns 10863 and 10865 a 10 s respawn in a hold, and both Rust hold modes give rats the same 10 s respawn.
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

With `--restart`, the client quits to server select after the first camp and stops Wine. The hold
marks the transcript, restarts native zone and world against the same database, or restarts Rust on the
same state directory and requires `load outcome=ok`. A fresh stock client logs in and plays round two
from the saved pose. The hold records the exits, restart times and Rust load line in its result and manifest.
Promote native captures of this mode to `stock-client/references-restart/`. Use `--restart` alone for the Qeynos2 fight or with `--zoning` for the Hills hunt.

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

Pass the pinned map directory to a direct `run` with `--maps`. Both `stock-run` and `core-run` default to
`~/.local/state/eqemu-rust-journey/maps`. Every Rust hold stages the `.map` and `.wtr` files for both
`qeynos2` and `qeytoqrg` and passes their directory to the server in `BUMP_EQEMU_RUST_MAPS`.
Native holds stage the Qeynos2 pair and add the Qeynos Hills pair with `--zoning`.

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
- **The hold:** `run --sealed` with the copy as `--stock-client`, so the manifest hashes it.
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
  with `--relog` or `--restart` the log-back-in round started within 1 unit (XY) of the camp (measured, `relog_at_camp_position`),
  and each round's fight ended within the cap (the kill, or the rat's despawn on a server without the death set); otherwise `FAIL` (exit 1).
  Differences from native are listed either way.

**Comparison** (`stockcompare.py`, the rules from the 2026-12-02 native runs 1-3), against every run folder in
`stock-client/references/` (its `transcript.jsonl`). Each zone session that camped is a round, and each round is
compared with the references' same round: one round by default, two with `--relog` or `--restart`. Round 2's checks are named
`round2.<check>`. References may play more rounds than the run:
- **References** are native `stock-run`s promoted by hand. On a fresh state root the first native run plays and
  reports with nothing to compare; a Rust run refuses to start until a reference plays the rounds asked for
  (two for `--relog`), and only such references are compared and listed. Copy a passing run's `output/evidence/transcript.jsonl`, `output/evidence/spawn-roster.json`,
  `output/evidence/loot-roster.json` and `manifest.json` into `stock-client/references/RUN_ID/` (every
  `references*` folder alike). Modes that check the NPC population or loot require matching rosters across the folder.
  Character creation and player death use only the transcript. The references are three two-round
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
  - with `--relog` or `--restart`, the log-back-in round's first client position within 1 unit (x, y) of the first round's last.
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

#### L0: idle, camp and enter again (central-00d6.2.1)

`stock-run --l0` is the real client's record for the client core's first level (central-00d6.2). One client
logs in and enters Qeynos2. It then gives no input for about 60 s from the zone-in line, camps, and enters again
from character select. It idles the same way, camps again and quits to server select. `--l0` takes no other mode.
It passes when the client reaches every step, the hold passes, and the transcript has two Qeynos2 sessions
that camped and logged out (`stockcompare.l0_complete`). The facts (`stockcompare.l0_facts`) give each session's
position update count and its camp-to-logout and return times. An l0 run reads no references and is not compared: the client core is compared with them
(central-00d6.2.6).

`--raw-datagrams` (any stock-run mode, or `run`) has the hold also keep every captured datagram in
`output/evidence/raw-datagrams.jsonl`, and gives resent reliable rows their `copies` count
([Transcripts](#transcripts)). Without it the transcript is as before.

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --l0 --raw-datagrams
```

Promote passing native runs to `stock-client/references-l0/RUN_ID/` as for the other modes, and copy
`raw-datagrams.jsonl` with them. The raw dump keeps login bodies and the first world packet. Brian approved that
on 2026-12-06: the hold's password is random per run, and its account exists only in the hold's database, which is
deleted with the hold. Keep the dump in run folders and never commit it. The references are three native runs
recorded with `--raw-datagrams` on Stack 3f5c839 (native 34865907d): `20261207T020708Z-6e0cec`, `021242Z-b91542`
and `021818Z-03b3c5`. Since then only a retry that those runs did not need has changed (the second Enter World
click). What they show at the session layer is in the PR for central-00d6.2.1 (Stack #118).

#### L1: approach, say, walk, run and a wall (central-00d6.4.1)

`stock-run --l1` is the real client's record for the client core's L1 (central-00d6.4). One client enters Qeynos2
once as Clientab, plays the steps below, camps and quits to server select. `--l1` runs against native only and takes
no other mode.

The client has no `/face`, refuses `/follow` on an NPC ("You must first target a group member to auto-follow."), and
turns at a rate that varies with its frame rate. So the path needs no aim, and nothing in it depends on a turn being
exact.
- `a_large_rat003` (spawn 10865) stands at (-928, 1279), 85 units straight ahead of the spawn (-925, 1194) at its
  heading 0.
- Native's qeynos2.map (bf50825's loader, placed models included) is one flat plane at Z 0 there. The line y ≈ 1270 is
  clear from x -560 to the wall at x -1100, whose end at y 1399 must not be passed: an exploration run that slid past
  it re-entered the zone.
- There is no slope or step within 700 units (the nearest walkable ramp is about 1,260 units away), and every fixture
  spawn has path grid 0, so there is no slope step and no moving NPC to follow.

Heading is 2048 units a circle, 0 is +y, motion is (sin, cos) of it, and Right lowers it. Three runs turned 538–551
units with Left held 0.76 s and 919–988 with Right held 1.30 s. A run hold of T covers 29.9 T + 0.9 units (29.9
units/s steady, 8.6 lost in the start, about 9.4 coasted after release).

1. Settle: about 12 s at rest after the zone-in line.
2. Approach: Escape, `/target a_large_rat003`, run (on at zone-in) forward 2.51 s, (85 - 9.9) / 29.9, to stop about
   9 units short of the rat. Rest 5 s.
3. Say: Escape, `/say Hello from L1`, `/target a_large_rat003`, `/say Hello from L1`, Escape.
4. Walk: run off (Ctrl+R), turn Left 0.73 s (a quarter, to +x), rest 3 s, walk 4 s, rest 5 s.
5. Run: run on, run 8 s, rest 5 s.
6. Taps: three 0.3 s forward taps, 3 s apart.
7. Wall: turn Right 1.36 s (a half, to -x), rest 3 s. `/loc` (client-side, nothing sent; the step fails if the
   client does not answer). Run for `(x + 1100 - 25.9) / 29.9` s to about 25 units short of the wall, rest 3 s, run
   off, then walk 4 s into it (about 2 s of travel, 2 s against it). Rest 5 s. `summary.txt` records `wall_from` and
   `wall_run`.
8. `/camp`, then quit.

`session.sh` logs each input to `client/inputs.txt` with its wall-clock time, read just before xdotool sends it, so
the time is a little before the send. The hold's guest records the capture's wall-clock start (`started_unix`, beside
`transcript` in `guest-result.json`); both containers read the host's real-time clock. stock-run writes
`inputs.jsonl`, one `{"t", "kind", "key" | "text"}` per input, with `t` on the capture's clock (seconds since its
start, as in the transcript and the raw dump). `kind` is `key_down` or `key_up` (X keysyms: `Up`, `Right`,
`Control_L` and `r` for the run toggle), `key` for one press (`Escape`), or `command` with the exact typed text, timed
at the Return that sends it.

The run passes when the client reaches every step, the hold passes, the transcript has one Qeynos2 session that
camped and logged out (`stockcompare.l1_complete`), and `inputs.jsonl` was written. It reads no references and is not
compared. Promote passing native runs, recorded with `--raw-datagrams`, to `stock-client/references-l1/RUN_ID/` with
the l0 files plus `inputs.jsonl`.

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --l1 --raw-datagrams
```

#### Client core L0: core-run and core-diff (central-00d6.2.6)

`core-run` plays the client core's L0 in a sealed hold and compares it with `references-l0`. `core-diff` does
that comparison alone, for any transcript.

```sh
scripts/qeynos2-journey core-run --native BUNDLE --build BUILD_DIR --differences CORE_DIFFERENCES.json
scripts/qeynos2-journey core-run --server BUILD_DIR/bump-eqemu-rust --server-revision FULL_SHA --build BUILD_DIR \
  --differences FILE
scripts/qeynos2-journey core-diff TRANSCRIPT --references STATE_ROOT/stock-client/references-l0 \
  --differences FILE --opcodes STATE_ROOT/stock-client/patch_RoF2.conf --output DIR
```

`core-run` starts `run --sealed --raw-datagrams`, then joins one container to the hold's namespace, as stock-run
does. The container runs the journey image read-only, with cap-drop ALL and no game files. It mounts the binary at
`/core/client`, `core/session.sh`, `/hold.json` (all read-only) and `/out`. `core/session.sh` applies the stock
client's seal check (only `lo`, no IPv4 route, else exit 3), then runs the binary. The binary's output goes to
`/out/client.log` with the password scrubbed. The run writes `STATE_ROOT/stock-client/core-runs/STAMP-SERVER/`:
- `core-result.json`;
- `client/` (`events.jsonl`, `stream.jsonl`, `client.log`, `exit.txt`, `network-before.txt`);
- `transcript.jsonl` and `raw-datagrams.jsonl`;
- for `l0` and `l1`: `core-diff.json` and `core-diff.md`, and `stream-check.json` and `stream-check.md`;
- for `l1` also `replay-inputs.jsonl` (the replayed inputs) and `inputs.jsonl` (the core's, on the capture's clock);
- for `follow`: `follow-check.json` in their place.

`--differences` is required for `l0` and `l1`, which compare with it, and unused by `follow`.

It passes when the binary exits 0, the hold passes, the transcript has two Qeynos2 sessions that camped
(`stockcompare.l0_complete`), core-diff passes and the stream check passes. The binary is stopped after 600 s
(exit 124).

`--script` (central-00d6.4.6) picks the binary's script; `l0` is the default and unchanged.
- **`l1`** replays a real-client L1 run. `--inputs REFERENCE_DIR` picks one in `references-l1` (default the first).
  core-run times its `inputs.jsonl` from the reference's entry, the server's first HPUpdate (0x2828) after the
  client's ClientReady that names the player's spawn (the ID in the client's own ClientUpdate), and writes them to
  `replay-inputs.jsonl`. The binary applies each input that long after its own zone entry and logs it as an
  `input` event with the host's real-time `unix` seconds. core-run turns those into `inputs.jsonl` beside its
  transcript copy, on the capture's clock (`unix` less the capture's `started_unix`). It passes when the binary
  exits 0, the hold passes, the transcript has one Qeynos2 session that camped (`stockcompare.l1_complete`), the
  movement comparison against `references-l1` passes with the core's stream (the own check) and the L1
  differences file given as `--differences`, and the stream check passes.
- **`follow`** plays two cores in one binary: Clientab follows Clientcd, which walks a route of its own, then both
  camp. The hold gets its second account (`run --second-account`), against native or Rust. It is not compared (no
  real-client run follows); instead `follow-check.json` checks, from the transcript, that at each of Clientcd's
  client updates from 3 s after it starts moving until its last moving one, Clientab is within 15 units (the
  script's range 10, plus 5), taken where its last update says it is by then: that update's position moved on by
  its own velocity (deltas × 20 units a second), as other clients show it. At the real client's cadence a moving
  player sends about one update a second, so the last packet alone runs some 13 units stale at walking speed. Sol's
  stock-cadence measurement for central-00d6.4.4: 95th percentiles of 15.6 (packet), 13.5 (extrapolated) and 13.4
  (true per-frame distance). Each sample reports both distances. Each core's updates are its zone session's, named by the client's
  ZoneEntry. It passes when the binary exits 0, the hold passes, both sessions camped and that check passes.
- Both mount the prepared client copy `STATE_ROOT/stock-client/game` read-only at `/eq` (never Brian's install;
  nothing derived from it is written), as Brian chose (option A), and pass `--install /eq --script l1 --inputs
  /inputs.jsonl` or `--install /eq --script follow` to the binary. `follow`'s `/hold.json` adds the second login
  as `second`; core-run writes it as `hold.json` in the run folder (mode 600) and removes it when the binary ends.
  `core/session.sh` scrubs every password in `/hold.json` from the log.

**The stream check** (central-00d6.3.3) holds the core's stream (`--stream`, central-00d6.3.2; record format in
Operations' client-stream page) against the observer's transcript:
- The stream's `stream` header lists the opcodes it records; only those are checked.
- Every server packet the transcript has in a zone session, before the server's disconnect (the core leaves the
  zone on it), with one of those opcodes must have exactly one record with the same `op` and `crc` (`zlib.crc32` of
  the body), counting duplicates. A packet without its record is `missing` and fails the check. A record without its
  packet is listed as `extra` and does not.
- The transcript's Nth zone session (a client session request starts one, even on a reused port; a retry before any
  reply does not) pairs with the stream's `entry` N: its records up to that `zone_left`. Records after the last
  `zone_left` belong to the next entry. File order is kept; `t` is not used, since it can step back a few ms.
- The report lists each missing packet (capture time, opcode, length) and each extra record, per entry.

**The binary's contract** (central-00d6.2.7, agreed 2026-12-07):
- build-server builds it with the server, from the same commit, and records its hash (`core_binary`).
  `core-run --build BUILD_DIR` (a build-server folder or its `build.json`) mounts that binary after checking its
  sha256, and records the build and commit. `--binary FILE` mounts any other binary instead (one of the two is
  required). It runs in the journey image, so a hand-built one must be built the same way or statically.
- It is called as `/core/client --hold /hold.json --login 127.0.0.1:5999 --events /out/events.jsonl
  --stream /out/stream.jsonl` (`--stream` since central-00d6.3.3).
- `/hold.json` holds `account`, `password` and optionally `character` (default `Clientab`). The binary never prints
  the password.
- World and zone addresses come from the servers.
- It plays L0 as the references do: log in, enter world, idle about 60 s after its ClientReady, camp, enter again
  from character select, idle, camp, and quit at character select. Its timing defaults are its own. With
  `--install /eq --script l1 --inputs FILE` or `--script follow` it plays L1 (above).
- `events.jsonl` has one JSON object per line, `{"t": seconds since start, "event": NAME, ...}`. The events are
  `login_accepted`, `server_selected`, `char_select` (`n`), `zone_entered` (`entry`), `camp_sent` (`entry`) and a
  last `exit` (`code`, `reason`; for code 11 also `step` and `waiting_for`). The L1 script adds `input` (`unix`,
  `kind`, and `key` or `text`, as in `inputs.jsonl`).

| Exit code | Meaning |
| --- | --- |
| 0 | the script complete |
| 1 | any other failure |
| 2 | usage error, or a bad `/hold.json` |
| 3 | refused by the seal check (the binary never ran) |
| 10 | login or entry refused |
| 11 | a server packet the real client waits for did not come |
| 12 | lost session |
| 101 | Rust panic |
| 124 | stopped at 600 s |

**core-diff** compares the run's client-to-server rows with each reference. A reference that is the run itself is
left out, so a reference can be compared with the others. At least two must remain. It uses compare's rules and
its differences-file format (`compare.differences`, `compare.verdicts`). Its phases are compare's plus one:
- `entry`: login, world and the first zone-in up to ClientReady;
- `gameplay`: both idles and camps;
- `relog`: the second world login and zone-in;
- `quit`: the world login after the second camp, and the login session after it.

All but `gameplay` are exact. On top of compare's rules it checks:
- **App counts** that compare leaves unchecked (the `gameplay` phase and unreliable rows): each must be within the
  references' range when the run or any reference sends that opcode.
- **Session counts:** phase `session`, group `STREAM/c2s/session`, opcode the session kind. Also counted:
  `resent`, reliable rows sent more than once (`copies`); `undecoded`, client datagrams the transcript could not
  decode; `crc_bad`, client rows whose CRC failed; `combined`, combined datagrams (`00 03`); and `app_combined`,
  application groups (`00 19`). The last two are read from the `raw-datagrams.jsonl` beside each transcript:
  core-run keeps one beside its copy, as the hold and the references do, and core-diff refuses a transcript without
  it. Combined datagrams count as sent, resends included. A reliable group counts once by its sequence, including
  one split across fragments; its resends are under `resent`. Each must be within the references' range.
- **Send intervals:** kind `interval`. This is the median gap of each client opcode that every reference sends at
  least 10 times in `gameplay`, and every gap between statistics requests in a session
  (`session_stats_request_first`, then `session_stats_request`). Each must be within the references' range widened
  by 0.05 s.

Any difference not listed in the core's differences file (in the Rust repository) fails the report.

Comparing each reference with the other two lists only bytes, ack counts and combined counts. What varies across
all three:
- the checksum packets from byte 8 on, in each world login;
- `OP_ApproveWorld` bytes 8-89, 254-255 and 257-258 in each world login, plus 193-195 in the later two;
- `OP_ZoneEntry` bytes 0-3 and 16-19;
- `OP_QueryUCSServerStatus` bytes 0-1;
- login acks (9-10) and zone acks (14-15);
- combined datagrams: world 4-5 and zone 15-49 (login 5); zone app groups 20-24 (world 4).

App counts never vary between references. Intervals: `OP_ClientUpdate` and `OP_FloatListThing` 1.017-1.026 s;
statistics requests 10.01-10.03 s, then 30.01-30.02 s.

#### Client core L1: the movement comparison (central-00d6.4.7, central-00d6.4.8, central-00d6.4.10)

`core-diff` against `references-l1` compares how a transcript's client moves, says and toggles run with the real
client's L1 references (`movement.py`); L0's phases are not compared there. It reads the `inputs.jsonl` beside each
transcript (the references' from stock-run `--l1`; a core-run's from the core's input events on the capture's clock)
and takes its own differences file, with phase `movement`.

```sh
scripts/qeynos2-journey core-diff TRANSCRIPT --references STATE_ROOT/stock-client/references-l1 \
  --differences L1_DIFFERENCES.json [--stream STREAM.jsonl] --opcodes STATE_ROOT/stock-client/patch_RoF2.conf --output DIR
```

- **Steps.** Each key down of `Up`, `Left` or `Right`, each run toggle (`Control_L` down) and each typed command
  starts a step, which lasts until the next. Steps are named by key, `toggle` or command text and numbered in order
  (`Up 2`, `/say Hello from L1 1`). The run's steps must be the references' (group `steps`).
- **Rows read:** the client's zone ClientUpdate (0x7dfc, decoded as native's PlayerPositionUpdateClient_Struct,
  sequence not read), SetRunMode (0x009f) and ChannelMessage (0x2b2d).
- **Figures per step** (the difference's kind; group the step):
  - `events`, the step's event updates as cadence classes them (below), and every update after `/camp` (outside
    cadence); its beats are left to cadence;
  - `moving_lag`, from the step's input to its first moving update;
  - while the key is held, over the moving updates: `anims`, their animations; `steady`, the largest speed (hypot
    of the X and Y deltas); `held_last`, the speed of the last update while held (the wall contact in the wall
    walk);
  - `stop_1_lag`, `stop_1_anim`, `stop_1_delta`, the first update after the key up;
  - `stop_2_anim`, the update after that;
  - `after_anims`, the animations of every update after the key up (of every update, in a step without a key);
  - a stop 1 that is a beat (central-00d6.4.10): when the first update after the key up still has a moving
    animation (12 or 27) and lies on the beat phase, it is the heartbeat landing inside the release lag, as in two of the
    references' releases. Neither it nor the release event after it is compared with the `stop_1_*` ranges, except
    that the beat must come no later than the references' latest `stop_1_lag` plus one frame (0.05 s); the
    release event's animation is `stop_2_anim`, and the beat's is left out of `after_anims`. `stop_decay` still
    checks the release.
  - a step the run has only beats in (central-00d6.4.10; a beat is an update cadence classes as one, or one at rest
    on the beat phase though just after a command): a figure no reference has is not reported, since a beat's phase
    decides whether one lands in a short step (the `/loc` step). Only the figures a resting beat gives are spared
    (`after_anims`, `distance`, `bearing`, `heading`, `turned`, `z_rest`); an event there still reports.
  - `distance`, from the last update before the step to its last, and, when that is at least 1 unit, `bearing`:
    the direction of that move less the heading at its end (2048 a circle, 0 straight ahead);
  - `heading`, the heading of its last update (the references face 0 until the first turn);
  - `turned`, the heading change over the step, each update's the short way round (2048 a circle);
  - `dheadings`, the delta headings seen;
  - `z_rest`, the Z values of its updates at rest;
  - `run_modes` and `run_mode_lag`, the SetRunMode bodies in order and the first one's lag;
  - `say_lag`.
- **Ranges.** Each figure is checked against all the references' values for the step, each reference included, so
  comparing a reference passes. A number must be within their range, widened by one frame (0.05 s) for times and by
  0.5 units for distance, except a figure that is 0 in every reference (no move while turning), which stays exact.
  Where they agree it is exact: the steady walk (0.64) and run (1.4933), and the SetRunMode bodies. A word
  (animations, delta headings, bodies) must be one they have; each Z at rest must be one some reference has at rest
  in that step. A figure every reference has and the run lacks is reported with `rust` null; one only the run has,
  with `native` null.
- **Envelope** (central-00d6.4.10): `events` must be within the references' range plus or minus one.
- **Cadence** (central-00d6.4.8, agreed with the L1 thread from the three references and Sol's beat-slot analysis;
  Brian chose option A). Where an update lands against an input depends on the client's heartbeat phase, so the gaps,
  the second stop packet and the ramp are held to the real client's rules, on the run alone (`movement.cadence`),
  from the last update at or before the first input to `/camp`. Rows name the step an update falls in.
  - `gap_floor`: no two updates are closer than 0.12 s (the references' closest pair is 0.131 s).
  - An update is an event when it comes within 0.65 s after an input (the latest such input explains it), or
    0.15-0.5 s after an explained event (explained by that event's input); every other update is a heartbeat.
    `event_count`: a command, a key press (Escape) or a run toggle (its `Control_L` and `r` entries together)
    explains at most one event, as in every reference. `event_order`: while a key is held, each event under 99 % of
    the top speed is faster than the moving update before it.
  - `beat_gap`: consecutive beats are 0.85-1.17 s apart, or within 0.15 s of k × 1.02 s (k 2-5) when beats were
    skipped. `skip`: each skipped slot, including those due after the last beat before `/camp`, has another update
    from 0.25 s before it to 0.15 s after it (the real client skips a beat under 250 ms after an update and keeps
    its phase; an event can carry the beat).
    `beat_after_event`: a beat comes at least 0.25 s after the update before it (checked only when its gap passed,
    so one bad beat gives one row).
  - `stop_2_time`: the second update after a key up comes 0.20-0.40 s after the first, or at least 0.20 s after it
    and on the beat phase (within 0.15 s of k × 1.02 s after the last beat, k ≥ 1). `stop_decay`: each update after the key up, until one is at rest, is
    at rest or slower than the one before and within 0.0005 of a × 0.625^m (m ≥ 1): a is the one before's speed
    when that one has animation 0, else any speed on the ramp.
  - `ramp`: each moving update while the key is held, up to wall contact (the first that advanced less than half
    its previous speed's travel), is within 0.005 of top × (1 - 0.625^k) or top (1.4933 running, 0.64 walking), and
    not slower than the fastest before it by more than 0.005. Frame counts are not taken from time: the real
    client's frames run 29-90 ms.
  - Near zero the decay's values lie close together, so a tiny second stop speed (0.0049 × 1.5) can still pass.
- **Says.** A say must have the references' length, and its bytes must equal theirs wherever they agree. A 4-byte
  word with a byte they disagree on is listed in the report (`varying`) and not compared: in the three references,
  bytes 76-83 of the targeted say, two f32s of about 0.148 and -106 whose exponent bytes (79, 83) happen to agree.
- **Own check** (`--stream`, the core's stream): `own` records and the client's ClientUpdates are paired in file
  order, one to one; each pair must agree on `x`, `y`, `z`, `dx`, `dy`, `dz` as f32 and on `heading`, `dheading`
  and `anim` as the wire's bit fields. A field that differs, or a count that differs, is a difference of kind
  `own` (group `own`), which the differences file cannot list. Without `--stream` (a reference has no stream) the
  report says the own records were not checked; core-run always passes the core's stream.

Comparing each of the three references passes with no rows. Changed copies of reference 3 fail with named rows:
a 1.3 s gap while held (`beat_gap`), a dropped held update (`skip`), an extra update 100 ms after a beat at rest
(`gap_floor`, `beat_gap`), an update repeated 100 ms after a held event or after `/say` (`gap_floor`, and
`event_order` or `event_count`), a third stop packet repeating or off the decay (`stop_decay`), a second stop off the decay (`stop_decay`),
a ramp speed off its curve (`ramp`).

#### Zoning (central-5xob)

`stock-run --zoning` checks one player crossing a zone line and back (Brian approved zoning, 2026-12-03):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --zoning
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --zoning
```

One client, one login, no `--relog`. The hold is `run --sealed --zoning`. Native also runs Qeynos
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
| Start | Qeynos2 (-625, 1300, 3.125), heading 0 (north). With one client, both servers seed Clientab and all five binds here. Rust needs `qeynos2-hunting-fast-zoning` from [Rust PR #82](https://github.com/thunderbump/bump-eqemu-rust/pull/82). With two clients, Rust runs `qeynos2-hunting-fast` and loads Clientab's starting pose from `state/clientab.pose`. | About 100 units of open ground (floor 0, no wall or tree on x -630..-620 in `qeynos2.map`) to the line: a straight 3.4 s run. x -625 sets the Hills arrival beside a usable mob (next row). |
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
    level3 (u32 at body length - 1046). Plain `--zoning` stays at level 1;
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

#### Character creation (central-vgod)

`stock-run --create` starts with Clientab on the account. The stock client opens Create Character, selects a
male human monk, chooses Agnostic and North Qeynos, turns off Tutorial and types `Arelan`. Enter World submits
the name and creation requests, then enters the new character automatically. The session closes the first-login
Copy Layout window, camps and quits to server select. Use this mode with one client. Its native references go in
`stock-client/references-create/`.

PEQ already has the matching `start_zones` row. Its `player_choice=1`, `player_race=1`, `player_class=7`,
`player_deity=396` and `zone_id=start_zone=2` put Arelan at (288, 344, 3.75), heading 128, in North Qeynos.
RoF2 also offers Crescent Reach, but selecting it yields “Missing Expansion.” The tutorial would enter the Mines
of Gloomingdeep, outside the hold.

Native answers the empty `OP_CharacterCreateRequest` with 21,933 bytes containing 109 stat allocations and
641 race/class combinations. It answers `OP_ApproveName` with `01` and the 96-byte `OP_CharacterCreate` with
`OP_SendCharInfo` listing Arelan and Clientab. The stock report compares the exchange order, creation table
digest, name approval, selected options and stats, character lists, first profile and camp. It omits randomized
appearance and character timestamps. Rust `79882f36` sends Clientab’s initial list and receives the empty
creation-screen request. The reply is missing (central-mrqk), so the session times out at `create_screen` and the hold closes.

#### Player death (central-vgod)

`stock-run --death` uses one client and the same zoning seed and bind as the Hills hunt. Clientab starts in
North Qeynos at (-625, 1300, 3.125), facing north. It strafes to x -957 before crossing the line. The Hills
arrival keeps x, beside the level-10 willowisp at (-957, -225), spawn 4393. Clientab backs into melee range
facing the wisp, targets it with F8 and attacks. The wisp is immune to the monk's weapon.

The pinned PEQ ruleset sets `Character:LeaveNakedCorpses=true` and `Character:RespawnFromHover=false`.
Native leaves a corpse in the Hills and sends Clientab straight to its first bind. The hover check is in
[`Client::Death`, lines 2131–2154](https://github.com/thunderbump/bump-EQEmu/blob/34865907d684df571c568948730f2ddadf520fe3/zone/attack.cpp#L2131-L2154).
From bind, Clientab runs north again. This crossing at x -625 lets the stock client receive its own corpse
in the Hills zone-in list. It camps there and quits to server select.

The report checks the wisp's immunity and hits, the player, killer and corpse IDs in `OP_Death`,
`OP_ZonePlayerToBind`, and the zone-change exchange. Native restores the monk at its bind with 31 HP and
21 endurance. On the second Hills entry, native sends `Clientab's corpse180` in `OP_ZoneEntry` before
`OP_ClientReady`. The comparison checks its name and ID, its position and heading against this run's last
player update before death, and the remaining spawn bytes where native references agree. Use
`stock-client/references-death/` for those references.

Rust `79882f36` reaches the same wisp. The monk damages it, and its return hits bring the monk to zero HP.
Rust continues combat there. The session times out at `player_death`.

#### Merchant trade (central-vgod)

`stock-run --merchant` starts Clientab facing Tubal Weaver (Qeynos2 spawn 10811) with a Rusty Short Sword
(item 5013) in slot 28. Clientab keeps its default binds and starts with no money. Native inserts the item
with the character seed. Rust loads the same item and starting pose from its v4 `clientab.pose` in
`qeynos2-hunting-fast` mode. The client opens the shop, sells the sword, buys a Torch (item 13002), closes
the window and camps. It enters again in the same process, camps and quits.

Native answers `OP_ShopRequest` and sends nine `OP_ItemPacket` wares. Clientab offers slot 28 through
`OP_ShopPlayerSell`. The stock UI quotes 28 copper. Native puts the sword in merchant slot 10, replies
with a sale price of 27 and sends `OP_MoneyUpdate` for 2 silver and 7 copper. Clientab buys one Torch
from merchant slot 8. Native sends the item for possessions slot 28, then an `OP_ShopPlayerBuy`
reply charging 10 copper. It confirms the close with `OP_ShopEndConfirm`. On relog `OP_PlayerProfile`
carries 1 silver and 7 copper, and `OP_CharInventory` carries the Torch and the seven original items.
The comparison checks the exchange order, wares and prices, coin balances, and items by slot and quantity.
Use `stock-client/references-merchant/` for this mode.

#### Hills hunt (central-azh0)

With one client, `stock-run --zoning --relog` crosses from Qeynos2 into Qeynos Hills.
Both one-client Hills hunts use the zoning seed and binds described above. The Rust hold uses
`qeynos2-hunting-fast-zoning` on first boot and on server restart.
Clientab targets the field rat with F8, sends `/consider`, kills it for level 2 and camps
without looting. It enters the Hills again, records `/loc` and camps. The comparison
checks the consider exchange, the fight, the saved profile and vitals, and the field
rat's corpse in the entry packets. Native sends the corpse as an `OP_ZoneEntry` before
`OP_ClientReady`, at the rat's final position and heading. It sends no `OP_ClientUpdate`
for the corpse in the ready batch. A missing consider reply is recorded as a difference.
Promote native runs to `stock-client/references-zoning-relog/`.

`stock-run --zoning --restart` plays the same hunt, then restarts the server and client
after the first camp. The level and earned experience persist. Native clears the NPC corpse
at restart. This combination uses `stock-client/references-zoning-restart/`.

With `--clients 2 --zoning --relog`, Clientcd fights in Qeynos2. Clientab fights in the
Hills, loots, returns to Qeynos2 to camp, then re-enters Qeynos2.

#### Two clients (central-enys)

`stock-run --clients 2` checks concurrent players from two accounts (central-obxs, Brian, 2026-12-02):

```sh
scripts/qeynos2-journey stock-run --native BUNDLE --clients 2
scripts/qeynos2-journey stock-run --server BIN --server-revision FULL_SHA --clients 2
```

- **The hold:** `run --sealed --second-account`: a second login (`stockcap2`, character `Clientcd`,
  seeded by native) in `hold2.json`, and a 6 GB unit for two 1536 MB clients.
- **The clients:** two containers join the hold, each with its own instance (`stock-client/` and
  `stock-client/client2/`), Xvfb display (:99 and :100: X's abstract socket belongs to the network namespace
  they share) and `/out` (`client/`, `client2/`). Both run the sealed check. `--cpus` is per client.
- **The session:** the first client logs in as before and enters the zone. The second launches only once the first
  is in the zone. Each then waits for the other in the zone, targets the nearest NPC with F8 (both get
  spawn 10863, a_large_rat001) and waits for the other's target. Clientab says `Hello from Qeynos` (central-212f). Both stay at the
  same seed position, within native's 200-unit say range, and exit after a five-second pause. They meet through files in a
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

  Rows without a checked CRC belong to neither client. All two-client transcripts recorded
  before central-iezo (3 native references, 15 runs) split exactly as under the old rule.
  Each session ends at its client's last packet (Brian, 2026-12-03), plus 0.1 s for native's answer to a final
  `session_disconnect` (central-iezo's clients quit cleanly): what the server sends after that reached a client that
  had exited, such as native's world-shutdown kick (`OP_GMKick`, `OP_SimpleMessage`) when the hold
  stops. References and runs are cut the same way.
- **Status:** `PASS` when both sessions passed, the hold passed and each client was sent the other's spawn under
  the ID the other client's own `OP_ClientUpdate`s carry (`peer_seen`). Both must receive the scripted line exactly once.
- **Comparison** (`stockcompare.compare_two`), per client, named `CHARACTER.check`, against `stock-client/references-two/`
  (each eligible reference delivered the scripted line once to each client):
  - the speaker, channel, language, language skill and text in each client's received `OP_ChannelMessage`;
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

The hold is `run --sealed --second-account --zoning`: both accounts, Qeynos2 and the Hills, a 6 GB unit.

| Decision | Value | Why |
| --- | --- | --- |
| Who zones | Clientab crosses to the Hills; Clientcd stays in Qeynos2 at the seed pose. | Clientab already has the zoning start (central-5xob); Clientcd's run is the one-client run unchanged. |
| Clientab's start | (-625, 1300, 3.125), heading 0. Native writes Clientab's starting pose into `character_data` and checks both characters' positions (`seed_positions`). Rust loads `state/clientab.pose`. | Both monks keep their binds at the normal seed in two-client zoning. |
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
    death, the death set without the experience packets: what follows `OP_Death` within 0.1 s and before the
    client's target clear, as a multiset (`OP_Death`,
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
    ID across the client's sessions in that zone). A respawn, such as round 2's rat, is checked through its target label instead. The current references
    were recorded with the headless seed (central-ewof): each seed login took an entity ID in that zone process
    first, so their later IDs are higher than on Rust and on native's SQL seed (a one-client stock client is 259
    there, 258 here). The offset ends when the references are next re-recorded;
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
| `corpse_carried` | Across the run's sessions and clients: a corpse in a zone-in spawn list (by the client's `OP_ClientReady` + 2 s) is one a client saw kept in that zone, by entity and the dead NPC's name; a kept corpse is in each zone-in to that zone within 400 s of death until looting or a server restart removes it; a corpse spawn later in a session is a violation. | A kept corpse stays in the zone (`--relog` round 2, the two-zone return and the shared fight's late entry meet it); an empty one is gone. |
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
The two Hills hunt folders were recorded for central-azh0 (Stack 013f255, native 34865907d, on 2026-12-06): each
run passed and, compared with the other two of its folder under 6a1ee69's rules, lists no differences.
`references-two/` was re-recorded with the say for central-212f (Stack fea9554, native 34865907d, on 2026-12-08):
each run passed with both clients receiving the line once, and compared with the other two lists no differences.
Its runs without the say are in `references-retired/pre-212f-two/`.

| Folder | Runs |
| --- | --- |
| `references/` (one client and `--relog`) | `20261205T072723Z-74be5c`, `080111Z-74c05c`, `083512Z-7fd0db` |
| `references-zoning/` (central-6t4s) | `20261205T220549Z-6db7c2`, `222404Z-afab63`, `224232Z-94a3bd` |
| `references-two/` (central-212f) | `20261208T214932Z-c63db4`, `215342Z-a2af37`, `215829Z-2836f8` |
| `references-two-zoning/` (central-6t4s) | `20261205T220933Z-571291`, `222746Z-ea34d2`, `224615Z-7cff75` |
| `references-two-zoning-relog/` (central-6uof) | `20261205T221614Z-1d4959`, `223425Z-1a6f85`, `225309Z-8b5fc9` |
| `references-zoning-relog/` (central-azh0, one client) | `20261206T210057Z-2f40a4`, `211250Z-8735e9`, `212445Z-1d843c` |
| `references-zoning-restart/` (central-azh0) | `20261206T210610Z-7a12d1`, `211803Z-642ed7`, `212955Z-a17bc6` |
| `references-two-shared/` | `20261205T074716Z-fc2706`, `082051Z-1bea97`, `085443Z-d8ea68` |
| `references-kick/` | `20261205T075256Z-5f05e4`, `090026Z-8cde34`, `091529Z-46ec5e` |
| `references-target-change/` | `20261205T075706Z-94cc57`, `083107Z-1c6d3a`, `090432Z-02b451` |

## Transcripts

Every hold, Rust or native, writes
`output/evidence/transcript.jsonl` (`transcript.py`). It is one passive
capture of every datagram on the server's login, world and zone ports, with
the session layer undone: CRC checked and stripped, compression undone,
combined packets, fragments and retransmissions resolved. Rows after the
session handshake record `crc` (`ok`, `bad` or null) and `framing`, the
layers they came through (`zlib`/`uncompressed`, `combined`,
`reliable`/`fragment`, `app_combined`), and every row but a mark names its
`client` port (`transcript.py` has the details). Each row is one application packet
(`stream`, `dir`, `reliable`, `seq`, `opcode`, `len`, `body` in hex), a
session row (ACK, keepalive and so on), or a mark where the hold or a restart started.
Login bodies and the first client world packet are redacted to their length.

With `--raw-datagrams`, the hold also writes `output/evidence/raw-datagrams.jsonl`: one `{"t", "src", "dst",
"payload"}` line per captured datagram, unredacted (`transcript.raw_lines`). Reliable app rows whose sequence
was sent more than once then carry `copies`, the number of copies seen.

## Native comparison

```sh
scripts/qeynos2-journey compare RUST_STOCK_RUN --references DIR \
  --differences /abs/bump-eqemu-rust/native-differences.json \
  [--opcodes BUNDLE/opcodes/patch_RoF2.conf] [--output report.json] [--emit unlisted.json]
```

Use a passing single-client Rust stock run and at least two passing native references. Each reference
contains a hold manifest and transcript. For `--create`, `--death` and `--merchant`, use
`references-create/`, `references-death/` and `references-merchant/`, respectively. Each manifest
must declare the matching `stock_mode`.
For a one-round comparison other than `--create`, the Rust transcript and every native transcript
end just before the first world session request after the first camp. Those references may play additional rounds.
The first reference in directory-name order is the baseline. Every additional reference contributes to the noise floor.

The comparison selects stock sessions by port and character using the stock-run session splitter.
Entry starts at login and includes the first zone session through the client's `OP_ClientReady`.
For a second round, relog begins when the client returns to world after camp, or at the fresh login after
the restart mark. It ends with the second round's client `OP_ClientReady`. Other application packets
belong to gameplay. A one-round run has no relog phase.

* In `--create`, entry includes the character creation exchange and Arelan's zone-in. Gameplay
  includes the camp, the return to character select and the quit to server select.
* In `--death`, each world handoff before camp starts another entry through the new zone's
  `OP_ClientReady`. This includes the first Hills entry, the return to bind and the second Hills
  entry with the corpse. The wisp fight, death and final camp belong to gameplay.
* In `--merchant`, the trade and camps belong to gameplay. Returning to world after the first camp
  starts relog, which includes the profile and inventory from the second zone-in.

* Reliable rows in `entry` and `relog` are exact. An opcode native sends and
  Rust does not is `missing`, the reverse is `extra`. `count`, `length` and
  `bytes` compare the k-th copy of each opcode. Spawns (`0x5089`, `0x6097`)
  are paired by name instead, and their spawn ID is skipped (ignored), as
  are the self spawn's position words (compared by range below). Only
  server-to-client spawns count; the client's own `0x5089` is an ordinary
  packet. A spawn
  name only one server sends is `missing` or `extra`, with the name in the
  difference's `spawn` field. Order covers every copy both servers
  send (the first k of an opcode both send k times). The check applies where all native references
  agree on the sequence of those copies within the group. An order difference cannot be listed. Each Rust copy uses the first reference that sent that copy of the opcode or named spawn.
  If native copies vary at a byte offset, the comparison ignores that offset across copies of the same
  opcode, or across spawns with the same base name for spawn packets.
* Reliable counts in entry and relog must fall between the smallest and largest native counts.
* Unreliable rows, and all of `gameplay`, are compared for `missing` and
  `extra` only.
* At entry the player's self spawn must be within one unit per axis and 64 heading ticks of
  the baseline, widened by the observed native spread for that zone and visit. In `--death`, this check
  covers all four entries. The scripted walk and combat approach depend on frame
  rate, distance to the rat and the number of approach taps. Their final position and update count have no fixed
  native target. The stock run checks its own second-round position against its first camp.

Every remaining difference must match a row of the Rust repository's
`native-differences.json`, a JSON array agreed with its owner:

```json
{"phases": ["entry", "relog"], "group": "zone/s2c/reliable", "opcode": "0x6506",
 "kind": "missing|extra|count|length|bytes", "bytes": [[0, 3]],
 "rule": "deliberate|range|ignored", "range": [1, 2], "reason": "one line",
 "native_ref": "file:line or null", "way_back": "one line or null", "bead": "central-xxxx or null"}
```

An optional `"modes": ["merchant"]` limits a row to the listed stock modes. Omit `modes` to apply
the row to every mode. Supply a non-empty list drawn from `default`, `restart`, `kick`,
`target-change`, `zoning`, `zoning-relog`, `zoning-restart`, `create`, `death` or `merchant`.
A plain `--relog` run uses `default`. Compare reports unused rows only for the current mode,
using their zero-based positions in the file. The separate `core-diff` files reject `modes`.

Spawn differences are reported per spawn, under its name without native's
MakeNameUnique suffix (`Clientab`, `a_large_rat`), in the difference's
`spawn` field. A row with an optional `"spawn"` key covers only that spawn;
a row without it covers every packet of the opcode. `bytes` are matched byte
by byte: each differing byte must be covered by exactly one matching row, so
one packet can hold a `deliberate` and an `ignored` part. A byte no row
covers is unlisted, and a byte two rows cover is `AMBIGUOUS`; both fail. A
`bytes` row cannot be a `range` (exit 2). A spawn name some native runs omit is noise, not `missing` or `extra`. A `range` row bounds the Rust
count or length. A `deliberate` row needs `way_back`. Anything unlisted
fails (exit 1), as does a failed spawn range check. A malformed file exits 2.
Unused rows are reported but do not fail. `--emit` writes the unlisted
differences as rows to fill in.

## Environment

Commands that run a container start their own `dockerd-rootless.sh` as a transient user systemd
unit, `eqemu-rust-journey-<id>.service`, on its own socket. The unit has
`RuntimeMaxSec=3600`, and a private RootlessKit state directory. If a killed
host process leaves a unit behind, later commands refuse to start until it
ends. Stop it with `systemctl --user stop 'eqemu-rust-journey-*'`. All commands share the data root
`~/.local/state/eqemu-rust-journey/docker-data`, which holds only the runtime
image. A non-blocking lock in that directory makes concurrent commands fail
instead of sharing it. The default image is the PR118 runtime image
`sha256:630e294d…`: Debian 12, Python 3.11 and OpenSSL 3 with the legacy
provider.

The sealed hold has loopback only. The server container has 2 GiB memory without swap, one CPU, 256 PIDs, a
read-only root filesystem, a private `/tmp`, all capabilities dropped except
`NET_RAW`, and `no-new-privileges`. Inputs and the harness copy are mounted
read-only, and the run's `output/` is the only writable mount. The host generates throwaway account credentials for each hold. Every JSON file the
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

The host checks inputs and environment. The guest starts the server, then captures during the hold.
Cleanup runs after success or failure. Native starts the database, inserts the fixture rows and verifies each character's pose
before starting loginserver, world and zone. Rust checks its endpoint line and initial load.
The hold watches the active server processes until the host creates `output/hold-stop`.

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
* `identity` records the staged maps along with the Rust binary and revision or the native bundle.
* `fixture` records the fixture constants used.
* `harness` records the Stack commit, whether the harness files were dirty,
  and the hash of each harness file that ran.
* `image`, `environment` (daemon record and container argv), `container`
  (exit, OOM, timeout), and `cleanup` (container and daemon) describe the
  environment.
* `guest` records process exits, log redactions and transcript statistics.
* `artifacts` gives paths to the server logs, guest log, evidence and state directory.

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

The offline tests cover the hold lifecycle, Rust startup records, seed positions, transcript decoding,
stock sessions, phase boundaries and native comparison rules. No test runs a candidate binary.
