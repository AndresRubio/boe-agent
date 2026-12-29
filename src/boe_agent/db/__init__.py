"""The store: one module per table (or L0/L1 pair), plus `connection`, `migrations`, `lock`,
`writing` and `dumps` as the package's infrastructure.

No store opens its connection or applies migrations: a command does, with `connection.connect_db`
to read or `writing.open_for_writing` to write. `dumps` is the exception, because renaming or dropping a
database cannot run inside it.

Invariants:
- No store imports `network/` or `commands/`.
- Transactions are not uniform: each function says in its docstring whether it commits.
"""
