# Install the engine and the panel with one command

On the **Master** server, with 3x-ui already installed, as `root`:

```sh
bash <(curl -Ls https://raw.githubusercontent.com/Mrignored/xpf/main/install.sh) --web
```

It installs the XuiFactor engine and the XPF panel, then asks for the port, username, password and domain. Nodes do not need it. To update an existing install, run `xfp update`.

## v1.6.5 changes

* **New panel design:** a fixed, labelled sidebar; a dashboard that shows each inbound's factor; the Vazirmatn font bundled with the panel; light and dark themes.
* **Phones:** bottom navigation, and tables shown as stacked blocks without sideways scrolling.
* **Client factors:** the priority order is shown on the page, differing per-inbound factors are listed, and bulk buttons appear only after a selection.
* **Maintenance:** split into four tabs. Clicking `DELETE` copies it (also over plain HTTP).
* The engine stays at `0.8.2`; factors and the database are unchanged.

## v1.6.4 changes

* **A client factor always wins:** a factor set on a client (panel, API or `xfp set-client EMAIL FACTOR`) applies to all of its inbounds on the Master and Nodes, whether or not the inbounds have factors. A client without one gets the inbound factor. Removing it returns the client to the inbound factor. Factor `1` exempts a client.
* Fixed: after disabling and enabling factoring, some inbound factors stayed paused (engine `0.8.2`).
* Fixed: restoring a backup turned an e-mail-wide client factor into a single-inbound one.
* Security: a negative `Content-Length` is rejected, so a request can no longer exhaust server memory.
* Purge and restore stop when the safety backup cannot be created.

## v1.6.3 changes

* Fixes database lock-ups, high CPU and an unreachable 3x-ui panel after a few days of use (mostly with `legacy_owner`). The fix is in engine `0.8.1`, which this release installs.
* `traffic_applied` is now one row per client per hour instead of one per tick. Dashboard statistics add up `ticks=N`.

## v1.6.2 changes

* Added `legacy_owner` alongside `skip`, `min`, and `max` in the Maintenance-page policy control. It deterministically selects the owner rule by normal priority and then smaller rule ID, applying that factor to the client’s entire aggregated usage on that physical host.
* Raised the minimum XuiFactor engine version to `0.8.0`. The installer and release workflow pin the engine version and verify downloaded assets with SHA-256.
* `legacy_owner`, `min`, and `max` do not split usage per inbound. Exact per-inbound accounting requires the shim on the physical host that runs those inbounds.
* The known `min` edge case remains: if an overlapping inbound has no explicit factor rule, the client may still be skipped.

## v1.6.1 changes

* Added a Maintenance-page control for XuiFactor `multi_inbound_policy`, with `skip`, `min`, and `max` choices, current-value loading, and explanatory help text.
* Added authenticated `GET/POST /api/factor/policy`; only documented values are accepted. Config writes are atomic and preserve unrelated settings, file ownership, and permissions.
* If `xui-factor.service` is active, changing the policy restarts only that service. On restart failure, the previous config is restored and a rollback restart is attempted. Xray, 3x-ui, databases, factor rules, and traffic counters are not modified.
* The UI explicitly warns that `min` and `max` do not attribute bytes per inbound; they select one factor for a client’s aggregated usage on that physical host.
* A test against the official 0.7.0 binary found a `min` edge case: if an overlapping inbound has no explicit factor rule, the engine still skips the client even with `min` configured. The UI warns about this. In the same case, `max` applies the highest explicit factor to the client’s aggregated usage.

## v1.6.0 changes

* Client-specific factors can now be set globally by e-mail. A global client rule applies to every inbound on the Master and every managed Node connected to that Master.
* Precedence is: global per-email client rule; otherwise the matching inbound factor; otherwise the default factor `1`.
* Setting a global client factor disables/removes legacy inbound-specific single-client rules and overrides for that e-mail, while retaining inbound scopes as fallbacks. Removing the global rule returns the client to its inbound factor (or `1`).
* The UI, API and CLI now support global client factors and the `global_client` filter. The legacy inbound-specific `set-client EMAIL INBOUND FACTOR` command remains available.
* A new inbound scope is rejected if its factor differs from an active overlapping scope on the same host. Explicitly configuring the same factor on every overlapping inbound is supported. An inbound without a scope still has effective factor `1`, so it conflicts with another overlapping inbound scoped at a different factor.

## v1.5.4 changes

* New Maintenance storage card reports SQLite database/WAL size, total audit events, and `traffic_applied` count.
* Poll interval and audit retention can be changed from the dashboard using validated choices, atomic config writes, and preservation of unrelated SQLite settings.
* If the factor service is active, settings are applied by restarting it; on restart failure the previous config is restored.
* Starting point for around 300 clients: `poll_interval=15s`, `audit_retention=24h`, `auto_cleanup=true`. Twenty-four-hour retention preserves complete last-24-hour traffic-impact metrics.

## v1.5.3 changes

