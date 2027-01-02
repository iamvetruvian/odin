# Fork Notes

This repository (**Odin**) is a fork of [G-man3207/Hemoglobin](https://github.com/G-man3207/Hemoglobin). This file records intentional divergences and upstream sync baselines to preserve during future syncs.

## Full Project Rebrand & Current Baseline

- **Current synced upstream baseline:** `G-man3207/Hemoglobin` **`v0.10.4`** (`f7b38c14b`), synced from prior baseline `37f513d38` (`v0.7.3+`, Odin commit `7228fa8`). Blood toolchain stays at `0.0.26` (`workspace.blood`), `package.lock` unchanged.
- **Project version:** Odin tracks its own version starting at `0.0.2` (`package.blood`, `browser/browser.blood` `VERSION`, `packaging/io.github.iamvetruvian.odin.metainfo.xml`, `driver/wants.blood`, `browser/newer_tests.blood`).
- **Full rebrand:** CLI (`odin`), namespaces (`odin`, `odin.*`), C FFI symbols (`odin_*`), trusted JS bridge (`engine/web/script/odin.blood`), WebDriver (`browserName: "odin"`), MCP (`{"name":"odin"}`), User-Agent, 40-byte cache header (`net/boxes.blood`), OS storage paths (`~/.local/share/odin`, `~/.cache/odin`, `~/.config/odin/plugins`, `~/Library/Application Support/odin`, `%LOCALAPPDATA%\Odin`), `OD[Trident]N` wordmark, and Nordic Gold (`#d99b26`) palette.
- **Auto-updater & PGO:** `browser/newer.blood` points `RELEASES` to `https://github.com/iamvetruvian/odin/releases/latest` with Odin's real Ed25519 `RELEASE_KEYS` (configured in `53b4bdd13`). `tools/pack.py` keeps `PROFILES = {}` because upstream `profile-22` (and earlier `profile-16`) profiles are trained on pre-rebrand `hemo.*` symbols; regenerate with `tools/train.py`. `tools/pack.py` adopts upstream's `tools/ready.blood` precompile step (`blood run odin.ready.main`) and two-step Windows ARM packing (`--arm`).
- **Rebrand tooling (`tools/rebrand.py`, `tools/rebrand_check.py`):**
  - `tools/rebrand.py` handles `c"hemoFill:"` (`Fill` added to macOS ObjC selector rule) and `\nhemo.` string-literal escapes (`(r"\\nhemo\.([A-Za-z_])", rf"\\n{cli}.\1")`).
  - `tools/rebrand_check.py` (wired into `harness/suites/s13_brand_audit.py`) allowlists the single base64 video test payload line in `vulkan/pretend_tests.blood` containing an accidental `hEMo` substring.
- **Attribution:** GPL-3.0 `LICENSE` stays verbatim; upstream credit is preserved in `README.md`, `AGENTS.md`, `HYPHENS-LICENSE.txt` (with appended `jieba` MIT block), and this file.

## Intentional Divergences (Preserved Across `v0.10.4` Sync)

### 1. New-Tab Ambient Gold Glow & SIMD Curtain Dithering
- Native `-odin-curtain` vertical-column height-field gradient (`engine/css/{style,gradient,text}.blood`, `engine/layout/gradient.blood`, `engine/paint/{canvas,shade,tone}.blood`, plus match arms in `gradient_tests.blood` and `graph_tests.blood`) alongside upstream's `.Conic` gradient variant.
- Static dual-layer `in oklab` `-odin-curtain` bloom behind `#start > * { z-index: 1; }` (`inset: 5.5% 0 -5.5% 0;`) with `--glow-*` / `--glow-pill` tokens, disabled under `max-height: 460px`, `prefers-contrast: more`, and `forced-colors: active`.
- 8×8 Bayer ordered SIMD dithering (`BAYER8`) in `engine/paint/shade.blood` for non-`.Linear` gradients, tested in `engine/paint/canvas_tests.blood`.

### 2. Sidebar Spaces UI (`#space-row` dropdown, no `#dots`)
- Keeps `#space-row` (`#here` dropdown switcher + `#trash-space` delete button) in `ui/interface.blood` and removes `#dots` / `#more-spaces` / `#spaces-bar`.
- Adopts upstream's `Ctrl+Alt+PageUp`/`PageDown` GNOME shortcuts, `Ctrl+T` space-name search, and `rows_at = new Map` animation fix.

### 3. Unified Bookmarks, 3-Mode Bar & Privacy Controls (`eac0bcf35`, `c470fbe44`, `f3d23f4c0`)
- Unified `[Bookmarks]` (`OTHERS`) with automatic `LEGACY_BAR` migration from `[Bookmark bar]`, 3-mode `BarMode` (`always` / `new` / `never`), sidebar `#books` row backed by `[Bookmarks]`, and `Ctrl+Shift+B` toggling between `never` and the last shown mode in both top-tab and sidebar layouts.
- Keeps `"Show recently visited pages"` (`places`) + `recent_limit` (1–8) slider; turning `places` off also hides `"Reopen the last N tabs"` preview titles.
- Keeps `"Show title bar"` (`title_bar`, `${profile}/titlebar`) with `Order.Buttons` (macOS) / `tell_buttons(0, 0)` (Windows) and `sync_title_bar_setting` called after the `[name]` loop in `draw_settings()`.

### 4. Downloads Page, Save As, `downloads.unfinished` & Proxy Profiles
- Keeps Odin's `#downloads-page`, `#loads` SVG ring, EWMA speed/ETA, JSON history at `${profile}/downloads`, `download-dir`, `ask-download`, `save-dir`, private `0o600` temp `.part` streaming, `PendingSave` / `Writing.Relocate`, `#pick` fallback, and `Ctrl+J` opening `#downloads-page`.
- Stores upstream's binary `Unfinished` (`DOWNLOAD_FORMAT = 1`) at `${profile}/downloads.unfinished` (`save_unfinished_downloads` / `recall_unfinished_downloads` in `profile/unfinished.blood`, updated in `profile/broken_tests.blood`) so it does not collide with Odin's JSON `${profile}/downloads` or `Browser.save_downloads()`.
- Adopts upstream's `sync_piece` fsync durability, `ENOSPC` recovery, 1 s `Lookout` check, `News.Kept` (`Open` / `Show in folder` toast), and keyboard nav + right-click context menu on both `#loads` and `#downloads-page`.
- Keeps HTTP/HTTPS/SOCKS5 proxy profiles, pattern routing (`p.rules`), `proxy_local`, `Tube`-based `Net.tunnel`, `#proxy-section`, and `#proxies` menu alongside upstream's per-user `own_proxies` / `by_suite` (`Net.has_proxy(user)`).

### 5. 2-Root DevTools (`SPEC-01` / `SPEC-02` / `SPEC-03`)
- Commits `938943aac`, `39fe647a1`, and `b65a46321` (plus follow-up fixes through `d64147d9d`) replace upstream's retired `ui/tools.blood`, `browser/tools.blood`, and `engine/page/tools.blood` with Odin's 2-root architecture: `devtools/` and `engine/page/devtools/` + `engine/css/diagnose.blood`.
- Keeps `DevToolsPrefs` (`DEVTOOLS_FORMAT = 1`), closure-free `ShowRun` event loop in `ui/shell.blood` (avoids Blood's 4,096-type `second_class_closure` limit in `agent/mcp.blood`), `AskBinary` / `ToldBytes` / `ToolsAsk` / `ToolsReply` in `engine/page/protocol.blood`, `odin.runBinary` strictly inside the `!kept` branch of `engine/web/script/odin.blood`, `with_overlay: bool = false` alongside `half: layout.Half = .Both` so overlays never bake into `Still.picture`, and docked DevTools auto-retargeting across top-tab Split View panes.
- Ports upstream's retired DevTools fixes (`wire` size + `unpacked` tooltip in `devtools/router.blood` and `devtools/ui/network.blood`, tab-switch staleness guards in `devtools/ui/elements.blood`, and `p.update_layout()` in `engine/web/applied.blood`).
- Enforced by `harness/suites/s14_devtools.py` (blocking CI gate) and `s03_kept_guard.py`.

### 6. Settings Overhaul & `"Try Notes"` URL
- Adopts upstream's `#parts` left sidebar, sticky `#in-settings` live search, `.tick` toggle switches, `From another browser`, `Home button`, `reopens`, `card` (GPU acceleration), and `plugin/` system.
- Keeps `"Appearance"` / `"Theme"` headings, `#bar-setting`, `title_bar`, `recent_limit`, `#proxy-section`, and `#downloads-section` (`e.id !== 'proxy-section' && e.id !== 'downloads-section'`).
- Points `"Try Notes"` in `ui/interface.blood` (and its assertion in `ui/ui_tests.blood`) to `https://github.com/iamvetruvian/odin/tree/main/plugin/examples/notes` because the published `v0.0.2` tag predates `plugin/examples/notes`.

### 7. Regression Harness, CI Workflows & Strict CI-Only Policy
- `harness/` verification suites (`s01_lint` through `s14_devtools`) plus `architecture.md`, `blood_bible.md`, and `Bugs.md`.
- `s02_blood_unit.py` adds `"vulkan"` to `NON_ENGINE_DIRS`; `s03_kept_guard.py` covers `profile/unfinished.blood`, `DOWNLOAD_FORMAT`, `ThirdTabs`, and `FourthTabs`.
- **Strict permanent CI-only policy (`AGENTS.md`, `harness/README.md`):** Never run ANY tests or `blood` commands locally on this constrained host (`blood check`, `blood lint`, `blood test`, `blood build`, `blood bench`, `harness.self_tests`, `./odin`). Local verification is static checks only; all builds, checks, and tests run exclusively in GitHub Actions CI after pushing to `main`.
- **`.github/workflows/ci.yml`:**
  - Keeps `brand` job (including `s13_brand_audit` and `s14_devtools --tier A`), `BLOOD_JOBS: 1` on `test` (`2` on `check`/`build-dev`), `timeout-minutes: 60`, `--timeout 90`, and SDK cleanup + dynamic swap (`8192 MB` `/mnt` reserve, `16G` cap, `vm.swappiness=10`).
  - Adopts `shell: bash .github/room.sh {0}` (`MemoryMax=13G`) on `blood check`.
  - Runs 18 disjoint test shards across all `477` test-bearing files (`5,713` tests) with **0** non-test production `.blood` file paths passed directly to `blood test`: 6 `engine/page` shards (`tests-a`, `tests-b`, `inline`, `lab-a`, `lab-b`, `devtools` — `67` files / `1,341` tests) plus 12 directory-target shards (`engine-web-layout`, `engine-css-font`, `engine-js`, `net-fido`, `processes-system-sound`, `browser`, `profile-adblock-agent-driver`, `vulkan`, `plugin`, `engine-other`, `ui-devtools`, `access-desk-user32-window`).
- **`.github/workflows/release.yml`:** Preserves Odin's `workflow_run` trigger, `SHA256SUMS` Ed25519 signing, and `gh release upload --clobber` while adopting upstream's parallel `windows-aarch64` build + two-step `arm` packaging, APT mirror timeout/retry, dynamic swap block, and `room.sh` for Linux packing.
- **`.github/workflows/{mac,win}.yml`:** Preserves Odin's `devtools`, `engine/page/devtools`, and `plugin` coverage (`vulkan` is Linux-only).
- **`packaging/io.github.iamvetruvian.odin.metainfo.xml`:** Keeps the `0.0.2` `<release>` entry.
- **`harness/baselines/perf_memory.json`:** Intentionally left unedited until post-sync CI measures the new binary (`s06_perf_memory` is `continue-on-error: true` in `ci.yml`).

## Upstream Sync History
- `v0.7.1` (`ac4bbc6a9`) → `v0.7.3+` (`37f513d38`, Odin commit `7228fa8`).
- `v0.7.3+` (`37f513d38`) → `v0.10.4` (`f7b38c14b`, current working tree sync on top of Odin `v0.0.2` / `d893f34d9`).
