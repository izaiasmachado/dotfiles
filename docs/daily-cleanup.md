# Daily disk cleanup

Docker images and build cache pile up fast (on one Mac they reached over 70 GB). A launchd agent runs [cleanup/daily-cleanup.sh](../cleanup/daily-cleanup.sh) every day at 13:00 and removes only what rebuilds itself.

## What it removes

| Step | Command | Why it is safe |
|------|---------|----------------|
| Docker build cache older than 3 days | `docker builder prune -af --filter until=72h` | Only makes the next build slower |
| Unused Docker images older than 7 days | `docker image prune -af --filter until=168h` | Images used by any container (running or stopped) are kept; the rest are pulled or built again when needed |
| Old Homebrew downloads and versions | `brew cleanup --prune=7` | Installed versions are kept |

It never touches Docker **volumes** or **containers**, since those can hold databases. Clean them by hand after checking `docker volume ls` and `docker system df -v`.

If OrbStack is not running, the Docker steps are skipped instead of starting it.

## Install

```bash
make cleanup
```

This writes `~/Library/LaunchAgents/dev.dotfiles.daily-cleanup.plist` from the template [cleanup/daily-cleanup.plist](../cleanup/daily-cleanup.plist), pointing at this checkout, and loads it. Run it again after moving the repo. `make all` includes it.

If the Mac is asleep at 13:00, launchd runs the job when it wakes.

## Run now, check, remove

```bash
launchctl kickstart "gui/$(id -u)/dev.dotfiles.daily-cleanup"
```

```bash
tail -n 20 ~/Library/Logs/dotfiles/daily-cleanup.log
```

```bash
launchctl bootout "gui/$(id -u)/dev.dotfiles.daily-cleanup"
```

To change the schedule or the retention windows, edit the plist template or the script and run `make cleanup` again.
