# Accessibility

The target is WCAG 2.1 level AA. **This is not a conformance claim**: no accessibility audit by a person or assistive-technology user has been done.

## What is tested automatically (`frontend/e2e/a11y*.spec.ts`, run in CI)
- **axe-core scans** against WCAG 2.0/2.1 A and AA rules on 16 populated screens (every page, the candidate panel, each admin tab) in the light and the dark theme, plus the sign-in, forgot-password and reset screens. The scanner itself is tested: a test feeds it bad markup and requires it to report missing alt text, an unlabelled field and low contrast.
- **Contrast math** for what axe cannot judge: chart axis text, chart marks (3:1) and the keyboard focus ring (3:1) in both themes. This found two real failures (amber chart marks 2.3:1 and the amber focus ring 2.1:1 on the light theme), now fixed with darker accent and focus colours.
- **Keyboard**: a skip link; the page title and keyboard focus move to the new page on navigation; a visible 3px focus ring; opening a candidate with Enter puts focus in the dialog, Tab and Shift+Tab stay inside it, Escape closes it and returns focus, and the page behind is inert while it is open.
- **Screen readers' view**: charts expose a text summary of their values; colour-coded scores and match strengths also say it in words; table headers declare `scope`; inputs carry autocomplete hints.
- **Reflow**: no sideways scrolling at 320px wide on any page, tested with a long search history and long names. (This caught a bug where visually hidden text inside scrolling tables stretched the whole page.)

## Not tested, and known gaps
- **No real screen reader** (NVDA, JAWS, VoiceOver, TalkBack) was used, and no one has used the keyboard-only flows beyond the automated tests. Only Chromium was used; Firefox and Safari are untested.
- **Several actions use the browser's built-in `prompt()`, `confirm()` and `alert()` dialogs** (for example verifying a candidate, recording consent, naming a saved search). They are keyboard and screen-reader operable, but they cannot validate input or explain errors well. Replacing them with in-page forms is the most valuable next accessibility improvement.
- Small text-style buttons may be smaller than the 24px target size of WCAG 2.2 (only the obvious ones were enlarged). Windows forced-colours / high-contrast mode, text-spacing overrides and browser zoom above 200% were not tested. Chart tooltips are mouse-only (the text summary covers the data).
- The interface is English only.
