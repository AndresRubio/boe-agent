-- `page_size` y `total_elements` en l0_paginas, y `page_size` dentro del
-- grano.
--
-- `pagina` no identifica nada por sí sola. La página 3 con pageSize=200 y
-- la página 3 con pageSize=10000 son recortes distintos de la fuente, y el
-- grano de 0004 -- (fuente, endpoint, ventana, pagina, fetched_at) -- las
-- trataba como observaciones de la misma cosa: reingerir un día ya
-- almacenado con otro pageSize marcaba la página 0 como `modificada`,
-- fabricando un evento de corrección que nunca ocurrió, y cualquier suma
-- por ventana mezclaba las dos particiones (medido: 477 organizaciones y
-- 523 personas físicas para un día que tiene 291 y 309).
--
-- `total_elements` es el valor que declaraba el sobre para esa ventana en
-- esa descarga. Ya se comprueba contra él al paginar; guardarlo convierte
-- esa comprobación en un hecho persistido y auditable en vez de
-- transitorio, y es lo que permite que `l0.cobertura` cuadre las páginas
-- almacenadas contra el universo declarado en lugar de sumar lo que haya y
-- devolver un número con aplomo. El libro de conteos de la unidad 3 lo
-- necesita de todas formas.
--
-- Va en 0005 y no editando 0004 porque 0004 **está aplicada** en la base
-- de desarrollo (puerto 5433, `migracion` la registra el 2026-09-12
-- 06:35:57) y su checksum está guardado: editar el fichero haría que el
-- ejecutor lanzase MigracionAlterada, que es el ejecutor funcionando bien.

ALTER TABLE l0_paginas ADD COLUMN page_size integer;
ALTER TABLE l0_paginas ADD COLUMN total_elements integer;

-- Relleno exacto, no estimado.
--
-- `page_size` se recupera del `source_url`, que es la URL efectivamente
-- solicitada y lleva el parámetro literal. No es una suposición: es el
-- mismo valor que se mandó.
UPDATE l0_paginas
SET page_size = (substring(source_url from 'pageSize=([0-9]+)'))::integer
WHERE page_size IS NULL;

-- `total_elements` solo se puede derivar sin suponer nada cuando la
-- ventana tiene una única página: ahí el recorrido ya verificó que la
-- longitud de `content` era `totalElements`, y esa longitud es
-- registros + registros_descartados. Para una ventana de varias páginas
-- no hay forma de recuperarlo de lo almacenado, y no se inventa: la fila
-- se queda a NULL y el SET NOT NULL de abajo aborta la migración. Es lo
-- correcto -- una migración que no puede interpretar los datos existentes
-- tiene que parar y que lo mire una persona, no rellenar con un número
-- plausible en un almacén de auditoría.
UPDATE l0_paginas p
SET total_elements = p.registros + p.registros_descartados
WHERE p.total_elements IS NULL
  AND NOT EXISTS (
    SELECT 1 FROM l0_paginas o
    WHERE o.fuente = p.fuente
      AND o.endpoint = p.endpoint
      AND o.ventana = p.ventana
      AND o.page_size = p.page_size
      AND o.pagina <> p.pagina
  );

ALTER TABLE l0_paginas ALTER COLUMN page_size SET NOT NULL;
ALTER TABLE l0_paginas ALTER COLUMN total_elements SET NOT NULL;

-- El grano pasa a incluir `page_size`.
ALTER TABLE l0_paginas DROP CONSTRAINT l0_paginas_grano;
ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_grano
  UNIQUE (fuente, endpoint, ventana, page_size, pagina, fetched_at);

ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_page_size_positivo
  CHECK (page_size >= 1);

ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_total_elements_no_negativo
  CHECK (total_elements >= 0);

-- Una página no puede traer más registros de los que caben en ella. BDNS
-- honra `pageSize` (medido), así que incumplirlo significa que el
-- `page_size` registrado no describe la petición que trajo esos
-- registros -- y entonces el grano miente.
ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_cabe_en_su_pagina
  CHECK (registros + registros_descartados <= page_size);

-- Una página no puede traer más registros de los que la ventana declara.
ALTER TABLE l0_paginas
  ADD CONSTRAINT l0_paginas_no_excede_la_ventana
  CHECK (registros + registros_descartados <= total_elements);
