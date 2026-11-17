import logging

# Sin configurar, los eventos del registro no salen por ningún lado, ni por el
# manejador de último recurso de `logging` (que escribiría los WARNING por
# stderr). Sólo el bloque `__main__` de un comando los encamina, con
# `comandos.registro.correr`.
logging.getLogger(__name__).addHandler(logging.NullHandler())
