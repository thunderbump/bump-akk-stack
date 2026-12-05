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

## Undo

```sh
systemctl --user disable --now eqemu-db-backup.timer
rm ~/.config/systemd/user/eqemu-db-backup.{timer,service} ~/.local/bin/backup-live-db
systemctl --user daemon-reload
```
