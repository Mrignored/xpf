XuiFactor engine binaries are no longer bundled into the XPF source tree.
XPF 1.6.2 requires XuiFactor v0.8.0. install.sh downloads the architecture-matched
release archive and its .sha256 sidecar from XUI_FACTOR_REPO (default Mrignored/XuiFactor),
verifies the checksum, and only then performs an update. This avoids shipping a stale
or mismatched engine inside the web panel source bundle.
