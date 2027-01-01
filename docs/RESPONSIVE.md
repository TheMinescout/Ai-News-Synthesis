# Responsive design

The interface is used on a phone in one hand, in a queue, on a commute. That is the
case it is designed for. Tablets and desktops get more room, not a different
product.

Nothing about the research flow changes with viewport width: the same query, the
same articles, the same synthesis, the same certainty language. Only density and
placement change.

## Mobile first

`docs/styles.css` describes a 320px-wide phone in its base rules. Larger screens
are additive:

| Breakpoint | Covers | What changes |
| --- | --- | --- |
| base | 320–399px | One column. Stacked scope choices. Full-width actions. |
| `min-width: 400px` | Large phones | Backend instance pill returns to the header. |
| `min-width: 560px` | Landscape phones, small tablets | Search field and button share a row; scope choices sit side by side; controls right-align. |
| `min-width: 768px` | Tablets | Header becomes one sticky row; coverage cards become a three-column grid; the selection bar becomes an inline toolbar. |
| `min-width: 1024px` | Desktop | Slightly larger headline type on cards. |

There are no `max-width` media queries. A phone never has to undo a desktop layout,
which is what produces the cramped, zoomed-out pages this milestone replaced. The
rule is enforced by `tests/test_deployment.py::TestMobileFirstLayout`.

## What the phone layout does differently

**Header.** Two stacked rows: identity and status, then the backend picker. The
tagline is hidden below 768px and the instance pill below 400px, because both are
repeated elsewhere (footer runtime line, picker label). The header is only sticky
from 768px up; on a phone it scrolls away and gives the content the screen.

**Search.** The field is 52px tall with 16px text (iOS zooms any focused control
below 16px, which strands the user zoomed in). The button is full width beneath it
and moves beside it from 560px. Scope choices are full-width rows rather than
side-by-side pills, so "Curated news sources" no longer wraps into a three-line
pill next to a one-line one.

**Results.** Each story is a card that reads top to bottom:

1. the selection row — publisher, date and domain, with the checkbox and a
   `Select`/`Selected` chip. The whole row is the label, so the tap target is 44px
   tall instead of a 20px box;
2. the headline, which is the link to the article;
3. the description, clamped by the source excerpt;
4. provenance tags (wire copy, aggregator, broadcast);
5. relevance, independent-host count, and an always-visible `Open ↗` link.

The selection bar sticks to the bottom of the viewport with the running count and a
full-width action, and respects `env(safe-area-inset-bottom)` on notched phones.
Selected cards keep an accent border and `Selected` chip, so state is never carried
by a colour alone.

Nothing in the interface depends on hover; hover styling is quarantined inside
`@media (hover: hover) and (pointer: fine)` so touch devices do not latch a hover
state they cannot clear.

**Synthesis.** The certainty card leads with the statement, then a two-column count
grid. Findings, conflicts, quotes and source dimensions stack in single column
cards. The coverage table — the only structure that could not fit a phone — is
rendered as stacked labelled cards and becomes a true three-column grid at 768px
and up. No table in the product ever scrolls sideways.

**Long content.** URLs, headlines and claims use `overflow-wrap: anywhere`, so a
long unbroken string wraps instead of widening the page.

## Measured, not assumed

Checked in Chromium against the running backend at each width, with a recorded
five-source payload so the synthesis rendering is deterministic:

| Viewport | Layout width | Horizontal overflow |
| --- | --- | --- |
| 320×568 | 320 | none |
| 375×667 | 375 | none |
| 390×844 | 390 | none |
| 430×932 | 430 | none |
| 768×1024 | 768 | none |
| 1440×900 | 1440 | none |

Layout width equals the requested width at every size. Before this change the
page's minimum content width was **626px**, so a 320px phone rendered zoomed out at
roughly half scale.

## Verifying a change

Any change to `docs/` should be checked at, at minimum, 320px and 390px wide, in
light and dark mode, in all three views (home, results, analysis). A quick audit
that catches the usual regressions — horizontal overflow and sub-44px targets:

```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 390, "height": 844},
                            is_mobile=True, has_touch=True)
    page.goto("http://localhost:12000/?env=local")
    print(page.evaluate("""() => ({
        layout: innerWidth,
        scroll: document.documentElement.scrollWidth,
        overflow: document.documentElement.scrollWidth > innerWidth + 1,
    })"""))
```

`layout` and `scroll` must match. If `layout` is larger than the viewport you
requested, some element is forcing a wider minimum and the phone will zoom out.

## Known limits

- At 320px the header uses three rows: brand, backend picker, methodology link.
  There is not room for the picker and link on one line, and clipping the picker
  text is worse than wrapping.
- The scope selector uses `:has(input:checked)` for its selected styling. The
  native radio stays visible and focusable, so older browsers lose the tint but not
  the state or the control.
- Sticky positioning is used for the header (768px+) and the selection bar (all
  widths). Both remain in normal flow at the end of their container, so nothing is
  permanently hidden behind them.
