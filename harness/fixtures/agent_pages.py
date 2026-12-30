"""Deterministic offline fixtures for Phase 2 `s07_agent_mcp`.

Models the 20 page archetypes, 10 interactive click targets, and 3 bug-hunt
SPA apps described in `bench/README.md` with zero network access.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PageFixture:
    slug: str
    title: str
    html: str
    click_target: str | None = None
    click_expect: str | None = None
    expect_truncated: bool = False


@dataclass(frozen=True)
class ReplayApp:
    slug: str
    title: str
    html: str
    steps: list[tuple[str, dict]]  # (tool_name, arguments)
    expected_quotes: list[str]


def _page(title: str, body: str, css: str = "", js: str = "") -> str:
    style = f"<style>body{{font-family:sans-serif;line-height:1.4;margin:16px}}{css}</style>"
    script = f"<script>{js}</script>" if js else ""
    return f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{title}</title>{style}</head><body>{body}{script}</body></html>"


def build_20_pages() -> list[PageFixture]:
    pages: list[PageFixture] = []

    # 1. Long encyclopedia article (>650 lines to trigger truncation marker)
    wiki_sections = "\n".join(
        f"<section><h2>Section {i}: Roasting Chemistry</h2>"
        f"<p>Coffee beans contain chlorogenic acids, trigonelline, sucrose, and volatile aromatics "
        f"that transform during pyrolysis stage {i} between temperatures {160 + i}C and {210 + i}C. "
        f"Regional harvests across Ethiopia, Colombia, and Brazil exhibit distinct flavor notes.</p>"
        f"<ul><li>Batch {i}A: washed elevation {1200 + i * 10}m</li>"
        f"<li>Batch {i}B: natural elevation {1300 + i * 10}m</li>"
        f"<li>Batch {i}C: honey elevation {1400 + i * 10}m</li></ul></section>"
        for i in range(1, 140)
    )
    pages.append(PageFixture(
        slug="encyclopedia",
        title="Coffee - Encyclopedia",
        html=_page(
            "Coffee - Encyclopedia",
            "<header><button id='tools-btn' aria-expanded='false' "
            "onclick=\"const p=document.getElementById('tools-menu');p.hidden=!p.hidden;this.setAttribute('aria-expanded',String(!p.hidden))\">Tools</button>"
            "<nav id='tools-menu' hidden><a href='#edit'>Edit source</a><a href='#history'>View history</a><a href='#pdf'>Download PDF</a></nav></header>"
            f"<main><h1>Coffee</h1>{wiki_sections}</main>",
        ),
        click_target='button "Tools"',
        click_expect="Download PDF",
        expect_truncated=True,
    ))

    # 2. HN-style link table
    hn_rows = "".join(
        f"<tr><td>{i}.</td><td><a href='#item-{i}'>Show HN: Minimal browser engine milestone {i}</a>"
        f"<div>{100 - i} points by dev{i} | {i * 3} comments</div></td></tr>"
        for i in range(1, 31)
    )
    pages.append(PageFixture("hn", "Hacker News", _page("Hacker News", f"<main><h1>Top Stories</h1><table>{hn_rows}</table></main>")))

    # 3. Code repo page with Code dropdown button
    files = "".join(f"<tr><td><a href='#f{i}'>module_{i}.blood</a></td><td>Update subsystem {i}</td></tr>" for i in range(1, 21))
    pages.append(PageFixture(
        "repo", "owner/project",
        _page(
            "owner/project",
            "<header><h1>owner/project</h1>"
            "<button onclick=\"const d=document.getElementById('clone-box');d.hidden=!d.hidden\">Code</button>"
            "<div id='clone-box' hidden><p>Clone with HTTPS</p><code>https://example.invalid/owner/project.git</code></div></header>"
            f"<main><table>{files}</table><article><h2>README</h2><p>Zero-dependency systems project built from standards.</p></article></main>",
        ),
        click_target='button "Code"',
        click_expect="Clone with HTTPS",
    ))

    # 4. Reference doc page with theme switch button
    pages.append(PageFixture(
        "mdn-button", "<button> Reference",
        _page(
            "<button> Reference",
            "<header><button id='theme' onclick=\"const b=document.getElementById('theme-state');b.textContent='Dark theme enabled'\">Switch color theme</button>"
            "<span id='theme-state'>Light theme</span></header>"
            "<main><h1>The Button element</h1><p>Interactive element activated by pointer, keyboard, or assistive technology.</p>"
            "<h2>Attributes</h2><dl><dt>disabled</dt><dd>Prevents user interaction.</dd>"
            "<dt>type</dt><dd>submit, reset, or button behavior.</dd><dt>form</dt><dd>Associates with form owner.</dd></dl></main>",
        ),
        click_target='button "Switch color theme"',
        click_expect="Dark theme enabled",
    ))

    # 5. News homepage
    stories = "".join(
        f"<article><h2><a href='#n{i}'>Headline story {i}: Regional summit reaches climate accord</a></h2>"
        f"<p>Delegates finalized binding targets for renewable grid storage and rail expansion during session {i}.</p></article>"
        for i in range(1, 16)
    )
    pages.append(PageFixture("news", "World News", _page("World News", f"<nav><a href='#w'>World</a> <a href='#s'>Science</a> <a href='#t'>Tech</a></nav><main>{stories}</main>")))

    # 6. Gov portal with navigation menu button
    pages.append(PageFixture(
        "gov", "GOV Portal",
        _page(
            "GOV Portal",
            "<header><button onclick=\"document.getElementById('nav-drawer').hidden=false\">Show navigation menu</button>"
            "<nav id='nav-drawer' hidden><a href='#tax'>Money and tax</a><a href='#visa'>Passports and visas</a><a href='#jobs'>Working and pensions</a></nav></header>"
            "<main><h1>Welcome to Public Services</h1><p>Find benefits, driving licenses, business guidance, and housing support.</p></main>",
        ),
        click_target='button "Show navigation menu"',
        click_expect="Passports and visas",
    ))

    # 7. SPA docs
    pages.append(PageFixture(
        "spa-docs", "Quick Start - UI Docs",
        _page(
            "Quick Start - UI Docs",
            "<main><h1>Quick Start</h1><p>Build composable interfaces from pure components and unidirectional state updates.</p>"
            "<pre><code>function Counter() { return count; }</code></pre>"
            "<h2>Next steps</h2><ul><li><a href='#state'>Managing State</a></li><li><a href='#effects'>Synchronizing Effects</a></li></ul></main>",
        ),
    ))

    # 8. Package registry with Release history tab
    pages.append(PageFixture(
        "pkg", "requests - Package Registry",
        _page(
            "requests - Package Registry",
            "<main><h1>requests 2.32</h1><p>HTTP library for human developers with connection pooling and TLS verification.</p>"
            "<div role='tablist'><button role='tab' aria-selected='true'>Project description</button>"
            "<button role='tab' aria-selected='false' onclick=\"document.getElementById('rel').hidden=false;document.getElementById('desc').hidden=true\">Release history</button></div>"
            "<section id='desc'><p>Install using package manager and send typed HTTP requests reliably.</p></section>"
            "<section id='rel' hidden><ul><li>2.32.5 - Security patch</li><li>2.32.4 - TLS CA update</li><li>2.31.0 - Timeout fix</li></ul></section></main>",
        ),
        click_target='tab "Release history"',
        click_expect="Security patch",
    ))

    # 9. Standards org with Standards & groups button
    pages.append(PageFixture(
        "w3c", "Web Standards Org",
        _page(
            "Web Standards Org",
            "<header><button onclick=\"document.getElementById('groups').hidden=false\">Standards & groups</button>"
            "<div id='groups' hidden><ul><li>Working Groups</li><li>Community Groups</li><li>Technical Architecture Group</li></ul></div></header>"
            "<main><h1>Open Web Standards</h1><p>Accessibility, internationalization, privacy, and interoperability specifications.</p></main>",
        ),
        click_target='button "Standards & groups"',
        click_expect="Technical Architecture Group",
    ))

    # 10. Space agency with Explore button
    pages.append(PageFixture(
        "space", "Space Agency",
        _page(
            "Space Agency",
            "<header><button onclick=\"document.getElementById('explore').hidden=false\">Explore</button>"
            "<div id='explore' hidden><a href='#missions'>Active Missions</a><a href='#mars'>Mars Program</a><a href='#webb'>Deep Space Telescope</a></div></header>"
            "<main><h1>Orbital Launch Update</h1><p>Telemetry nominal across solar arrays and payload instrumentation bays.</p></main>",
        ),
        click_target='button "Explore"',
        click_expect="Deep Space Telescope",
    ))

    # 11. Product showcase
    pages.append(PageFixture(
        "product", "Laptop Pro Showcase",
        _page("Laptop Pro Showcase", "<main><h1>Laptop Pro 16</h1><p>High-contrast display, quiet cooling, all-day battery, and machined enclosure.</p><a href='#specs'>View specifications</a><a href='#buy'>Configure model</a></main>"),
    ))

    # 12. Paper abstract with Code, Data, Media tab
    pages.append(PageFixture(
        "paper", "Attention Is All You Need",
        _page(
            "Attention Is All You Need",
            "<main><h1>Attention Is All You Need</h1><p>Transduction model based solely on self-attention mechanisms without recurrence or convolution.</p>"
            "<div role='tablist'><button role='tab' aria-selected='true'>Abstract</button>"
            "<button role='tab' aria-selected='false' onclick=\"document.getElementById('cdm').hidden=false\">Code, Data, Media</button></div>"
            "<section id='cdm' hidden><ul><li>Supplementary PDF archive</li><li>Reference benchmark dataset</li><li>Poster slides</li></ul></section></main>",
        ),
        click_target='tab "Code, Data, Media"',
        click_expect="Supplementary PDF archive",
    ))

    # 13. Booking search results
    hotels = "".join(
        f"<article><h3>Harbor Hotel {i}</h3><p>Central district, breakfast included, free cancellation.</p><strong>${120 + i * 10} per night</strong></article>"
        for i in range(1, 15)
    )
    pages.append(PageFixture("booking", "Hotels Search Results", _page("Hotels Search Results", f"<main><h1>14 stays found</h1>{hotels}</main>")))

    # 14. Map page
    pages.append(PageFixture("map", "Open Map", _page("Open Map", "<header><form><label>Search <input name='q' placeholder='City or street'></label><button type='submit'>Go</button></form></header><main><h1>Street Atlas</h1><p>Zoom and inspect layers, bike paths, and public transit routes.</p></main>")))

    # 15. Browser landing
    pages.append(PageFixture("browser", "Independent Browser", _page("Independent Browser", "<main><h1>Privacy-first browsing</h1><p>Fast, secure, standards-based engine with tracker blocking and open source licensing.</p><a href='#dl'>Download installer</a></main>")))

    # 16. Health org with Health topics button
    pages.append(PageFixture(
        "health", "World Health Portal",
        _page(
            "World Health Portal",
            "<header><button onclick=\"document.getElementById('topics').hidden=false\">Health topics</button>"
            "<div id='topics' hidden><ul><li>Immunization</li><li>Nutrition</li><li>Air quality</li></ul></div></header>"
            "<main><h1>Global Health Guidance</h1><p>Evidence-based advisories and surveillance reports for member countries.</p></main>",
        ),
        click_target='button "Health topics"',
        click_expect="Immunization",
    ))

    # 17. Stdlib docs
    funcs = "".join(f"<dt><code>codec.encode_{i}(value)</code></dt><dd>Serializes value variant {i} into deterministic UTF-8 text.</dd>" for i in range(1, 25))
    pages.append(PageFixture("stdlib", "json - Standard Library", _page("json - Standard Library", f"<main><h1>json encoder and decoder</h1><dl>{funcs}</dl></main>")))

    # 18. CSS framework docs with Toggle theme button
    pages.append(PageFixture(
        "css-fw", "Grid Kit Docs",
        _page(
            "Grid Kit Docs",
            "<header><button onclick=\"document.getElementById('mode').textContent='Color mode: dark'\">Toggle theme (auto)</button>"
            "<span id='mode'>Color mode: auto</span></header>"
            "<main><h1>Responsive Grid Kit</h1><p>Build fluid multi-column layouts using modern flexbox and CSS grid utilities.</p></main>",
        ),
        click_target='button "Toggle theme (auto)"',
        click_expect="Color mode: dark",
    ))

    # 19. Dashboard
    pages.append(PageFixture(
        "dashboard", "Ops Dashboard",
        _page("Ops Dashboard", "<main><h1>Service Health</h1><table><thead><tr><th>Service</th><th>Latency</th><th>Status</th></tr></thead><tbody><tr><td>API</td><td>14 ms</td><td>Healthy</td></tr><tr><td>Search</td><td>38 ms</td><td>Healthy</td></tr><tr><td>Billing</td><td>22 ms</td><td>Degraded</td></tr></tbody></table></main>"),
    ))

    # 20. Form-heavy page
    pages.append(PageFixture(
        "form", "Account Registration",
        _page(
            "Account Registration",
            "<main><h1>Create Account</h1><form><label>Full name <input name='name'></label>"
            "<label>Email <input type='email' name='email'></label>"
            "<label>Role <select name='role'><option>Developer</option><option>Designer</option><option>Operator</option></select></label>"
            "<label><input type='checkbox' name='terms'> Accept terms</label>"
            "<button type='submit'>Register</button></form></main>",
        ),
    ))

    return pages


def build_replay_apps(base_url: str) -> list[ReplayApp]:
    """Three self-contained buggy web apps modeled on `bench/README.md`."""
    library_html = _page(
        "City Library",
        "<main><h1>City Library Catalog</h1>"
        "<label>Search <input id='q'></label><button id='find' onclick='runSearch()'>Search</button>"
        "<ul id='results'><li>Dune - Herbert</li><li>Earthsea - Le Guin</li></ul>"
        "<p id='count'>2 books</p></main>",
        js="""
        function runSearch() {
            const q = document.getElementById('q').value.trim();
            if (q === 'missing') {
                console.error('catalog: failed to fetch index 404');
                document.getElementById('count').textContent = 'NaN books';
                return;
            }
            document.getElementById('results').innerHTML = '<li>Dune - Herbert</li>';
            document.getElementById('count').textContent = '1 book';
        }
        """,
    )

    invoice_html = _page(
        "Invoice Desk",
        "<main><h1>Invoice Desk</h1>"
        "<table><tr><td>Hosting</td><td>49.00</td></tr><tr><td>Support</td><td>1,20</td></tr></table>"
        "<p id='total'>Total: pending</p>"
        "<button onclick='calc()'>Calculate total</button></main>",
        js="""
        function calc() {
            const n = Number('49.00') + Number('1,20');
            console.error('invoice: invalid total NaN from 1,20');
            document.getElementById('total').textContent = 'Total: ' + n;
        }
        """,
    )

    planner_html = _page(
        "Meal Planner",
        "<main><h1>Meal Planner</h1>"
        "<label>Meal <select id='meal'><option value='oats'>Oats</option><option value='soup'>Soup</option><option value='pasta'>Pasta</option></select></label>"
        "<button onclick='addMeal()'>Add meal</button>"
        "<ul id='plan'></ul></main>",
        js="""
        document.getElementById('meal').addEventListener('change', () => {
            document.getElementById('plan').innerHTML += '<li>Changed</li>';
        });
        function addMeal() {
            const v = document.getElementById('meal').value;
            if (v === 'oats') {
                console.error('planner: first choice skipped');
                document.getElementById('plan').innerHTML += '<li>(empty selection)</li>';
            } else {
                document.getElementById('plan').innerHTML += '<li>' + v + '</li>';
            }
        }
        """,
    )

    return [
        ReplayApp(
            slug="library",
            title="City Library",
            html=library_html,
            steps=[
                ("open", {"url": f"{base_url}apps/library.html"}),
                ("do", {"steps": [["fill", "#q", "missing"], ["click", 'button "Search"']]}),
            ],
            expected_quotes=["catalog: failed to fetch index 404", "NaN books"],
        ),
        ReplayApp(
            slug="invoice",
            title="Invoice Desk",
            html=invoice_html,
            steps=[
                ("open", {"url": f"{base_url}apps/invoice.html"}),
                ("do", {"steps": [["click", 'button "Calculate total"']]}),
            ],
            expected_quotes=["invalid total NaN", "Total: NaN"],
        ),
        ReplayApp(
            slug="planner",
            title="Meal Planner",
            html=planner_html,
            steps=[
                ("open", {"url": f"{base_url}apps/planner.html"}),
                ("do", {"steps": [["click", 'button "Add meal"']]}),
            ],
            expected_quotes=["first choice skipped", "(empty selection)"],
        ),
    ]
