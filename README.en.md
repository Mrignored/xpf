## v1.5.2 changes

* Fixes traffic-impact totals for legacy engines that logged cumulative `extra_all_time` snapshots: each snapshot is converted into the newly added delta before totals and 24-hour figures are calculated.
* Newer `extra_up` / `extra_down` per-tick events continue to be summed directly.
* Adds a regression test covering mixed legacy and current event formats.

# XuiFactor Web Panel

A web panel (and `xfp` terminal tool) for [XuiFactor](https://github.com/PdYrust/XuiFactor) - traffic multipliers ("factors") for 3x-ui 3.x. The official `xui-factor` binary stays the engine; the panel only manages it.

## Install (one line)

```sh
bash <(curl -Ls https://raw.githubusercontent.com/Mrignored/xpf/main/install.sh)
```

The installer downloads the latest release, installs xui-factor and its service, then asks whether you want the web panel (port 909 by default, username/password, optional domain or IP SSL via Let's Encrypt).
Unattended: `... --yes --port 909 --username admin --password 'Pass#1234' --domain panel.example.com` (`--ip-cert`, `--no-ssl`, `--no-web`, `--version v1.1.0`).

## v1.5.1 changes

* Initial dashboard rendering is decoupled from the `traffic_applied` audit-log aggregation.
* Traffic impact is calculated in a single aggregate pass instead of two scans.
* Recent non-traffic events are found by inspecting at most the latest 512 event rows.
* Factored-client totals are calculated in SQL without building a full in-memory coverage map.
* Existing factor records, panel configuration, and the bundled `xui-factor` engine are left unchanged by this panel update.

## Features

* Inbound factors (by inbound ID) and per-client factors (e-mail + inbound ID): set, edit, delete, bulk select, search, pagination.
* Dashboard (active factors, extra traffic counted, latest events), reports/audit log with filters. In v1.5.1, the initial dashboard no longer waits for the large traffic audit aggregation; impact metrics load separately, the aggregate uses one pass, recent non-traffic events are selected from a bounded 512-row tail, and factored-client counts use SQL aggregation.
* Backup & restore (small factor-only backups, full database copy, download/upload), safe restore onto another server (clients matched by e-mail).
* Maintenance: disable/enable globally, clear all factors, remove the factor records from the database, remove only the web panel or everything.
* Light/dark theme in the style of 3x-ui; Persian and English UI.
* Updates: check GitHub releases and update from the dashboard or with `xfp update`.
* Everything is also available from the terminal: run `sudo xfp` (menu) or `xfp help`.

## Publish on GitHub

1. Create a **public** repository and copy this project into it (keep `vendor/` and `.github/`).
2. `bash tools/set-repo.sh USER/REPO` (sets your repository in `install.sh` and the READMEs).
3. `git add -A && git commit -m "v1.1.0" && git push -u origin main && git tag v1.1.0 && git push origin v1.1.0` - the workflow creates the GitHub Release.
4. Users install with the one-liner above.

## Release a new version

Copy the new files into the repo, then `bash tools/release.sh 1.2.0 "note"` (bumps `__version__`, commits, tags `v1.2.0`, pushes). Installed panels show the update within the hour (or immediately with the check button).

## Updating a server

Dashboard -> "Check for updates" -> "Update now", or `xfp update` (asks `Update to release vX? [y/N]`), `xfp update --check`, `xfp update --archive release.tar.gz` (offline). A factor backup is taken first, the previous files are kept in `/opt/xui-factor-panel.bak`, and a failed update is rolled back automatically. Config, password, certificates, database and factors are never touched.
Updates run code from your repository as root: enable two-factor authentication on your GitHub account.

## Behaviour notes (v1.3)

* The factor is >= 1 (engine limit). `0.5` is not possible with the official engine; the panel refuses it with a clear message.
* **Nodes:** install the factor on the master only (it factors node traffic once). A panel that is a node refuses ticks by default (`role: node`). The "Factor on nodes" switch (Maintenance) or `xfp node-factor on|off` flips the engine's `factor_on_managed_node` and restarts the service. Enable it only when the master does not factor the same clients, otherwise traffic is multiplied twice.
* The engine identifies clients by e-mail: renaming a client in 3x-ui makes it a new client; set its factor again.
* Clients are listed in the same order as the 3x-ui clients page (by client id).
* Fonts: drop a `.woff2` (e.g. `Vazirmatn.woff2`) into `xfpanel/web/fonts/` and the panel uses it automatically; otherwise system fonts are used.

## Limits

SQLite databases only for the web panel (CLI works with PostgreSQL); the bundled engine is `linux_amd64` (put an `arm64` release into `vendor/` for ARM). Python 3.8+ is required (installed automatically).

License: AGPL-3.0 (same as XuiFactor).
