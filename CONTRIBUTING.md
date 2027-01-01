# Contributing

Read [docs/STATUS.md](docs/STATUS.md) for where things stand, [docs/PROJECT-MAP.md](docs/PROJECT-MAP.md) for what the product is, and
[docs/MODULES.md](docs/MODULES.md) for what each backend module offers the others. [web/contract/](web/contract/) is the API. It binds
both sides, so a change there is a change to both.

## Rules

- **The rules in the database are the product.** Never weaken one to make a feature or a test pass.
- Every action that reads, changes or exports evidence writes a ledger row in the same transaction.
- Files from outside are opened only in `correl8.sandbox`.
- What a reader may not open is absent. Names, counts, labels and errors give a closed case away as well as a page does.
- Text that came from an actor is hostile: shown as text, never as HTML, never as a link.
- **Never commit real case material, names or credentials.** Demo and test data are invented. Use `example.test` addresses.
- A message says what happened and what to do next, in plain words.
- Do not edit `src/noctornal_ontology`: change it in NocTORnal and copy it again (`VENDORED.md` there says how).

## Before a pull request

```sh
docker compose -f dev/compose.yml up -d --wait
bash dev/test.sh && ruff check .
cd web && npm run typecheck && npm run lint && npm test
```

A fix comes with a test that fails without it. Security problems go through [SECURITY.md](SECURITY.md), not through an issue.

## How a change travels

1. **An issue first.** It says who could not do what. A defect has steps; a feature has the job it serves.
2. **A design note for anything new** that touches evidence, access, secrets or the schema: one page in [docs/design/](docs/design/) saying what it
   does, what it stores, who may use it, what could go wrong and how that is refused. Written before the code, and kept.
3. **A branch and a pull request.** `feat/...` or `fix/...`, conventional commits, `Closes #N` in the body. Small corrections to documents may go
   straight to `main`.
4. **Tests with the change.** A fix has a test that fails without it. A feature has tests for the refusals as well as the happy path, and a browser
   test when it has a screen.
5. **The gates.** CI runs the backend suite on a real Postgres and a real MinIO, the portal's type check, lint and browser tests, a full install through
   `install.sh`, CodeQL, and an audit of every dependency. Nothing merges red.
6. **A second look.** Somebody who did not write it reads the diff against the checklist in the pull request template.
7. **A release.** The version in `pyproject.toml` and `web/package.json` follows semantic versioning, `CHANGELOG.md` says what a user will notice, and a
   tag `vX.Y.Z` builds the image and the install package. Schema changes are new migrations, applied by `correl8 migrate` on update, and never edited afterwards.
8. **Afterwards.** Dependabot proposes updates every week. A security report is answered through a private advisory and fixed in a patch release.
