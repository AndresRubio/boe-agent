"""El almacén: un módulo por tabla (o par L0/L1), más `conexion` y
`migraciones` como infraestructura del paquete.

Capa `db/`: aquí vive el SQL de cada store. Nada de aquí abre la conexión ni
aplica migraciones por su cuenta -- eso es de `comandos/`.

Invariantes:
- Importa `dominio/` y, hoy, `fuentes/` y `red/` (los stores que paginan);
  nunca `comandos/`, y nadie de abajo la importa a ella.
- La transacción no es uniforme: algunas funciones comitean (y rollback en
  el mismo `except`) dentro de sí mismas, otras la dejan enteramente al
  llamante. Cada función lo dice en su propio docstring -- verificar con
  `grep -n "commit()\\|rollback()"` antes de asumir cuál es.
"""
