# Registros: borrados hechos a mano en la base de desarrollo (5433)

Las migraciones nunca borran. Cuando una fila de `contrato` en 5433 no la publicó el BOE sino
que la fabricó un defecto nuestro, el dueño decide borrarla y se hace con un guion de un solo
uso, en una transacción, que sólo lee si no se le pasa `--borrar` y aborta si lo que encuentra
no es exactamente lo esperado. Aquí se guardan el guion y lo que imprimió, como registro: **no
son parte del paquete, ningún test los corre y no deben volver a correrse** (encontrarían otro
estado y abortarían).

## 2026-10-01 — S9c: 213 versiones cerradas falsas

- Decisión del dueño DS9c-3 (2026-09-30), diseño
  `docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md` §2.3.1,
  `PROGRESS.md` §40.
- Guion: [`2026-10-01-s9c-borra-213-versiones-falsas.py`](2026-10-01-s9c-borra-213-versiones-falsas.py).
  Calcula la clave en Python porque `0029`, que define `clave_adjudicatario`, aún no estaba
  aplicada cuando corrió; la revisión final de S9c comprobó que coincide con la de SQL para todo
  valor que la tabla admite. Endurecido antes de borrar (commit explícito, `valid_to IS NOT
  NULL` en el `DELETE`, exactamente 4 anuncios y 20 lotes).
- En seco, y la misma lista impresa por `--borrar` antes de borrar:

```
lotes con varios adjudicatarios: 20 en 4 anuncios
  BOE-B-2025-105 lote 1: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 11: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 2: falsas 2, cerradas que se quedan 0
  BOE-B-2025-105 lote 3: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 6: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 7: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 8: falsas 1, cerradas que se quedan 0
  BOE-B-2025-105 lote 9: falsas 1, cerradas que se quedan 0
  BOE-B-2025-1075 lote 1: falsas 1, cerradas que se quedan 0
  BOE-B-2025-2696 lote 1: falsas 13, cerradas que se quedan 0
  BOE-B-2025-2696 lote 2: falsas 11, cerradas que se quedan 0
  BOE-B-2025-2696 lote 3: falsas 15, cerradas que se quedan 0
  BOE-B-2025-2696 lote 4: falsas 15, cerradas que se quedan 0
  BOE-B-2025-2696 lote 5: falsas 11, cerradas que se quedan 0
  BOE-B-2025-6071 lote 10: falsas 51, cerradas que se quedan 0
  BOE-B-2025-6071 lote 2: falsas 19, cerradas que se quedan 0
  BOE-B-2025-6071 lote 5: falsas 19, cerradas que se quedan 0
  BOE-B-2025-6071 lote 6: falsas 19, cerradas que se quedan 0
  BOE-B-2025-6071 lote 7: falsas 11, cerradas que se quedan 0
  BOE-B-2025-6071 lote 9: falsas 19, cerradas que se quedan 0
total falsas: 213 (esperadas 213); cerradas que se quedan en esos lotes: 0
```

  De la corrida con `--borrar` se conservaron sólo sus cuatro últimas líneas; la última fue
  `borradas 213 versiones cerradas falsas; commit hecho`. Después: 7 versiones cerradas en toda
  la tabla, las del reparseo legítimo de S6b (2026-09-25).
