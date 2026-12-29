"""`EspiaSQL`: qué sentencias salen de verdad hacia Postgres.

"Cero escrituras" no se demuestra contando filas: un INSERT seguido de un
DELETE deja el mismo recuento. Se demuestra viendo que la sentencia no llega a
emitirse."""

import psycopg


class EspiaSQL:
    """Registra cada sentencia que se ejecuta contra Postgres desde que se
    crea. Intercepta `execute` y `executemany`: los lotes se insertan con el
    segundo, y un espía que sólo mirase el primero daría "cero INSERT" mientras
    se insertan 291 filas."""

    def __init__(self, monkeypatch):
        self.sentencias: list[str] = []
        original_execute = psycopg.Cursor.execute
        original_executemany = psycopg.Cursor.executemany

        def _texto(cur, query) -> str:
            return query if isinstance(query, str) else query.as_string(cur)

        def espiar(cur, query, params=None, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_execute(cur, query, params, **kwargs)

        def espiar_muchos(cur, query, params_seq, **kwargs):
            self.sentencias.append(_texto(cur, query))
            return original_executemany(cur, query, params_seq, **kwargs)

        monkeypatch.setattr(psycopg.Cursor, "execute", espiar)
        monkeypatch.setattr(psycopg.Cursor, "executemany", espiar_muchos)

    def de_tipo(self, verbo: str) -> list[str]:
        return [s for s in self.sentencias if s.lstrip().upper().startswith(verbo)]

    def escrituras(self) -> list[str]:
        return self.de_tipo("INSERT") + self.de_tipo("UPDATE") + self.de_tipo("DELETE")
