"""Programmatic WebAssembly binary builder for Phase 3 conformance checks.

Builds valid MVP, multi-value, bulk-memory, SIMD (v128), exceptions (try_table),
tail-call, trap, and intentionally invalid Wasm binaries from the W3C spec.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass

MAGIC = b"\x00asm\x01\x00\x00\x00"


def _uleb(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _sleb(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if (n == 0 and (b & 0x40) == 0) or (n == -1 and (b & 0x40) != 0):
            out.append(b)
            return bytes(out)
        out.append(b | 0x80)


def _vec(items: list[bytes]) -> bytes:
    return _uleb(len(items)) + b"".join(items)


def _sec(sid: int, payload: bytes) -> bytes:
    return bytes([sid]) + _uleb(len(payload)) + payload


def _name(s: str) -> bytes:
    b = s.encode("utf-8")
    return _uleb(len(b)) + b


def _func_type(params: bytes, results: bytes) -> bytes:
    return b"\x60" + _uleb(len(params)) + params + _uleb(len(results)) + results


def _export_fn(name: str, idx: int = 0) -> bytes:
    return _name(name) + b"\x00" + _uleb(idx)


def _body(locals_spec: list[tuple[int, int]], code: bytes) -> bytes:
    locs = _vec([_uleb(c) + bytes([t]) for c, t in locals_spec])
    raw = locs + code + b"\x0b"
    return _uleb(len(raw)) + raw


I32 = 0x7F
I64 = 0x7E
V128 = 0x7B


@dataclass(frozen=True)
class WasmCase:
    id: str
    kind: str  # "eval" | "trap" | "invalid"
    wasm_b64: str
    export: str = "f"
    args: tuple[int, ...] = ()
    expect: int | list[int] | None = None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _single_fn_mod(params: bytes, results: bytes, locals_spec: list[tuple[int, int]], code: bytes, *, mem_pages: int | None = None, data_seg: bytes | None = None) -> bytes:
    parts = [MAGIC, _sec(1, _vec([_func_type(params, results)])), _sec(3, _vec([b"\x00"]))]
    if mem_pages is not None:
        parts.append(_sec(5, _vec([b"\x00" + _uleb(mem_pages)])))
    parts.append(_sec(7, _vec([_export_fn("f", 0)])))
    parts.append(_sec(10, _vec([_body(locals_spec, code)])))
    if data_seg is not None:
        parts.append(_sec(11, _vec([b"\x00\x41\x00\x0b" + _uleb(len(data_seg)) + data_seg])))
    return b"".join(parts)


def build_wasm_cases() -> list[WasmCase]:
    cases: list[WasmCase] = []

    # 1. MVP i32 add
    cases.append(WasmCase(
        "mvp/i32-add", "eval",
        _b64(_single_fn_mod(bytes([I32, I32]), bytes([I32]), [], b"\x20\x00\x20\x01\x6a")),
        args=(19, 23), expect=42,
    ))

    # 2. MVP iterative factorial (i64) -> stored in i32 via wrap
    fac_code = (
        b"\x41\x01\x21\x01"  # res = 1
        b"\x02\x40\x03\x40"  # block { loop {
        b"\x20\x00\x45\x0d\x01"  # br_if 1 (n == 0)
        b"\x20\x01\x20\x00\x6c\x21\x01"  # res = res * n
        b"\x20\x00\x41\x01\x6b\x21\x00"  # n = n - 1
        b"\x0c\x00\x0b\x0b"  # br 0 }}
        b"\x20\x01"
    )
    cases.append(WasmCase(
        "mvp/i32-factorial", "eval",
        _b64(_single_fn_mod(bytes([I32]), bytes([I32]), [(1, I32)], fac_code)),
        args=(10,), expect=3628800,
    ))

    # 3. MVP memory load/store with data segment
    cases.append(WasmCase(
        "mvp/memory-data-sum", "eval",
        _b64(_single_fn_mod(b"", bytes([I32]), [], b"\x41\x00\x2d\x00\x00\x41\x01\x2d\x00\x00\x6a\x41\x02\x2d\x00\x00\x6a", mem_pages=1, data_seg=bytes([10, 20, 12]))),
        args=(), expect=42,
    ))

    # 4. Multi-value return (i32, i32)
    cases.append(WasmCase(
        "multivalue/swap-pair", "eval",
        _b64(_single_fn_mod(bytes([I32, I32]), bytes([I32, I32]), [], b"\x20\x01\x20\x00")),
        args=(3, 7), expect=[7, 3],
    ))

    # 5. Bulk memory (memory.fill + memory.copy)
    bulk_code = (
        b"\x41\x00\x41\x07\x41\x04\xfc\x0b\x00"  # memory.fill(0, 7, 4)
        b"\x41\x10\x41\x00\x41\x04\xfc\x0a\x00\x00"  # memory.copy(16, 0, 4)
        b"\x41\x13\x2d\x00\x00"  # load8_u(19) -> 7
    )
    cases.append(WasmCase(
        "bulk-memory/fill-and-copy", "eval",
        _b64(_single_fn_mod(b"", bytes([I32]), [], bulk_code, mem_pages=1)),
        args=(), expect=7,
    ))

    # 6. SIMD v128 i32x4.splat + i32x4.add + extract_lane 2
    simd_code = (
        b"\x20\x00\xfd\x11"  # i32x4.splat(x)
        b"\x41\x05\xfd\x11"  # i32x4.splat(5)
        b"\xfd\xae\x01"      # i32x4.add
        b"\xfd\x1b\x02"      # i32x4.extract_lane 2
    )
    cases.append(WasmCase(
        "simd/i32x4-splat-add", "eval",
        _b64(_single_fn_mod(bytes([I32]), bytes([I32]), [], simd_code)),
        args=(37,), expect=42,
    ))

    # 7. Tail call (return_call)
    tc_types = _vec([_func_type(bytes([I32, I32]), bytes([I32]))])
    tc_funcs = _vec([b"\x00", b"\x00"])
    tc_exports = _vec([_export_fn("f", 0)])
    # f(n, acc): if n == 0 return acc; else return_call f(n-1, acc+n)
    b0 = _body([], b"\x20\x00\x45\x04\x40\x20\x01\x0f\x0b\x20\x00\x41\x01\x6b\x20\x01\x20\x00\x6a\x12\x00")
    b1 = _body([], b"\x20\x01")
    tc_mod = MAGIC + _sec(1, tc_types) + _sec(3, tc_funcs) + _sec(7, tc_exports) + _sec(10, _vec([b0, b1]))
    cases.append(WasmCase("tail-call/sum-down", "eval", _b64(tc_mod), args=(100, 0), expect=5050))

    # 8. Exceptions (try_table + throw + catch)
    ex_types = _vec([
        _func_type(bytes([I32]), bytes([I32])),  # fn
        _func_type(bytes([I32]), b""),           # tag
    ])
    ex_funcs = _vec([b"\x00"])
    ex_tags = _vec([b"\x00\x01"])
    ex_exports = _vec([_export_fn("f", 0)])
    # block (result i32) { try_table (catch 0 0) { local.get 0; throw 0; } unreachable }
    ex_code = (
        b"\x02\x7f"
        b"\x1f\x40\x01\x00\x00\x00"  # try_table void [catch tag=0 -> label=0]
        b"\x20\x00\x08\x00"          # throw 0
        b"\x0b\x00\x0b"              # end try_table, unreachable, end block
    )
    ex_mod = MAGIC + _sec(1, ex_types) + _sec(3, ex_funcs) + _sec(13, ex_tags) + _sec(7, ex_exports) + _sec(10, _vec([_body([], ex_code)]))
    cases.append(WasmCase("exceptions/try-table-catch", "eval", _b64(ex_mod), args=(99,), expect=99))

    # 9. Sign-extension ops (i32.extend8_s)
    cases.append(WasmCase(
        "sign-ext/i32-extend8-s", "eval",
        _b64(_single_fn_mod(bytes([I32]), bytes([I32]), [], b"\x20\x00\xc0")),
        args=(0xFF,), expect=-1,
    ))

    # 10. Traps: div_s(INT_MIN, -1), div_by_zero, OOB memory load, unreachable
    cases.append(WasmCase(
        "trap/i32-div-s-overflow", "trap",
        _b64(_single_fn_mod(bytes([I32, I32]), bytes([I32]), [], b"\x20\x00\x20\x01\x6d")),
        args=(-2147483648, -1),
    ))
    cases.append(WasmCase(
        "trap/i32-div-zero", "trap",
        _b64(_single_fn_mod(bytes([I32, I32]), bytes([I32]), [], b"\x20\x00\x20\x01\x6d")),
        args=(10, 0),
    ))
    cases.append(WasmCase(
        "trap/memory-oob-load", "trap",
        _b64(_single_fn_mod(b"", bytes([I32]), [], b"\x41\x80\x80\x04\x28\x02\x00", mem_pages=1)),
    ))
    cases.append(WasmCase(
        "trap/unreachable", "trap",
        _b64(_single_fn_mod(b"", b"", [], b"\x00")),
    ))

    # 11. Invalid modules that WebAssembly.validate MUST reject
    cases.append(WasmCase("invalid/bad-magic", "invalid", _b64(b"\x00NOPE\x01\x00\x00")))
    cases.append(WasmCase("invalid/bad-version", "invalid", _b64(b"\x00asm\x02\x00\x00\x00")))
    cases.append(WasmCase("invalid/stack-type-mismatch", "invalid", _b64(_single_fn_mod(b"", bytes([I32]), [], b"\x42\x01"))))  # i64.const where i32 expected
    cases.append(WasmCase("invalid/truncated-section", "invalid", _b64(MAGIC + b"\x01\x10\x01\x60")))
    cases.append(WasmCase("invalid/undeclared-local", "invalid", _b64(_single_fn_mod(b"", bytes([I32]), [], b"\x20\x05"))))

    return cases
