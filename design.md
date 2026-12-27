# Design: Productivity Tube

The shared system for every Productivity Tube screen. Keep the product name, content, routes, and behavior; change the visual system only on purpose.

## System
- Genre: atmospheric
- Shape: app screen
- Theme: Lumen
- Axes: dark/roman-serif/warm, restrained
- Modes: Lumen night by default; Lumen day when the system prefers light
- Screens: sign-in, playlist library, playlist detail, and lesson playback
- Signature: a YouTube cover opens into its lesson queue

## Tokens
`static/tokens.css` is the source of truth.

```css
:root {
  --color-paper: oklch(12.5% 0.027 290);
  --color-paper-2: oklch(16% 0.03 290);
  --color-paper-3: oklch(20% 0.032 290);
  --color-ink: oklch(96% 0.01 300);
  --color-ink-2: oklch(85% 0.017 298);
  --color-muted: oklch(69% 0.026 295);
  --color-rule: oklch(27% 0.034 290);
  --color-rule-2: oklch(48% 0.04 292);
  --color-accent: oklch(80% 0.15 62);
  --color-accent-ink: oklch(14% 0.028 290);
  --color-focus: oklch(80% 0.15 62);
  --font-display: "Instrument Serif", ui-serif, Georgia, serif;
  --font-body: "Geist", ui-sans-serif, system-ui, sans-serif;
  --font-outlier: "Geist Mono", ui-monospace, monospace;
  --body-weight: 350;
  --radius-card: 10px;
  --radius-pill: 999px;
  --rule-hair: 1px;
}
```

The light-preference variant uses Lumen's day palette. The field edge is lifted in night mode so inputs retain 3:1 contrast.

## Controls
- Primary: brass at night, indigo by day; pill, 40px.
- Secondary: hairline outline; same pill and height.
- Inputs: paper surface, 10px radius, visible label, instant focus ring.

## Motion
- Character: still; only short interaction-state feedback.
- Reduced motion: no animated reveals or ambient movement.

## Exports
`static/tokens.css` is the token source; `static/base.css` provides shared rules.
