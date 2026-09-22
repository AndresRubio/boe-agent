-- `l0_paginas.ventana` recibe la CHECK de fecha ISO que ya llevan sus cuatro
-- hermanas (`cuarentena`, `l0_documentos`, `observaciones_boe`,
-- `contrato_cuarentena`).
--
-- ## Por qué ahora y no en `0004`
--
-- `0004` nació sin ella y `0014` (h) la dio por hueco a propósito: decía que
-- `'2025-01-01/2025-01-31'` era "un valor legal ahí hoy". Medido el
-- 2026-09-22 sobre la base de desarrollo, tras el primer run real: 271 filas
-- en `l0_paginas` y **0** con una ventana que no sea `AAAA-MM-DD`. Y no es
-- casualidad: el único escritor (`comandos/barrido.py`, vía
-- `paginas_redactadas`) pasa siempre `dia.isoformat()`. Un rango nunca ha
-- sido un valor que alguien escriba; sólo un valor que ninguna CHECK
-- prohibía. Esta migración cierra esa diferencia. Sobre una base con un
-- rango de verdad, `ALTER TABLE` falla entero y la migración no se aplica:
-- ese es el comportamiento que se quiere, no uno que haya que atajar.
--
-- `0014` no se toca: está congelada desde el primer run, y su (h) queda
-- como lo que era cuando se escribió.

ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_ventana_es_fecha_iso
    CHECK (ventana ~ '^\d{4}-\d{2}-\d{2}$');
