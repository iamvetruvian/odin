# Odin Zero-Regression Testing Harness

Modular, offline-first, memory-safe, monotonic-ratcheting verification harness for Odin. Every improvement in lint cleanliness, performance, memory, allocation counts, agent token efficiency, standards conformance, driver compatibility, or visual accuracy becomes the strict new baseline below which nothing may regress.

## Suites

| Suite | Tiers | What It Gates | Baseline |
|---|---|---|---|
| `s01_lint` | B,C,D | `blood --json lint` (0 errors, 0 new/increased warnings or advice; fails loudly on check-stage errors) | `harness/baselines/lint.json` |
| `s02_blood_unit` | A,B,C,D | `blood check` + memory-capped subsystem-chunked `blood test` (+ batched fuzz seed sweep in C/D) | Pass/fail |
| `s03_kept_guard` | A,B,C,D | Every `bind.Pack` persisted type golden-tested in `kept_tests.blood` / `pins_tests.blood` + `// shortcut:` test scanner | Static guard |
| `s04_linux_e2e` | B,C,D | Compiled `./odin`: CLI click/eval/styles/audit/PNG/PDF, `PR_SET_PDEATHSIG` orphan reap, live TLS 1.3/1.2 + untrusted CA reject, MCP stdio, WebDriver Origin/Host 403 + Classic + BiDi WS, Xvfb X11 GUI | Live E2E |
| `s05_microbench` | C,D | 6 low-RAM engine `blood bench` suites (`html`, `css`, `js`, `layout`, `paint`, `wasm`) + `bench_web_*` (heavy): `min_ns`, `allocs`, `heap_bytes`, `buffer_copies` | `harness/baselines/microbench.json` |
| `s06_perf_memory` | B,C,D | Binary size, cold start, 1-page mem (PSS w/ RSS fallback), 4-worker crawl time/peak mem + strict `(title, links, text_len)` parity, offline JS/DOM score | `harness/baselines/perf_memory.json` |
| `s07_agent_mcp` | B,C,D | `odin mcp` schema/20-page/10-click tokens & bytes, word recall %, 3-app replay token budget & strict 100% bug-quote recall | `harness/baselines/agent_mcp.json` |
| `s08_conformance` | B,C,D | Monotonic passlist across ECMAScript (75), Wasm 3.0 (18), html5lib `.dat` (26), WPT core (34) + optional `.harness-cache/corpora/*` | `harness/baselines/conformance.json` |
| `s09_driver_compat` | B,C,D | WebDriver Classic + BiDi capability passlist (iframes, shadow DOM, actions, intercepts, cookies, preloads, prompts, viewport/tz, print, tabs, element screenshot) | `harness/baselines/driver_compat.json` |
| `s10_visual_reftest` | B,C,D | 14 WPT-style reftests + 6 golden scenes (`320x240`) with spec-built `OdinTestFont` (`ahem_minimal.ttf`) and pure-Python PNG diff (`harness/out/visual/*_diff.png`) | `harness/baselines/visual_goldens/` |
| `s11_sanitizers_fuzz` | C,D | Sequential memory-capped `--release --asan/--ubsan/--guard/--tsan` + 5 VM `std.Tape` + 3 native `(seed: u64)` fuzzers (`bt1_` token capture) | Pass/fail + `Bugs.md` |
| `s12_replay_corpus` | C,D | 12-site local replay corpus: load median/p95, 12-tab mem/CPU, `quiet_names.blood` markers (+ `quiet_tests.blood` when heavy allowed) | `harness/baselines/replay_corpus.json` |

## Tiers & Commands

| Tier | Command | Purpose |
|---|---|---|
| **A** | `python3 harness/verify.py --tier A --target engine/url` | Fast inner loop (scoped `blood test` + `kept_tests` guard) |
| **B** | `python3 harness/verify.py --tier B --write-bugs` | Pre-merge gate (lint, chunked tests, persistence, E2E, perf/mem, MCP, conformance, driver, visual) |
| **C** | `python3 harness/verify.py --tier C --write-bugs` | Nightly deep (adds microbenchmarks, extended seed sweeps, sanitizers, `std.Tape` fuzzers, 12-site replay) |
| **D** | `python3 harness/verify.py --tier D --write-bugs` | Release gate (higher fuzz budget & expanded crawl) |

