"""`SQLSpy`: the statements that really reach Postgres.

Counting rows cannot show "no writes": an INSERT followed by a DELETE leaves the same count.
"""

import psycopg


class SQLSpy:
    """Records every statement executed from its creation. It intercepts `executemany` too,
    which batches use."""

    def __init__(self, monkeypatch):
        self.statements: list[str] = []
        original_execute = psycopg.Cursor.execute
        original_executemany = psycopg.Cursor.executemany

        def _text(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def spy(cur, query, params=None, **kwargs):
            self.statements.append(_text(cur, query))
            return original_execute(cur, query, params, **kwargs)

        def spy_many(cur, query, params_seq, **kwargs):
            self.statements.append(_text(cur, query))
            return original_executemany(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", spy)
        monkeypatch.setattr(psycopg.Cursor, "executemany", spy_many)

    def of_type(self, verb: str) -> list[str]:
        return [s for s in self.statements if s.lstrip().upper().startswith(verb)]

    def writes(self) -> list[str]:
        return self.of_type("INSERT") + self.of_type("UPDATE") + self.of_type("DELETE")
