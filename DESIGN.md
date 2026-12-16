---
name: "AI 账号中枢 (AI Account Hub)"
description: "Commercial-grade unified local desktop workstation for managing multi-platform AI accounts, quotas, and independent schedulers with Linear/Raycast/Warp restraint."
colors:
  primary: "#E6E8EE"
  on-primary: "#0D0F12"
  accent: "#3B82F6"
  on-accent: "#FFFFFF"
  surface: "#0D0F12"
  surface-subtle: "#161920"
  text-primary: "#F2F4F8"
  text-secondary: "#9AA3B2"
  border: "#252A36"
  danger: "#EF4444"
  success: "#22C55E"
  warning: "#F59E0B"
typography:
  display:
    fontFamily: "'IBM Plex Sans', 'Noto Sans CJK SC', system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  heading:
    fontFamily: "'IBM Plex Sans', 'Noto Sans CJK SC', system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.35
    letterSpacing: "-0.01em"
  body:
    fontFamily: "'IBM Plex Sans', 'Noto Sans CJK SC', system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "'JetBrains Mono', 'Ubuntu Sans Mono', monospace"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
  xl: "32px"
  section: "28px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    padding: "7px 14px"
---

# Design System: AI 账号中枢 (AI Account Hub)

> **Project-Local Authority**: This `DESIGN.md` governs the AI Account Hub Ubuntu desktop application exclusively.

## 1. Brand Positioning & Design Direction
- **Product & Audience**: Local desktop operations console for an AI power user managing multiple Claude (CCAM + CU), GPT/Codex (GCAM + GU/GUD + Codex-LB), and future Antigravity accounts and schedulers without memorizing CLI commands.
- **Surface Mode**: `Operate` — high information density, immediate state legibility, fast single-click operational workflows.
- **Creative North Star**: **Precision Control Deck** (inspired by Linear, Raycast, Warp, and CC Switch) — calm monochrome architectural surfaces, 1px hairline separation, tabular numeric precision, and surgical semantic accents reserved solely for operational status and official platform brand marks.
- **Tone & Restraint**: Direct Chinese operational copy. Every control names its exact action and reflects real backend state. No decorative gradients, no glowing halos, no nested cards, and no fake metrics.

## 2. Design Tokens
All color, typography, radius, and spacing tokens are defined in CSS custom properties inside `web/src/index.css` under `:root` (light theme) and `[data-theme="dark"]` (dark theme). Components reference semantic tokens only (`--bg-canvas`, `--bg-sidebar`, `--bg-surface`, `--bg-hover`, `--border-subtle`, `--border-strong`, `--text-primary`, `--text-secondary`, `--text-muted`, `--cta-bg`, `--cta-text`, `--status-ok`, `--status-warn`, `--status-err`).

## 3. Color System
- **Palette Character**: Neutral obsidian-slate dark palette and clean cool-stone light palette, letting content, quotas, and status semantics lead.
- **Dark Theme**:
  - Canvas `#0D0F12`, Sidebar `#111318`, Surface `#161920`, Hover `#1E222C`, Input `#12151B`
  - Border subtle `#242935`, Border interactive `#343C4D`
  - Text primary `#F2F4F8`, Secondary `#A0A9B8`, Muted `#828C9E` (>= 4.7:1 on `#0D0F12` & `#161920`)
  - Primary CTA `#ECEEF2` on `#0D0F12`
  - Semantics: OK `#4ADE80` (bar `#22C55E`), Warn `#FBBF24` (bar `#F59E0B`), Danger `#F87171` (bar `#EF4444`), Info `#60A5FA`
- **Light Theme**:
  - Canvas `#F6F7F9`, Sidebar `#EFF1F5`, Surface `#FFFFFF`, Hover `#EEF1F6`, Input `#FFFFFF`
  - Border subtle `#E2E6EE`, Border interactive `#C6CEDB`
  - Text primary `#111318`, Secondary `#475162`, Muted `#5D6778` (>= 5.2:1 on `#FFFFFF` & `#F6F7F9`)
  - Primary CTA `#14171F` on `#FFFFFF`
  - Semantics: OK `#166534` (bar `#16A34A`), Warn `#92400E` (bar `#D97706`), Danger `#991B1B` (bar `#DC2626`), Info `#1D4ED8`
- **Brand Marks (icons only)**: Claude `#D97757`, OpenAI/GPT `#10A37F`, Antigravity official PNG.

## 4. Typography & Hierarchy
- **Font Pairing**: Self-hosted `IBM Plex Sans` (Latin UI & tabular numerals) + `Noto Sans CJK SC` (crisp Simplified Chinese) + self-hosted `JetBrains Mono` (slot IDs, PIDs, ports, timestamps, error codes, logs).
- **Scale & Hierarchy**:
  - Page title (`h1`): `20px` (1.25rem) semi-bold `-0.02em`
  - Section title (`h2`): `15px` (0.9375rem) semi-bold `-0.01em`
  - Table / Body: `13.5px`–`14px` regular, line-height `1.45`–`1.5`
  - Metadata / Table Header: `12px` medium
  - Tabular numerals (`font-variant-numeric: tabular-nums`) mandatory on all percentages, credits, counts, PIDs, and timestamps.