## Memory-Safety & CI-Only Policy

> **Strict rule for constrained local hosts:** Never run ANY tests or `blood` commands locally on this host (`blood check`, `blood lint`, `blood test`, `blood build`, `blood bench`, `harness.self_tests`, or `./odin`). Use static checks locally (`rebrand.py --check-idempotent`, `rebrand_check.py`, `s03_kept_guard`, `s13_brand_audit`, `s14_devtools --tier A`, YAML/partition/`ast.parse` checks) and run all builds, checks, and tests exclusively in GitHub Actions CI after pushing to `main`.

On hosts with 15–16 GiB RAM (such as GitHub-hosted CI runners), compiling Blood test chunks that reach `page.Page.new()` can use ~10–12 GiB in Blood `0.0.26`'s `dispatch` query stage. When running in CI or capable environments, all `blood` invocations automatically use:

- `--max-mem 5G` (via `systemd-run --user --scope -p MemoryMax=5G -p MemoryHigh=4096M -p MemorySwapMax=1G`, configurable via `ODIN_HARNESS_MAX_MEM` or `'none'`)
- `--jobs 1` (`BLOOD_JOBS=1`, configurable via `ODIN_HARNESS_JOBS`)
- `--threads 2` (`BLOOD_THREADS=2`, configurable via `ODIN_HARNESS_THREADS`)
- Heavy `page.Page.new()` chunks (`engine/web`, `engine/page`, `ui`, `desk`, `sound`, `user32`, `engine/js#heavy*`, `root#i*`, `databases_tests`, `files_tests`, `private_tests`, `quiet_tests`, `sheet.blood`, `bench_web_*`) are cleanly skipped when `MemAvailable < 12 GiB` unless `--include-heavy` is passed (with `--heavy-mem 11G`).

## Useful Flags

- `--list`: List all auto-discovered suites in `harness/suites/`.
- `--suite s06_perf_memory s08_conformance`: Run specific suites only.
- `--self-test`: Run all 11 fault-injection tests proving every gate catches real regressions.
- `--init-baseline`: Create missing baseline JSON/PNG files (never overwrites existing baselines).
- `--ratchet`: Promote strict improvements into baselines when zero regressions occurred.
- `--write-bugs`: Regenerate `Bugs.md` from all discovered `BugRecord` findings.
- `--json`: Emit machine-readable JSON output.

## Optional Upstream Conformance Corpora

```bash
python3 harness/tools/fetch_corpora.py html5lib-tests   # or: test262 wasm-spec wpt all
```

Fetched repos live in `.harness-cache/corpora/` (gitignored) and are auto-discovered by `s08_conformance`.

## GitHub Actions CI Optimizations & Wiring New Tests

`.github/workflows/ci.yml` encodes five optimizations that keep full parallel CI green on 16 GiB GitHub-hosted runners. Apply them whenever new tests, folders, or shards are wired into CI.

### 1. Runner Disk, Swap Sizing & `room.sh` (`check`, `test`, `build-dev`)

All three Blood-compiling jobs share the same swap setup before `actions/cache@v4`:

- Delete unused pre-installed runner SDKs (`/usr/local/lib/android`, `/usr/share/dotnet`, `/opt/ghc`, `/opt/hostedtoolcache/CodeQL`, `/usr/local/share/boost`, `/usr/local/.ghcup`) first so `/mnt` has ample free space.
- Reserve `8192 MB` free on `/mnt`, skip swap allocation if `< 3072 MB` remains, cap `/mnt/room` at `16G`, and set `vm.swappiness=10`.
- `blood check`, `test` (`${{ matrix.chunk.cmd }}`), and `build-dev` (`blood build`) all run under `shell: bash .github/room.sh {0}` (`MemoryMax=13G` cgroup scope with `prlimit --core=0:unlimited`) so peak compiler memory swaps rather than freezing the 16 GiB runner VM.
- Prevents both OOM kills (`exit 137`) on ~10–12+ GiB `page.Page` / `with_lab` cohorts and `/mnt` disk exhaustion (`No space left on device`).

