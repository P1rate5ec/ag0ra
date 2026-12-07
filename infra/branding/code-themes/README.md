# Agora code colour schemes

Syntax colours for code snippets everywhere in Agora. The default is **Agora Dusk**: a Vim/Neovim-style scheme in
the Dusk palette (keywords purple, strings green, functions blue, types cyan, numbers orange, comments muted
lavender-grey, on Dusk's deep purple-black). Members can pick another scheme and a code font in the web app.

## Files

| file | what |
|---|---|
| `<id>.json` | one scheme: `appearance`, `source`, `licence`, and a hex colour per role: `bg fg keyword string number comment function type constant operator punctuation variable builtin tag attribute regex diffAdd diffDel lineNumber error selection border` |
| `build.py` | generator + contrast check (every text role at least 4.5:1 on `bg`, including comments and line numbers; diff colours also on their own 14% tint; `fg` on `selection`) |
| `dist/code-vars.css` | CSS custom properties `--agora-code-<role>` for every scheme (`[data-code-theme="<id>"]`; Dusk on `:root`) |
| `dist/code-themes.css` | vars + colour rules for Pygments classes (`.codehilite`/`.highlight` `.k .s .nf .c .m ...`) and highlight.js classes (`.hljs-*`); same file as `web/src/styles/code-themes.css` |
| `dist/pygments-<id>.css` | plain Pygments stylesheet per scheme with hex values, for any Python/Pygments backend (`HtmlFormatter(cssclass="codehilite")`) |
| `dist/code_theme.dart` | Dart schemes and Pygments `TextStyle`s; same file as `mobile/lib/agora/code_theme.dart` |
| `../agora-code-chat.css` | chat engine: Dusk Pygments colours, appended after `agora-chat.css` by `scripts/build-edge.sh` |
| `../agora-code-feed.css` | feed engine: Dusk code-block styling, appended to the custom CSS by `scripts/apply-feed.sh` |

Regenerate after changing any JSON: `python3 infra/branding/code-themes/build.py` (writes all of the above, including the
web and mobile copies). CI or a quick check: `build.py --check` exits 1 if a contrast check fails or an output is stale.
Then re-run `scripts/build-edge.sh` (chat) and `scripts/apply-feed.sh` (feed).

## Schemes

| id | appearance | origin | licence |
|---|---|---|---|
| `agora-dusk` | dark | Agora Dusk tokens (`../tokens.json`) plus code-only blue `#7aa2f7`, cyan `#7dcfff`, sky `#89ddff` and a dimmer comment `#8b7fae` | Agora's own |
| `agora-dusk-light` | light | Dusk light tokens plus code-only blue `#2457b8`, teal `#0b6680`, deeper green `#2f6816` for diff lines | Agora's own |
| `tokyo-night` | dark | inspired by Tokyo Night (enkia/tokyo-night-vscode-theme); comment/line number lightened to `#8089b3` | upstream palette MIT |
| `gruvbox-dark` | dark | inspired by gruvbox (morhetz/gruvbox); red lightened to `#fd6450`, grey `#a89984` for comments | upstream palette MIT |
| `catppuccin-mocha` | dark | inspired by Catppuccin Mocha (catppuccin/catppuccin) | upstream palette MIT |
| `solarized-light` | light | inspired by Solarized (altercation/solarized); accent hues darkened, because the original accents are about 3:1 on base3 | upstream palette MIT |

No theme files were copied: each scheme is our own JSON with our own role mapping, using some of the published hex
values and adjusting the ones that fail 4.5:1. The upstream projects are all MIT-licensed, so even a closer copy
would be fine with the MIT notice included. Their names are used only to describe what each scheme looks like.

## Where each surface stands

- **Web app**: highlighted by `web/src/components/CodeBlock.tsx` (highlight.js core, BSD-3-Clause, about 18 languages,
  loaded the first time a code block appears). The member picks a scheme and a code font in **Settings > Code**
  (JetBrains Mono default, Fira Code, IBM Plex Mono, system monospace; all self-hosted in `web/public/fonts/`, SIL OFL 1.1).
  Saved in localStorage (`agora.code`) and applied per block as `data-code-theme` + `--agora-code-font`, so it needs no
  backend. "Agora Dusk (matches site theme)" follows the site's dark/light theme. `CodeText` renders plain text with
  ``` fences and `inline code`, ready for feed posts and messages.
- **Chat engine (Zulip)**: Zulip already wraps code in Pygments spans inside `.codehilite`. `agora-code-chat.css`
  colours them with Dusk and follows the member's Zulip dark/light/automatic choice. Zulip has no per-member code
  scheme, so chat is **Dusk only**.
- **Feed engine (Mastodon)**: posts carry `<pre><code>` and `<code>` with no token spans. `agora-code-feed.css` gives
  them the Dusk background, border, JetBrains Mono and base colour (inline code in Dusk green). Per-token colours in the
  engine's own UI would need JavaScript inside Mastodon, which is an engine change, so it is **Dusk base styling only**.
- **Mobile**: `mobile/lib/agora/code_theme.dart` has every scheme as `AgoraCodeScheme`, `agoraPygmentsStyles(scheme)`
  (keyed by Pygments class) and `agoraCodeStyleForSpan(scheme, CodeBlockSpanType)`. Upstream builds its code-block
  styles in `CodeBlockTextStyles.light/dark` (private constructor) and reads them through
  `ContentTheme.of(context).codeBlockTextStyles` in `lib/widgets/content.dart`. Hook needed (an upstream-file change, not
  made here): give `CodeBlockTextStyles` a public constructor that takes a `TextStyle? Function(CodeBlockSpanType)` plus
  a plain style, and have `ContentTheme.light/dark` (or the place in `lib/widgets/theme.dart` that adds
  `ContentTheme` to `ThemeData.extensions`) pass `agoraCodeStyleForSpan(AgoraCodeScheme.dusk(brightness), type)`, the
  same `ThemeExtension` route used for the Dusk app colours.
