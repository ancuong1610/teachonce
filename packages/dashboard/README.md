# @teachonce/dashboard

The web app where users manage taught automations and test them safely. React +
Vite + TypeScript, CSS Modules. All data is mocked — no backend call yet.

Recording **and** phase review are **not** here — they live in
[`@teachonce/extension`](../extension) (the toolbar + the Chrome side panel).

## Commands

Run from the repo root (npm workspaces) or from this folder:

```bash
npm run dev --workspace @teachonce/dashboard     # http://localhost:5173
npm run build --workspace @teachonce/dashboard   # tsc -b && vite build
npm run typecheck --workspace @teachonce/dashboard
```

## Screens

| Route | Screen | Figma ref |
|---|---|---|
| `/library` | Workflow library (list + run detail) | `04 Workflow Library — Refined` |
| `/test-lab` | Safe test run / sandbox | `05 Test Lab — Disabled Lock` |

After the side panel's **Done — Send**, the extension opens `/library?handoff=<id>`
with the recorded session in `chrome.storage`. Turning that session into Test Lab
steps is a follow-up.

The top nav bar (`AppShell`) is a prototype shell for clicking between screens —
not part of the Figma design.

## Layout

```
src/
  app/          RouterProvider config, AppShell chrome, nav list
  components/   WindowFrame, ui/ primitives (Button, Surface, Field, …)
  features/     one folder per screen (library, test-lab)
  mocks/        stand-in data until the API exists
  styles/       global.css (imports @teachonce/shared/tokens.css)
design/         the approved Figma refs, for reference
```

Design tokens, the `Icon` set and shared types (`WorkflowSpecification` mirrors
`CONTRIBUTING.md`) live in [`@teachonce/shared`](../shared).

## Conventions

- CSS Modules (`*.module.css`) per component, values from the shared `tokens.css`.
  No CSS framework, no UI library — see the repo `CLAUDE.md`.
- Path aliases: `@/` → `src/`, `@teachonce/shared` → `../shared/src`.

## Contract tests

`npm run test:contract` (from the root, needs `uv`) starts the real backend app with in-memory storage and fake executors and runs this dashboard's API client against it. It does not open any screen. A plain `npm test` skips these tests.
