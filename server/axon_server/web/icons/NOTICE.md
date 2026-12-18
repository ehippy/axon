# Where these marks come from

Every mark here appears only to say which agent a session belongs to. None of it implies
endorsement or affiliation, and the names stay next to the marks so nothing relies on shape alone.

`laptop`, `pc-display`, `hdd-rack`, `chat-dots`, `claude`, `openai`
: Bootstrap Icons 1.13.2, MIT — see `LICENSE` in this folder. `claude` and `openai` are the
  Claude and OpenAI marks as redrawn by the Bootstrap Authors; the marks themselves remain
  trademarks of Anthropic and OpenAI.

`pi.svg`
: The Pi mark, taken unmodified from <https://pi.dev/favicon.svg> on 2026-12-17. It is the same
  mark the [Pi README](https://github.com/earendil-works/pi) uses, in Pi's one-colour form
  (`https://pi.dev/logo.svg` is the three-colour version). Pi is MIT.

`opencode.svg`
: The OpenCode logo, taken unmodified from
  <https://opencode.ai/brand/files/opencode-logo-transparent-dark.svg> on 2026-12-17 — the
  variant their [brand page](https://opencode.ai/brand) prescribes for dark backgrounds. OpenCode
  and its logo are trademarks of Anomaly.

  Read that page before publishing this dashboard or handing it outside the fleet. Two of its
  rules are already bent here: the logo should not be sized under 16x20px, and it should not be
  recoloured. The dashboard masks marks with the per-agent colour at 11-16px so all five sit on
  one line. To keep OpenCode to its own rules, stop tinting `opencode.svg` and give
  `.mark-opencode` a fixed 16x20 box in `app.css`.

Hermes
: No file. Hermes Agent (Nous Research, MIT) sets its brand icon to the character `☤`, U+2624
  CADUCEUS — `BRAND.icon` in `ui-tui/src/theme.ts`, printed beside the name in its own TUI and in
  `Goodbye! ☤` — so `AGENT_GLYPHS` in `app.js` draws that character instead. Its app icon is an
  illustrated portrait (`assets/icon-master.svg` at
  [NousResearch/Hermes-Agent](https://github.com/NousResearch/Hermes-Agent), verified against
  commit `cb6f2f5`), which reads as a smudge at 13px and is 116KB, 80KB after `svgo`. To use it
  wherever there is room, add it as `icons/hermes.svg` with the squircle background removed, drop
  `hermes` into `AGENT_MARKS`, and give `.mark-hermes` at least 24px.