- **Layout Line**: `Layout: Fixed 224px left navigation rail (collapsible drawer <1024px) + fluid single-column operational canvas (max 1440px) with top 52px sticky action bar and optional 420px right-side detail drawer.`

## 5. Spacing & Layout
- **Grid & Container**: Fixed `224px` sidebar + scrollable main workspace (`24px` desktop padding, `16px` tablet/mobile padding).
- **Proximity Rules**: Section separation `24px–28px`, group spacing `16px`, tight item gaps `8px`. Prefer horizontal hairline dividers and clean tables over boxed card grids.
- **Elevation Strategy**: Flat tonal layering (`canvas` -> `surface` -> `popover/modal` with subtle soft structural shadow `0 12px 32px rgba(0,0,0,0.28)` on dialogs/drawers only).

## 6. Component Specifications
- **Buttons**: Single prominent primary CTA per screen (monochrome high-contrast), secondary ghost/outline buttons, danger outline buttons for destructive actions. Fixed height (`32px` compact / `36px` standard), pointer hit target >= `28px`, touch >= `44px` on mobile, explicit loading state without width jitter.
- **Navigation**: Left sidebar with exact hierarchy (`总览` | `账号管理`: `Claude`, `GPT / Codex`, `Antigravity` | `调度中心` | `运行日志` | `系统设置`). Clear active highlight (`--bg-hover` + crisp text primary), responsive slide-over drawer at `<= 1024px`.
- **Tables**: Unified account table (`账号编号 | 账号名称 | 套餐 | 5小时额度 | 周额度 | 积分余额 | 重置时间 | 运行状态 | 操作`), horizontal scroll wrapper on narrow screens (`390px`/`768px`), clickable rows opening the Account Detail Drawer.
- **Quota Bars**: `5px` height rounded track, smooth width transition (`220ms`), semantic color by remaining percentage (`>30%` green, `11–30%` amber, `<=10%` red), accompanied by numeric remaining `%` and reset time.
- **Dialogs & Drawers**: Keyboard Escape closes topmost overlay, clear backdrop, focus ring visible, destructive confirmations never bind Enter by default.
- **State Matrix**: Every view handles `loading` (skeleton rows), `empty` (clear next action), `error` (backend cause + retry button), `stopped` (service offline banner + Start button), and `planned` (Antigravity extension architecture view).

## 7. Motion & Micro-Interactions
- **Tokens**: `--dur-fast: 140ms`, `--dur-normal: 220ms`, `--ease-out: cubic-bezier(0.2, 0.8, 0.2, 1)`.
- **Rules**: Animate `transform`, `opacity`, `background-color`, and `border-color` only. Wrap all transitions/animations in `@media (prefers-reduced-motion: reduce)` fallback.

## 8. Responsive Rules
- **Breakpoints**: `390px` (compact mobile/narrow window), `768px` (tablet/half-screen), `1440px` (standard desktop), `1920px` (wide QHD/4K monitor).
- **Behavior**: Zero horizontal page overflow at all widths; sidebar turns into slide-over drawer below `1024px`; data tables scroll inside their own bordered container on narrow screens; touch targets >= `44px` on narrow screens.

## 9. Accessibility Rules (WCAG 2.2 AA)
- **Contrast**: All body text & muted labels >= `4.5:1` in both light and dark modes; icons and control borders >= `3:1`.
- **Keyboard & Focus**: Tab-navigable controls with `2px solid var(--focus-ring)` `:focus-visible` indicator; `role="switch"` with `aria-checked` on toggles; `aria-label` on icon-only buttons; `aria-hidden="true"` on decorative SVGs.
- **Semantics**: Native `<nav>`, `<main>`, `<header>`, `<button>`, `<table>`, `<th scope="col">`, `<dialog>` / `role="dialog"`.

## 10. Design Anti-Patterns (Taboos)
- No colorful gradient backgrounds, glowing borders, or glassmorphism cards.
- No nested cards or uniform decorative icon-tile grids.
- No eyebrow/kicker text above page headings.
- No emoji standing in for vector icons.
- No fabricated quota percentages, reset times, or credit balances for unsupported fields.

## 11. Visual Acceptance Criteria
- Captured and inspected by independent `visual-reviewer` at `390px`, `768px`, `1440px`, `1920px` in both `dark` and `light` themes across Overview, Accounts (Claude/GPT/Antigravity), Scheduler, Logs, and Settings.
- Zero console errors, zero horizontal page overflow, clean `impeccable detect` and `check-draft-guard.ts`, and passing unit + integration tests.
