#!/bin/bash
# Envoltorio de la tubería programada en el Mac: espera a Docker y a la base 5433,
# corre el contenedor `boe-tuberia:fijada`, deja su salida en un registro del día y
# publica en el Centro de notificaciones el `aviso.txt` que el contenedor escribe.
#
# Salida: el código del contenedor (0 al día; 1 incompleta o fallida, o un fallo al
# reparar la copia local o al publicar con cualquier resultado; 2 rechazo por esquema
# o variable ausente; 3 otra orden tenía el cerrojo), o 69 si el propio
# envoltorio se niega a correr (falta el fichero de entorno, tiene un modo distinto
# de 600, o Docker o la base 5433 no estuvieron listos a tiempo).
#
# Por qué `bash` y `set -u` sin `set -e`: macOS trae bash 3.2, y el código del
# contenedor se lee después de la corrida, así que un fallo no puede cortar el script.
#
# Variables, con su valor por omisión:
#   BOE_TUBERIA_FICHERO_ENTORNO  $HOME/.config/boe-agent/tuberia.env
#   BOE_TUBERIA_REGISTROS        $HOME/Library/Logs/boe-agent
#   BOE_TUBERIA_ESPERA           300 (segundos)

set -u

# launchd da a un agente de usuario solo `/usr/bin:/bin:/usr/sbin:/sbin`, y `docker` es un
# enlace de Docker Desktop en `/usr/local/bin`. Se añaden los directorios de Docker al
# final del PATH (al final, para que unos programas falsos puestos antes sigan ganando).
#   BOE_TUBERIA_RUTAS_DOCKER  /usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin
PATH="$PATH:${BOE_TUBERIA_RUTAS_DOCKER:-/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin}"

REPOSITORIO=$(cd "$(dirname "$0")/../.." && pwd -P)
FICHERO_ENTORNO=${BOE_TUBERIA_FICHERO_ENTORNO:-$HOME/.config/boe-agent/tuberia.env}
REGISTROS=${BOE_TUBERIA_REGISTROS:-$HOME/Library/Logs/boe-agent}
ESPERA=${BOE_TUBERIA_ESPERA:-300}
DATOS=$REPOSITORIO/despliegue/datos
CONTENEDOR_BASE=boe-agent-db-1
REGISTRO=$REGISTROS/tuberia-$(date +%Y-%m-%d).log

mkdir -p "$REGISTROS" "$DATOS"

# Escribe una línea en el registro del día.
registrar() {
    printf '%s\n' "$1" >> "$REGISTRO"
}

# Publica un texto en el Centro de notificaciones.
# Por qué el texto va como argumento (`on run argv`): el guion de AppleScript es siempre
# el mismo, así que ninguna comilla ni barra del texto puede salirse y ejecutar nada.
# Por qué no `system attribute`: lee la variable de entorno como MacRoman y estropea las
# tildes de cada aviso (`í` llega como `√≠`); el argumento llega en UTF-8.
# Un fallo al publicar no cambia el código de salida, pero deja su código en el registro.
avisar() {
    osascript -e 'on run argv' \
        -e 'display notification (item 1 of argv) with title "boe-agent"' \
        -e 'end run' -- "$1" > /dev/null 2>&1
    publicado=$?
    if [ "$publicado" -ne 0 ]; then
        registrar "No se pudo publicar el aviso: osascript salió con código $publicado."
    fi
}

# Anota el motivo, avisa y sale con 69 sin haber corrido el contenedor.
negarse() {
    registrar "$1"
    avisar "$1"
    exit 69
}

# El modo del fichero en octal. Por qué dos formas: `stat -c %a` es la de Linux (y la de
# GNU stat) y `stat -f %Lp` la de macOS; se prueba la primera y, si falla, la segunda.
modo_de() {
    stat -c %a "$1" 2> /dev/null || stat -f %Lp "$1" 2> /dev/null
}