### 2. Avoid Blood `0.0.26` Non-Test File `scope=local` 1-Hop Widening

Passing a non-test production `.blood` file path (for example `engine/page/protocol.blood`, `page.blood`, or `loader.blood`) to `blood test` triggers widening to sibling `*_tests.blood` files plus 1-hop callers across the workspace, and warm cache hits lift the 500-test cap. On `engine-page-inline`, that compiled ~1,600+ tests across `page`, `js`, and `odin` into one `cohort.bin` and starved the 16 GiB runner VM at `59m 01s`. Switching to exact `<namespace>.<test name>` targets dropped it to **`11m 53s` PASS**.

| Target Form | Blood Behavior | When to Use in CI |
|---|---|---|
| Directory (`engine/page/devtools`, `browser`, `vulkan`, `plugin`) | Runs tests in that folder (`scope=reaching`) | Default for all non-`engine/page` subsystems and `engine/page/devtools` |
| Pure `*_tests.blood` list (`engine-page-tests-a`, `engine-page-tests-b`, `engine-page-tests-c`) | Runs only tests in those files (no caller widening) | When splitting a heavy folder |
| Exact `<namespace>.<test name>` via Python `subprocess.call` (`engine-page-inline`, `engine-page-lab-a`, `engine-page-lab-b`) | Runs only the named tests; handles apostrophes/backticks/spaces safely without moving upstream tests | When a split folder has inline `test "..."` blocks or a single `*_tests.blood` exceeds ~500 tests |
| Non-test production `.blood` file path | Widens to sibling `*_tests.blood` + 1-hop callers; cache hits lift 500-test cap | **Never use in CI** |

### 3. Post-Sync 20-Shard CI Layout (`477` files, `5,713` tests)

All `67` test-bearing files (`1,341` tests) under `engine/page/` are partitioned into 7 disjoint shards with zero overlap and zero gaps:

| Shard | Selection | Files | Tests | Target Form |
|---|---|---:|---:|---|
| `engine-page-tests-a` | `[a-m][^/]*_tests.blood` (excl. `lab_tests.blood`) | 24 | 257 | Pure `*_tests.blood` list |
| `engine-page-tests-b` | `[n-r][^/]*_tests.blood` | 10 | 289 | Pure `*_tests.blood` list |
| `engine-page-tests-c` | `[^a-r/][^/]*_tests.blood` | 14 | 182 | Pure `*_tests.blood` list |
| `engine-page-inline` | Non-`*_tests.blood` files outside `devtools/` | 14 | 26 | Exact `page.<name>` targets |
| `engine-page-lab-a` | `engine/page/lab_tests.blood` (`a`–`m`) | 1 | 314 | Exact `page.<name>` targets |
| `engine-page-lab-b` | `engine/page/lab_tests.blood` (non-`a`–`m`) | *(same 1)* | 254 | Exact `page.<name>` targets |
| `engine-page-devtools` | `engine/page/devtools` | 4 | 19 | Directory target |

The remaining `410` test-bearing files (`4,372` tests) use 13 pure directory-target shards (0 non-test file paths passed directly to `blood test`):

| Shard | Directory Targets | Files | Tests |
|---|---|---:|---:|
| `engine-web-layout` | `engine/web engine/layout` | 58 | 1,556 |
| `engine-css-font` | `engine/css engine/font` | 55 | 560 |
| `engine-js` | `engine/js` | 35 | 341 |
| `net-fido` | `net fido` | 31 | 196 |
| `processes-system-sound` | `processes system sound` | 41 | 159 |
| `browser` | `browser` | 27 | 307 |
| `profile-adblock` | `profile adblock` | 27 | 104 |
| `agent-driver` | `agent driver` | 18 | 105 |
| `vulkan` | `vulkan` *(Linux-only)* | 3 | 12 |
| `plugin` | `plugin` | 6 | 37 |
| `engine-other` | `engine/{audio,crypto,dom,gl,html,media,paint,pdf,rtc,spell,url,wasm}` | 65 | 486 |
| `ui-devtools` | `ui devtools` | 3 | 237 |
| `access-desk-user32-window` | `access desk user32 window` | 41 | 272 |

