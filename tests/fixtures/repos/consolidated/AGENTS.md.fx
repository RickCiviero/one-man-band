## Commands
- Use `pnpm` for all package tasks.
- Run tests with `pnpm test --filter api`.
- Build with `pnpm build`.

## Conventions
- Use 2-space indentation.
- Prefer named exports.
- Write commit messages in the Conventional Commits style.
- Keep pull requests small.
- Reply in English.

## Testing
- Use `vitest`, never `jest`.

## Security and safety
- Never commit secrets or `.env` files.
- Never force-push to `main`.
- Never print secrets in logs.

## Scoped rules
### `apps/api/**`
- Validate every request body with the shared schema.
- Never log request bodies.

### `packages/legacy/**`
- Use `yarn` in this folder (overrides the root rule).
