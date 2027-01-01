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