`cocoa/`, `tools/`, and root `*.blood` currently contain `0` tests. Keep heavy shards roughly `<= 400–500` tests (~10–20 min each); split any shard that regularly climbs past ~20–25 min.

### 4. Concurrency, Timeouts & Caching

- `BLOOD_JOBS: 1` on `test` shards (prevents two concurrent heavy `dispatch` phases from thrashing swap); `BLOOD_JOBS: 2` on `check` and `build-dev`.
- `timeout-minutes: 60` on `test`, `check`, `build-dev`, and `harness` (absorbs ~2× GitHub-hosted runner speed variance).
- `--timeout 90` per test and `fail-fast: false` on matrices so one failure never hides others.
- `actions/cache@v4` caches `~/.cache/blood` keyed by `runner.os`, `runner.arch`, `workspace.blood`, and `.github/blood.sh`.

### 5. Checklist When Wiring New Tests or CI Shards

1. Put new tests in dedicated `*_tests.blood` files (never inline in widely imported production `.blood` files).
2. Confirm whether an existing directory-target shard already covers the path. Add a new dedicated directory shard for any new top-level directory (`cocoa/`, `tools/`, etc.).
3. If splitting a shard, use one of the three safe target forms in §2 (never pass non-test `.blood` file paths) and preserve the SDK cleanup + swap block if adding a new Blood job.
4. Before pushing CI edits, verify statically (without running `blood` locally): `yaml.safe_load` parses cleanly; all `.blood` files on disk matching `^test "` (tracked + untracked) partition with zero overlap and zero gaps; inline Python selectors pass `ast.parse` and resolve against the repo tree; and `python3 tools/rebrand_check.py` exits `0`.

## Adding New Features, Tests & Strict Baselines

1. **Blood unit/regression test:** Add a `test "..."` block in the owning `*_tests.blood` file (avoid `// shortcut:`, `silent_catch`, `assertless_test`, `conditional_assert`). Always add new tests in dedicated `*_tests.blood` files — never inline in core production `.blood` files — and follow the CI sharding checklist above if adding a new top-level folder or heavy suite. `s02_blood_unit` picks it up automatically.
2. **Engine microbenchmark:** Add `pub fn bench_<name>(mut b: std.perf.Bencher) -> u64` (no `needs`/`fails`/`requires`/generics) in `engine/<subsys>/<subsys>_bench.blood` and register it in `STANDARD_BENCHES` in `harness/suites/s05_microbench.py`. Run with `--init-baseline`, then `--ratchet` after optimizations.
3. **Persisted disk format:** Bump the format number, decode old bytes, and add golden hex roundtrip bytes in `kept_tests.blood` / `pins_tests.blood`. `s03_kept_guard` enforces this automatically.
4. **Conformance case:** Append to `harness/fixtures/conformance/html5lib_core.dat`, `ecmascript_core.json`, `wasm_core.py`, or `wpt_core.html`. Lock in `FAIL -> PASS` fixes with `--suite s08_conformance --ratchet`.
5. **Visual reftest or golden:** Add a `ReftestCase` or `GoldenCase` in `harness/fixtures/visual/cases.py` (using `OdinTestFont` for font-independent text metrics). Run `--suite s10_visual_reftest --init-baseline` for new goldens.
6. **Structure-aware fuzzer:** Add a `test "fuzz ..." (seed: u64, mut t: std.Tape)` file (prefer `caps: []` and no `page.Page` so it stays under `5G`) to `TAPE_FUZZ_FILES`, or a native `(seed: u64)` PRNG fuzzer to `NATIVE_FUZZ_FILES` in `harness/suites/s11_sanitizers_fuzz.py` when hitting Blood VM limits.
7. **New suite:** Drop `harness/suites/sNN_name.py` exporting `SUITE = SuiteSpec(...)`. `harness/registry.py` auto-discovers it with zero changes to `verify.py`.
