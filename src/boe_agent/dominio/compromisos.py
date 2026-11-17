"""La etiqueta de la decisión 5 (`ingestion/00-decisions.md`): lo que el
proyecto mide son compromisos (concesiones otorgadas, contratos
formalizados), no pagos, y toda cifra publicada lo dice.

Una constante, sin dependencias. Vive aquí y no en un comando porque la
imprimen varios comandos y la pinta `web/` en todas sus páginas
(`base.html`); ninguno tiene que importar a otro para decir lo mismo.

No va en el prompt del chat: cambiaría su huella, que fija el modelo
horneado. La página del chat la lleva por `base.html`, como las demás.

Spec: `docs/superpowers/specs/2026-10-16-arreglos-baratos-design.md` §A9.
"""

#: Una línea, sin nada que escapar en HTML: el comando la imprime con un
#: `print` y la página la pinta tal cual.
ETIQUETA_COMPROMISOS = (
    "Las cifras son compromisos (concesiones otorgadas, contratos formalizados),"
    " no pagos: lo concedido o adjudicado no es lo que llegó a pagarse."
)