* Sets XuiFactor `0.7.0` as the minimum engine baseline for Master/Node traffic attribution; already-installed newer engines are preserved and never downgraded.
* Uses the fixed upstream `0.7.0` release assets and verifies their pinned SHA-256 before extraction and installation (AMD64 is bundled; ARM64 is downloaded when needed).
* Preserves `/etc/xui-factor/config.json`, validates the installed version, `doctor`, and service state, and restores the previous engine/config files if installation or health validation fails.
* The dashboard updater now validates engine health (minimum `0.7.0`) in addition to Python imports and the web service; it will not report a successful update when the engine is unhealthy.
* Existing panel UI and API features are retained; this release focuses on the installer, health checks, and engine version alignment.

**Compatibility note:** XuiFactor `0.7.0` documents Master/Node support. This XPF release was integration-tested against the actual 0.7.0 binary using a synthetic SQLite Master database with per-Node traffic counters and staged installer upgrades. That is not a live test against your production 3x-ui database. 3x-ui `3.13.0` is the current stable release as of 2026-12-25; after upgrading it, run `xfp doctor` and verify traffic accounting with a test client on the Master and each Node.

# XuiFactor Web Panel

A web panel (and `xfp` terminal tool) for [XuiFactor](https://github.com/PdYrust/XuiFactor) - traffic multipliers ("factors") for 3x-ui 3.x. The official `xui-factor` binary stays the engine; the panel only manages it.

## Install (one line)

```sh
bash <(curl -Ls https://raw.githubusercontent.com/Mrignored/xpf/main/install.sh)
```

The installer downloads the latest release, installs or verifies the pinned xui-factor engine and its service as needed, then asks whether you want the web panel (port 909 by default, username/password, optional domain or IP SSL via Let's Encrypt).
Unattended: `... --yes --port 909 --username admin --password 'Pass#1234' --domain panel.example.com` (`--ip-cert`, `--no-ssl`, `--no-web`, `--version v1.1.0`).

## v1.5.1 changes

* Initial dashboard rendering is decoupled from the `traffic_applied` audit-log aggregation.
* Traffic impact is calculated in a single aggregate pass instead of two scans.
* Recent non-traffic events are found by inspecting at most the latest 512 event rows.
* Factored-client totals are calculated in SQL without building a full in-memory coverage map.
* Existing factor records and panel configuration are left unchanged by a panel-only update. Engine upgrades preserve the prior service state and use the pinned official engine package.

## Changes in 1.5.3

* Bundled the verified official XuiFactor `0.7.0` Linux AMD64 archive; ARM64 is fetched from the official release and checksum-verified.
* Client coverage now displays multiple independent factors for clients shared across Nodes.
* Overlap checks reject same-Node/global conflicts but allow independent scopes on different Nodes.
* Client rule and override state is scoped to the requested inbound.
* Enabling `factor_on_managed_node` is blocked on Master/Standalone panels.
* Engine upgrades preserve the previous service active/enabled state; panel updates no longer start an intentionally stopped factor service. The staged installer tests cover fresh installation and upgrade from a 0.6.0 binary while preserving a custom SQLite path.

## Features

* Inbound factors (by inbound ID) and global per-client factors (e-mail across all inbounds/managed Nodes): set, edit, delete, bulk select, search and pagination.
* Dashboard (active factors, extra traffic counted, latest events), reports/audit log with filters. In v1.5.1, the initial dashboard no longer waits for the large traffic audit aggregation; impact metrics load separately, the aggregate uses one pass, recent non-traffic events are selected from a bounded 512-row tail, and factored-client counts use SQL aggregation.
* Backup & restore (small factor-only backups, full database copy, download/upload), safe restore onto another server (clients matched by e-mail).
* Maintenance: disable/enable globally, clear all factors, remove the factor records from the database, remove only the web panel or everything.
* Light/dark theme in the style of 3x-ui; Persian and English UI.
* Updates: check GitHub releases and update from the dashboard or with `xfp update`.
* Everything is also available from the terminal: run `sudo xfp` (menu) or `xfp help`.

## Publish on GitHub

For the detailed Windows PowerShell publishing steps and the Master/SQLite migration runbook, see [`PUBLISH-UPGRADE-FA.md`](PUBLISH-UPGRADE-FA.md).

1. Create a **public** repository and copy the complete release bundle into it. Keep `.github/`, `tests/`, `tools/`, and the verified AMD64 engine archive under `vendor/`.
2. `bash tools/set-repo.sh USER/REPO` (sets your repository in `install.sh` and the READMEs).
3. `git add -A && git commit -m "v1.1.0" && git push -u origin main` - after tests pass, the workflow creates the matching tag and GitHub Release automatically; do not create the tag manually.
4. Users install with the one-liner above.

## Release a new version

Copy the new files into the repo, then `bash tools/release.sh 1.2.0 "note"` (bumps `__version__`, commits, tags `v1.2.0`, pushes). Installed panels show the update within the hour (or immediately with the check button).

## Safe 3x-ui migration (Master + SQLite)

**For a normal XPF update to 1.6.0:** do not run `clear-all` or `purge`, and do not reinstall the engine unnecessarily. Take a full backup and update from the dashboard; existing factor rules, overrides and traffic counters are preserved. The purge flow below is only for a separate 3x-ui migration where you intentionally want to recreate every factor from scratch.

If you plan to upgrade 3x-ui and recreate factor rules from scratch:

1. First create a full database backup with `sudo xfp backup --full` and keep the printed path. The smaller safety backup created by `xfp purge` is not a substitute for a full DB backup.
2. Run `sudo xfp clear-all` first. It performs a final `tick` and removes all existing rules/scopes/overrides.
3. Then run `sudo xfp purge`; it stops/disables the service and drops only `xui_factor_*` tables.
4. `purge` does not reset 3x-ui's own `client_traffics` counters or subtract extra bytes previously applied. Client traffic counters and history remain intact.
5. Upgrade 3x-ui and let its database migrations finish. Then update XPF to the latest published release from the dashboard. Because `xfp purge` removed the old unit, the installer recreates the service with verified engine `0.7.0`; the existing engine config is preserved.
6. Verify with `sudo xfp doctor`, `sudo xfp node-factor status`, `sudo xui-factor --config /etc/xui-factor/config.json report`, and `sudo xui-factor --config /etc/xui-factor/config.json reconcile --dry-run`. On the Master, `factor_on_managed_node` must remain off.
7. The optional XuiFactor `factor shim` is off by default; do not enable it for a Master/Node setup.
8. Test one client with a factor on a local inbound and one on a node inbound. Recreate production factors only after traffic and reports look correct.

## Updating a server

Dashboard -> "Check for updates" -> "Update now", or `xfp update` (asks `Update to release vX? [y/N]`), `xfp update --check`, `xfp update --archive release.tar.gz` (offline). A factor backup is taken first, the previous files are kept in `/opt/xui-factor-panel.bak`, and a failed update is rolled back automatically. Config, password, certificates, database and factors are never touched.
Updates run code from your repository as root: enable two-factor authentication on your GitHub account.

## Factor behaviour and limits

* **Precedence:** a global per-email client factor applies to all of that client's inbounds on the Master and managed Nodes, overriding inbound factors. Without a global client factor, the inbound factor applies; without either, the effective factor is `1`. Explicit engine excludes remain higher priority.
* **Master/Node:** run XuiFactor on the Master only in a Master-with-Nodes setup. The official 0.8.0 engine applies the global e-mail rule to local Master usage and managed-Node traffic. Do not install a second engine on managed Nodes or enable `factor_on_managed_node` on the Master.
* **Xray counter limitation:** ordinary Xray usage counters aggregate by e-mail. If the same client is on multiple inbounds on the same physical host with different effective factors (for example, one inbound explicitly scoped at `1.5` and another with no scope, whose default is `1`), ordinary counters cannot attribute bytes to each inbound. With `multi_inbound_policy=skip`, the engine refuses to guess. Explicitly setting the same factor on every overlapping inbound is supported; the panel rejects a new scope that differs from an active overlapping scope. Xray gRPC Shim can split supported local-host Xray traffic, but it is not a general solution for multiple inbounds on the same remote Node. Different physical Nodes have independent `node_client_traffics` counters.
* Setting a global client factor removes that e-mail's legacy per-inbound client rules and overrides so they cannot outrank the global factor; inbound scopes are retained. Removing the global client factor returns the client to the inbound scope (or factor `1`).
* The factor is >= 1 (engine limit). `0.5` is not possible with the official engine; the panel refuses it with a clear message.
* The engine identifies clients by e-mail: renaming a client in 3x-ui makes it a new client; set its factor again.
* Clients are listed in the same order as the 3x-ui clients page (by client id).
* Fonts: drop a `.woff2` (e.g. `Vazirmatn.woff2`) into `xfpanel/web/fonts/` and the panel uses it automatically; otherwise system fonts are used.

## Limits

SQLite databases only for the web panel (CLI works with PostgreSQL). The verified official XuiFactor `0.7.0` AMD64 archive is bundled under `vendor/`; ARM64 is downloaded from the official release when needed and checked against a pinned SHA-256. Python 3.8+ is required (installed automatically).

License: AGPL-3.0 (same as XuiFactor).

## Build a complete offline bundle

This bundle includes the full XPF source, tests, GitHub workflows, and the verified official XuiFactor 0.8.0 AMD64 archive. Rebuild the ZIP on Linux with `zip`, `tar`, and `sha256sum` installed:

```bash
bash tools/build-full-bundle.sh
```

The default output is `dist/xpf-v1.6.0-full-source.zip`. The builder verifies the bundled AMD64 archive and its contents. If an ARM64 archive is also placed in `vendor/`, it verifies and includes that too; otherwise the installer fetches the official ARM64 asset online and verifies its pinned SHA-256. No 0.6.0 engine archive is included in the release bundle.
