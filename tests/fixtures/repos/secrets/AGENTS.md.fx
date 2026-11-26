# Deploy

- Release with the token {{SECRET:github-pat}} from the vault.
- The service account key is {{SECRET:aws-access-key}}.
- Set DB_PASSWORD for the local database: {{SECRET:generic-secret}}
- Connect with {{SECRET:url-credentials}} in staging.

```
{{SECRET:private-key-block}}
```

- Run tests with `pnpm test`.
