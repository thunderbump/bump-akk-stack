# Nightly database backup

At 03:30 local time the user timer dumps `peq` from `eqemu-upstream-mariadb-1`
and `eqemu_login` from `eqemu-login-mariadb-1` into separate compressed SQL files.
Each day's directory under `/mnt/eqemu-nas/db-dumps/YYYY-MM-DD/` contains a
`SHA256SUMS` file. After a successful run, the script removes directories
dated more than 14 days before today. A missing mount or failed dump skips pruning.

## Install as bump

The user needs Docker access, write access to the mounted NAS, and zstd.
Enable lingering with `loginctl enable-linger bump` so the timer runs after logout.

```sh
mkdir -p ~/.local/bin ~/.config/systemd/user
install -m 0755 scripts/backup-live-db ~/.local/bin/
install -m 0644 scripts/systemd/eqemu-db-backup.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now eqemu-db-backup.timer
```

## Check

```sh
systemctl --user list-timers eqemu-db-backup.timer
journalctl --user -u eqemu-db-backup
```

For a scratch run, set `BACKUP_MOUNT` to a writable mountpoint and
`BACKUP_TARGETS` to space-separated `container:database:name` entries.
`RETAIN_DAYS` overrides the retention period.

## Restore

The full runbook is on the Operations site (bump-akk-stack documentation,
"Restore the live game databases"). In short, for one day's directory:

```sh
cd /mnt/eqemu-nas/db-dumps/YYYY-MM-DD
sha256sum -c SHA256SUMS   # no SHA256SUMS means that night failed; use another day
docker compose -f ~/.local/share/eqemu-upstream/compose.yaml stop eqemu-server
zstd -dc upstream-peq.sql.zst | docker exec -i eqemu-upstream-mariadb-1 \
    sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mariadb -uroot'
docker compose -f ~/.local/share/eqemu-upstream/compose.yaml start eqemu-server
```

Each dump carries its own `CREATE DATABASE` and `USE`, and drops and recreates
every table. `login-eqemu_login.sql.zst` restores the same way into
`eqemu-login-mariadb-1`. A failed night retries every 30 minutes, up to 6 times.

## Undo

```sh
systemctl --user disable --now eqemu-db-backup.timer
rm ~/.config/systemd/user/eqemu-db-backup.{timer,service} ~/.local/bin/backup-live-db
systemctl --user daemon-reload
```
