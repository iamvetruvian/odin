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

## Memory-Safety Flags

On hosts with 15–16 GiB RAM running desktop apps, compiling Blood test chunks that reach `page.Page.new()` can use ~10–12 GiB in Blood `0.0.25`'s `dispatch` query stage. All `blood` invocations automatically use:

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

## Adding New Features, Tests & Strict Baselines

1. **Blood unit/regression test:** Add a `test "..."` block in the owning `*_tests.blood` file (avoid `// shortcut:`, `silent_catch`, `assertless_test`, `conditional_assert`). `s02_blood_unit` picks it up automatically.
2. **Engine microbenchmark:** Add `pub fn bench_<name>(mut b: std.perf.Bencher) -> u64` (no `needs`/`fails`/`requires`/generics) in `engine/<subsys>/<subsys>_bench.blood` and register it in `STANDARD_BENCHES` in `harness/suites/s05_microbench.py`. Run with `--init-baseline`, then `--ratchet` after optimizations.
3. **Persisted disk format:** Bump the format number, decode old bytes, and add golden hex roundtrip bytes in `kept_tests.blood` / `pins_tests.blood`. `s03_kept_guard` enforces this automatically.
4. **Conformance case:** Append to `harness/fixtures/conformance/html5lib_core.dat`, `ecmascript_core.json`, `wasm_core.py`, or `wpt_core.html`. Lock in `FAIL -> PASS` fixes with `--suite s08_conformance --ratchet`.
5. **Visual reftest or golden:** Add a `ReftestCase` or `GoldenCase` in `harness/fixtures/visual/cases.py` (using `OdinTestFont` for font-independent text metrics). Run `--suite s10_visual_reftest --init-baseline` for new goldens.
6. **Structure-aware fuzzer:** Add a `test "fuzz ..." (seed: u64, mut t: std.Tape)` file (prefer `caps: []` and no `page.Page` so it stays under `5G`) to `TAPE_FUZZ_FILES`, or a native `(seed: u64)` PRNG fuzzer to `NATIVE_FUZZ_FILES` in `harness/suites/s11_sanitizers_fuzz.py` when hitting Blood VM limits.
7. **New suite:** Drop `harness/suites/sNN_name.py` exporting `SUITE = SuiteSpec(...)`. `harness/registry.py` auto-discovers it with zero changes to `verify.py`.
