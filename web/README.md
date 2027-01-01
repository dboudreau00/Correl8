# Correl8 portal

Run the commands in this directory. Use Node 26 and the checked-in lockfile. On a fresh checkout use `npm ci --ignore-scripts`.

- `npm run dev` serves the portal and in-memory mock on [localhost](http://localhost:5173). Restart to restore fixtures.
- `npm run dev -- --mode backend` proxies /api to localhost on port 8080, or to the address in `CORREL8_URL`.
- `npm run build` checks strict TypeScript and writes dist. Serve dist at the origin root with an index fallback for deep links. The mock is excluded from this bundle.
- `npm run typecheck` and `npm run lint` check the application, mock and browser tests.
- `npm test` builds the bundle and runs Chromium against a fresh preview on port 4173. The preview applies a same-origin content policy. Install its browser once with `npx playwright install chromium`.
- `npx playwright test live` walks the main flows on a real server instead. Set `CORREL8_LIVE` to its address, with the built portal served from it, and
  `CORREL8_LIVE_PEOPLE` to a JSON file of accounts as `tests/live.spec.ts` describes. It seals evidence, which cannot be deleted before its lock ends, so
  give it a throwaway deployment. Without the variable it is skipped.
- `npm run shots` rebuilds and records the responsive views in `shots` using a separate preview on port 4184.

## Local fixtures

Use localhost for the secure development cookies. Use only invented input. The mock accepts any nonempty demonstration password and a six-digit sample code. Use DEMO-RECOVERY for the recovery path. For a fresh-code prompt, six zeroes simulate a refusal.

| Email | Scenario |
| --- | --- |
| admin@example.test | Full workspace |
| analyst@example.test | Author |
| reviewer@example.test | Independent review |
| viewer@example.test | Read-only and restricted sections |
| change@example.test | Required password change |
| intake@example.test | File intake blocked until declaration and code confirmation |

Open `bit_forge` for the populated profile, `bit_lathe` for comparison and `North Loom` for a group. Search for `loom.07@example.test` to see shared identifiers. The `archive_400`, `Long Roster`, `empty_page`, `old_forge`, `hash_check` and `purged_record` fixtures exercise size and exception states.

The mock demonstrates portal interactions only. Do not use real case data. It shares mutable records between sessions within one process. It simulates intake, timing, review, analysis, custody, permissions and declarations. Downloaded reports are text samples. The mock provides no durable storage, cryptographic verification or real authentication.
