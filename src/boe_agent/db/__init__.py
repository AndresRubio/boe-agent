"""El almacén: un módulo por tabla (o par L0/L1), más `conexion`,
`migraciones`, `cerrojo`, `escritura` y `volcados` como infraestructura del paquete.

Aquí vive el SQL de cada store. Ningún store abre la conexión ni aplica
migraciones: eso lo decide el `_main` de un comando de `comandos/`, que abre
con `conexion.conectar` para leer o con `escritura.abrir` para escribir (esta
toma el cerrojo de corrida y aplica las migraciones pendientes).

`volcados` es infraestructura de las copias y es la excepción: abre sus propias
conexiones, a la base `postgres` de un servidor, a `<base>` y a `<base>_nueva`,
porque renombrar y borrar una base no corre dentro de la que se renombra. No
aplica migraciones; `cambiar` toma el cerrojo de corrida de `<base>` para que
ningún comando escriba en la copia mientras la cambia.

Invariantes:
- Importa `dominio/` y `fuentes/`; hoy ningún store importa `red/`, así que
  ninguno sale a la red. Nunca importa `comandos/`, y nadie de abajo la importa
  a ella.
- La transacción no es uniforme: algunas funciones comitean (y rollback en
  el mismo `except`) dentro de sí mismas, otras la dejan enteramente al
  llamante. Cada función lo dice en su propio docstring; verificar con
  `grep -n "commit()\\|rollback()"` antes de asumir cuál es.
"""
