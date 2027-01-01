## What and why

## How it was tested

## Checklist

- [ ] An issue describes the problem, and this closes it (`Closes #N`)
- [ ] Tests fail without the change and pass with it
- [ ] No rule in the database was weakened, and access is checked in the API
- [ ] Every new read, change or export of evidence writes a ledger row
- [ ] A schema change is a new migration; no existing one was edited
- [ ] The contract (`web/contract/`) matches on both sides
- [ ] Documents and the changelog say what a user will notice
