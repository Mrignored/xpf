XuiFactor engine bundle information
===================================

This XPF release pins the official XuiFactor engine v0.7.0.

Bundled asset:
- amd64: xui-factor_v0.7.0_linux_amd64.tar.gz
  SHA-256: c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3

ARM64 asset (not bundled in this release):
- xui-factor_v0.7.0_linux_arm64.tar.gz
  SHA-256: 482e548665671a20c9dd8aeb812fdec451c17d2c69f266ffb10d766288491fc6

The installer uses the bundled AMD64 archive offline. On ARM64 it downloads the
official matching release asset and verifies its pinned SHA-256 before extraction.
The official engine source is not forked or modified by this project.