# Dice si Docker contesta y la base 5433 está sana; si no, deja el motivo en `causa`.
causa=""
listo() {
    if ! docker info > /dev/null 2>&1; then
        causa="Docker no contestó"
        return 1
    fi
    estado=$(docker inspect -f '{{.State.Health.Status}}' "$CONTENEDOR_BASE" 2> /dev/null)
    if [ "$estado" != "healthy" ]; then
        causa="$CONTENEDOR_BASE no estaba healthy"
        return 1
    fi
    return 0
}

registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: inicio"

# Marcador de inicio, en el directorio temporal y borrado al salir.
marca=$(mktemp "${TMPDIR:-/tmp}/boe-tuberia-marca.XXXXXX") || negarse "La tubería no corrió: no se pudo crear el marcador de inicio."
trap 'rm -f "$marca"' EXIT

if [ ! -f "$FICHERO_ENTORNO" ]; then
    negarse "La tubería no corrió: no existe el fichero de entorno $FICHERO_ENTORNO."
fi
modo=$(modo_de "$FICHERO_ENTORNO")
if [ "$modo" != "600" ]; then
    negarse "La tubería no corrió: el fichero de entorno $FICHERO_ENTORNO debe tener modo 600 y tiene ${modo:-desconocido}."
fi

# Por qué se comprueba aquí: con `set -u`, una espera que no es un número entero hace
# abortar la aritmética del bucle con la salida 1 y sin aviso.
case "$ESPERA" in
    ''|*[!0-9]*)
        negarse "La tubería no corrió: BOE_TUBERIA_ESPERA debe ser un número entero de segundos y vale $ESPERA."
        ;;
esac
# Por qué `10#`: bash lee `08` y `09` como octal inválido y falla en la aritmética del bucle.
ESPERA=$((10#$ESPERA))

# Espera a Docker y a la base, con una sonda cada 5 s hasta agotar `ESPERA`.
inicio=$SECONDS
while ! listo; do
    restante=$((ESPERA - (SECONDS - inicio)))
    if [ "$restante" -le 0 ]; then
        negarse "La tubería no corrió: $causa tras ${ESPERA} s."
    fi
    paso=5
    if [ "$restante" -lt "$paso" ]; then
        paso=$restante
    fi
    sleep "$paso"
done

# `--pull never`: si falta `boe-tuberia:fijada` falla al momento, sin buscarla en Docker Hub.
caffeinate -is docker run --rm --pull never --name boe-tuberia --env-file "$FICHERO_ENTORNO" \
    -v "$DATOS:/datos" boe-tuberia:fijada >> "$REGISTRO" 2>&1
codigo=$?
registrar "== $(date '+%Y-%m-%d %H:%M:%S') tubería: fin con código $codigo"

# Publica el aviso del contenedor si lo escribió en esta corrida (no es más viejo que el
# marcador) y no está vacío. Por qué `! -ot` y no `-nt`: con `-nt` un aviso escrito en el
# mismo segundo que el marcador no contaría como "más nuevo" si bash compara las fechas
# en segundos enteros (sin medir en bash 3.2); `! -ot` lo acepta en los dos casos, y uno de
# una corrida anterior es más viejo por mucho más que un segundo.
aviso=$DATOS/aviso.txt
if [ -s "$aviso" ] && [ ! "$aviso" -ot "$marca" ]; then
    avisar "$(cat "$aviso")"
elif [ "$codigo" -eq 2 ]; then
    avisar "La tubería se negó a arrancar (código 2): falta una variable de configuración o el esquema no es el esperado; mira el registro $REGISTRO."
elif [ "$codigo" -eq 3 ]; then
    avisar "La tubería no corrió: otra orden tenía el cerrojo de la ejecución (código 3)."
elif [ "$codigo" -ne 0 ]; then
    avisar "La tubería terminó con el código $codigo sin dejar aviso: Docker o el contenedor fallaron, mira el registro $REGISTRO."
fi

exit "$codigo"
