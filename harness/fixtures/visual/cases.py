"""Deterministic 320x240 visual reftests and golden render scenes for `s10_visual_reftest`.

All cases use either pure CSS geometry, inline SVG, Canvas 2D, or our
spec-built `OdinTestFont` (`ahem_minimal.ttf`) served via `@font-face` so
results never depend on installed host fonts.
"""
from __future__ import annotations

from dataclasses import dataclass

FONT_FACE = """
@font-face {
  font-family: 'OdinTestFont';
  src: url('/fonts/ahem_minimal.ttf') format('truetype');
  font-weight: 400;
  font-style: normal;
}
"""


@dataclass(frozen=True)
class ReftestCase:
    name: str
    test_html: str
    ref_html: str
    channel_tolerance: int = 2
    max_diff_pixels: int = 0


@dataclass(frozen=True)
class GoldenCase:
    name: str
    html: str
    dark: bool = False
    channel_tolerance: int = 2
    max_diff_pixels: int = 0


def _doc(body: str, css: str = "", js: str = "") -> str:
    script = f"<script>{js}</script>" if js else ""
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>{FONT_FACE} html,body{{margin:0;padding:0;width:320px;height:240px;overflow:hidden;background:#fff}}"
        f"*{{box-sizing:border-box}}{css}</style></head><body>{body}{script}</body></html>"
    )


def build_reftests() -> list[ReftestCase]:
    return [
        ReftestCase(
            name="flex_align_gap",
            test_html=_doc(
                "<div class='row'><div class='a'></div><div class='b'></div><div class='c'></div></div>",
                ".row{display:flex;align-items:center;justify-content:space-between;width:200px;height:100px;padding:10px;gap:10px;background:#eee}"
                ".a{width:40px;height:40px;background:#d32f2f;order:2}"
                ".b{width:40px;height:60px;background:#1976d2;order:1}"
                ".c{width:40px;height:20px;background:#388e3c;order:3}",
            ),
            ref_html=_doc(
                "<div class='wrap'><div class='b'></div><div class='a'></div><div class='c'></div></div>",
                ".wrap{position:relative;width:200px;height:100px;background:#eee}"
                ".b{position:absolute;left:10px;top:20px;width:40px;height:60px;background:#1976d2}"
                ".a{position:absolute;left:80px;top:30px;width:40px;height:40px;background:#d32f2f}"
                ".c{position:absolute;left:150px;top:40px;width:40px;height:20px;background:#388e3c}",
            ),
        ),
        ReftestCase(
            name="grid_placement",
            test_html=_doc(
                "<div class='g'><div class='x'></div><div class='y'></div></div>",
                ".g{display:grid;grid-template-columns:60px 100px;grid-template-rows:40px 50px;gap:10px;width:170px;height:100px;background:#222}"
                ".x{grid-column:2;grid-row:1 / span 2;background:#f59e0b}"
                ".y{grid-column:1;grid-row:2;background:#10b981}",
            ),
            ref_html=_doc(
                "<div class='g'><div class='x'></div><div class='y'></div></div>",
                ".g{position:relative;width:170px;height:100px;background:#222}"
                ".x{position:absolute;left:70px;top:0;width:100px;height:100px;background:#f59e0b}"
                ".y{position:absolute;left:0;top:50px;width:60px;height:50px;background:#10b981}",
            ),
        ),
        ReftestCase(
            name="grid_subgrid",
            test_html=_doc(
                "<div class='outer'><div class='inner'><div class='a'></div><div class='b'></div></div></div>",
                ".outer{display:grid;grid-template-columns:50px 80px;gap:10px;width:140px;height:60px;background:#ddd}"
                ".inner{grid-column:1 / span 2;display:grid;grid-template-columns:subgrid}"
                ".a{height:60px;background:#6366f1}.b{height:60px;background:#ec4899}",
            ),
            ref_html=_doc(
                "<div class='outer'><div class='a'></div><div class='b'></div></div>",
                ".outer{position:relative;width:140px;height:60px;background:#ddd}"
                ".a{position:absolute;left:0;top:0;width:50px;height:60px;background:#6366f1}"
                ".b{position:absolute;left:60px;top:0;width:80px;height:60px;background:#ec4899}",
            ),
        ),
        ReftestCase(
            name="zindex_stacking",
            test_html=_doc(
                "<div class='ctx'><div class='hi'></div></div><div class='over'></div>",
                ".ctx{position:relative;z-index:1;width:100px;height:100px}"
                ".hi{position:absolute;left:20px;top:20px;width:80px;height:80px;z-index:999;background:#ef4444}"
                ".over{position:absolute;left:40px;top:40px;width:80px;height:80px;z-index:2;background:#22c55e}",
            ),
            ref_html=_doc(
                "<div class='a'></div><div class='b'></div>",
                ".a{position:absolute;left:20px;top:20px;width:80px;height:80px;background:#ef4444}"
                ".b{position:absolute;left:40px;top:40px;width:80px;height:80px;background:#22c55e}",
            ),
        ),
        ReftestCase(
            name="border_radius_overflow_clip",
            test_html=_doc(
                "<div class='clip'><div class='fill'></div></div>",
                ".clip{width:100px;height:100px;margin:20px;border-radius:20px;overflow:hidden}"
                ".fill{width:160px;height:160px;background:#0ea5e9}",
            ),
            ref_html=_doc(
                "<div class='box'></div>",
                ".box{width:100px;height:100px;margin:20px;border-radius:20px;background:#0ea5e9}",
            ),
            channel_tolerance=4,
            max_diff_pixels=16,
        ),
        ReftestCase(
            name="transform_translate_rotate",
            test_html=_doc(
                "<div class='box'></div>",
                ".box{width:60px;height:40px;background:#8b5cf6;transform-origin:top left;transform:translate(100px,40px) rotate(90deg)}",
            ),
            ref_html=_doc(
                "<div class='box'></div>",
                ".box{position:absolute;left:60px;top:40px;width:40px;height:60px;background:#8b5cf6}",
            ),
            channel_tolerance=4,
            max_diff_pixels=8,
        ),
        ReftestCase(
            name="calc_custom_props",
            test_html=_doc(
                "<div class='b'></div>",
                ":root{--u:20px;--k:3}.b{width:calc(var(--u) * var(--k) + 40px);height:calc(var(--u) * 2);margin-left:calc(10px + var(--u));background:#14b8a6}",
            ),
            ref_html=_doc(
                "<div class='b'></div>",
                ".b{width:100px;height:40px;margin-left:30px;background:#14b8a6}",
            ),
        ),
        ReftestCase(
            name="ahem_font_metrics",
            test_html=_doc(
                "<div class='t'>XXXX</div>",
                ".t{font-family:'OdinTestFont';font-size:20px;line-height:20px;color:#000;background:#fff}",
            ),
            ref_html=_doc(
                "<div class='r'></div>",
                ".r{width:80px;height:20px;background:#000}",
            ),
            channel_tolerance=4,
            max_diff_pixels=16,
        ),
        ReftestCase(
            name="rtl_inline_order",
            test_html=_doc(
                "<div class='p' dir='rtl'><span class='a'></span><span class='b'></span></div>",
                ".p{width:120px;height:40px;font-size:0;background:#eee}"
                ".a{display:inline-block;width:40px;height:40px;background:#e11d48}"
                ".b{display:inline-block;width:30px;height:40px;background:#2563eb}",
            ),
            ref_html=_doc(
                "<div class='p'><div class='a'></div><div class='b'></div></div>",
                ".p{position:relative;width:120px;height:40px;background:#eee}"
                ".a{position:absolute;left:80px;top:0;width:40px;height:40px;background:#e11d48}"
                ".b{position:absolute;left:50px;top:0;width:30px;height:40px;background:#2563eb}",
            ),
        ),
        ReftestCase(
            name="svg_rect_vs_css",
            test_html=_doc(
                "<svg width='120' height='80' style='display:block'><rect x='10' y='15' width='80' height='50' fill='#16a34a'/></svg>",
            ),
            ref_html=_doc(
                "<div style='position:absolute;left:10px;top:15px;width:80px;height:50px;background:#16a34a'></div>",
            ),
        ),
        ReftestCase(
            name="details_flex_layout",
            test_html=_doc(
                "<details open class='d'><summary class='s'></summary><div class='a'></div><div class='b'></div></details>",
                ".d{display:flex;width:200px;background:#eee}"
                ".s{display:block;flex:none;width:40px;height:40px;background:#2563eb}"
                ".a{display:inline-block;width:30px;height:20px;background:#dc2626}"
                ".b{display:inline-block;width:30px;height:20px;background:#16a34a}",
            ),
            ref_html=_doc(
                "<div class='d'><div class='s'></div><div class='wrap'><div class='a'></div><div class='b'></div></div></div>",
                ".d{display:flex;width:200px;background:#eee}"
                ".s{flex:none;width:40px;height:40px;background:#2563eb}"
                ".wrap{font-size:0}"
                ".a{display:inline-block;width:30px;height:20px;background:#dc2626}"
                ".b{display:inline-block;width:30px;height:20px;background:#16a34a}",
            ),
        ),
        ReftestCase(
            name="clip_path_noop_filter",
            test_html=_doc(
                "<div class='b'></div>",
                ".b{margin:20px;width:120px;height:100px;background:#0284c7;clip-path:polygon(0 0,100% 0,100% 100%,0 100%);filter:brightness(1) grayscale(0)}",
            ),
            ref_html=_doc(
                "<div class='b'></div>",
                ".b{margin:20px;width:120px;height:100px;background:#0284c7;clip-path:polygon(0 0,100% 0,100% 100%,0 100%)}",
            ),
        ),
        ReftestCase(
            name="blend_mode_difference_exact",
            test_html=_doc(
                "<div class='bg'><div class='fg'></div></div>",
                ".bg{position:relative;width:100px;height:100px;background:#305020}"
                ".fg{position:absolute;left:20px;top:20px;width:60px;height:60px;background:#ff8040;mix-blend-mode:difference}",
            ),
            ref_html=_doc(
                "<div class='bg'><div class='fg'></div></div>",
                ".bg{position:relative;width:100px;height:100px;background:#305020}"
                ".fg{position:absolute;left:20px;top:20px;width:60px;height:60px;background:#cf3020}",
            ),
            channel_tolerance=1,
            max_diff_pixels=0,
        ),
        ReftestCase(
            name="border_radius_gradient_clip",
            test_html=_doc(
                "<div class='box'></div>",
                ".box{width:120px;height:120px;margin:20px;border-radius:20px;background:#000 linear-gradient(135deg,#ec4899,#06b6d4)}",
            ),
            ref_html=_doc(
                "<div class='box'></div>",
                ".box{width:120px;height:120px;margin:20px;border-radius:20px;background:linear-gradient(135deg,#ec4899,#06b6d4)}",
            ),
            channel_tolerance=4,
            max_diff_pixels=16,
        ),
    ]


def build_goldens() -> list[GoldenCase]:
    return [
        GoldenCase(
            name="golden_gradients_shadow",
            html=_doc(
                "<div class='a'></div><div class='b'></div>",
                "body{background:#0f172a}"
                ".a{position:absolute;left:24px;top:24px;width:120px;height:120px;border-radius:16px;"
                "background:linear-gradient(135deg,#ec4899,#6366f1,#06b6d4);box-shadow:0 12px 24px rgba(0,0,0,0.45)}"
                ".b{position:absolute;left:172px;top:52px;width:120px;height:120px;border-radius:60px;"
                "background:radial-gradient(circle at 35% 35%,#fef08a,#f97316 60%,#7c2d12)}",
            ),
        ),
        GoldenCase(
            name="golden_svg_paths",
            html=_doc(
                "<svg width='320' height='240' viewBox='0 0 320 240'>"
                "<rect width='320' height='240' fill='#f8fafc'/>"
                "<path d='M20 190 Q100 20 180 120 T300 60' fill='none' stroke='#2563eb' stroke-width='8' stroke-linecap='round'/>"
                "<polygon points='160,30 190,100 130,100' fill='#dc2626' opacity='0.85'/>"
                "<circle cx='90' cy='150' r='36' fill='#10b981' stroke='#064e3b' stroke-width='4'/></svg>",
            ),
        ),
        GoldenCase(
            name="golden_canvas2d",
            html=_doc(
                "<canvas id='c' width='320' height='240'></canvas>",
                js="""
                const ctx = document.getElementById('c').getContext('2d');
                ctx.fillStyle = '#111827'; ctx.fillRect(0, 0, 320, 240);
                ctx.fillStyle = 'rgba(59,130,246,0.85)'; ctx.fillRect(30, 30, 140, 110);
                ctx.fillStyle = 'rgba(244,63,94,0.75)'; ctx.beginPath(); ctx.arc(170, 120, 65, 0, Math.PI * 2); ctx.fill();
                ctx.strokeStyle = '#fbbf24'; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(20, 210); ctx.lineTo(300, 40); ctx.stroke();
                """,
            ),
        ),
        GoldenCase(
            name="golden_ahem_typography",
            html=_doc(
                "<div class='g'><div class='r1'>XXXX</div><div class='r2'>pppp</div><div class='r3'>aa-oo</div></div>",
                ".g{padding:24px;font-family:'OdinTestFont';font-size:32px;line-height:40px;background:#fef3c7}"
                ".r1{color:#1e293b}.r2{color:#b91c1c}.r3{color:#047857}",
            ),
        ),
        GoldenCase(
            name="golden_dark_scheme",
            html=_doc(
                "<div class='card'><div class='bar'></div><div class='dot'></div></div>",
                "body{background:#fafafa}@media (prefers-color-scheme: dark){body{background:#18181b}}"
                ".card{margin:32px;padding:24px;border-radius:12px;background:#e4e4e7}"
                "@media (prefers-color-scheme: dark){.card{background:#27272a}}"
                ".bar{width:180px;height:28px;background:#3b82f6;border-radius:6px}"
                ".dot{margin-top:20px;width:48px;height:48px;border-radius:24px;background:#f43f5e}",
            ),
            dark=True,
        ),
        GoldenCase(
            name="golden_clip_blend",
            html=_doc(
                "<div class='bg'><div class='tri'></div><div class='mix'></div></div>",
                ".bg{position:relative;width:320px;height:240px;background:#fefce8}"
                ".tri{position:absolute;left:40px;top:30px;width:160px;height:160px;background:#0284c7;"
                "clip-path:polygon(50% 0%,100% 100%,0% 100%)}"
                ".mix{position:absolute;left:110px;top:60px;width:140px;height:140px;border-radius:70px;"
                "background:#f97316;opacity:0.75;mix-blend-mode:multiply}",
            ),
        ),
    ]
