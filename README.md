# TaskMesh AI Orchestrator

React / Express / tRPC / Drizzle starter, adapted from the Sandbox web-db-user template.

- `pnpm dev`: development server; honors `PORT` (default 3000).
- `pnpm build` / `pnpm start`: build and serve `dist/index.js` and `dist/public/`.
- `pnpm db:migrate`: apply checked-in migrations. `pnpm db:push`: generate and apply new schema changes.
- `pnpm check` / `pnpm test`: types and application tests.

Task classification and routing behavior are documented in [`docs/TASK_CLASSIFICATION.md`](docs/TASK_CLASSIFICATION.md).

## Authentication and per-user data

The workspace requires Manus OAuth. Provider credentials, GitHub connections, chat sessions, and provider usage are scoped to the authenticated account; provider credentials are encrypted server-side. Apply the `0003_auth_owner_isolation` migration before deploying this version. Back up MySQL first because MySQL DDL may not be transactionally reversible.

The migration keeps pre-existing shared credential and chat rows under the inaccessible `__legacy__` owner rather than assigning them to an arbitrary first user. To transfer those rows, configure `OWNER_OPEN_ID` for the intended account, have that account sign in so it is recorded as an administrator, then run `pnpm db:claim-legacy` (or pass the exact administrator `openId`). The command refuses non-admin targets and conflicting records. Do not import the old unscoped browser-local chat backup or aggregate usage file into an account automatically.

Provider keys supplied through server environment variables remain application-level shared fallback credentials; user-entered keys and usage are account-scoped. Treat environment fallbacks as shared service capacity and configure them only intentionally.

Start with the Webdev skill's default-template guide. Platform login, storage, payments and service contracts live in its shared references; read the relevant capability before extending its helper.

`server/_core/publicConfig.ts` exposes only named public runtime values. Private keys stay server-side. The platform serves managed `/manus-storage/` assets; the application does not register a second proxy.

Platform configuration is readable and editable through `webdev.config`. Default settings are initial values, not enforced constraints. The agent may modify the files, commands and configuration or follow the flexible guide for another stack.
