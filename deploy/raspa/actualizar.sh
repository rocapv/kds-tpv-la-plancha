#!/usr/bin/env bash
# Trae lo nuevo del repo y lo pone en marcha. Lo llama `kds-actualiza.timer` cada 5 minutos.
#
#   bash deploy/raspa/actualizar.sh           se actualiza si hay algo nuevo
#   bash deploy/raspa/actualizar.sh --forzar   reaplica aunque no haya commits nuevos
#   bash deploy/raspa/actualizar.sh --firma    solo dice si lo que hay en el repo viene firmado
#
# Tres cosas que este guion NO hace, a propósito:
#   · No pisa trabajo hecho en Raspa. Si hay cambios sin commitear, se para y lo dice. Quien
#     esté editando aquí no se encuentra su fichero reescrito a mitad de frase.
#   · No fuerza la rama. Solo avanza en línea recta (--ff-only); si el historial ha divergido,
#     eso lo mira una persona.
#   · No despliega nada que no pase las pruebas. Si fallan, deshace el avance y deja el
#     servicio con la versión de antes, que es la que se sabe que funcionaba.
#
# ── Por qué se comprueba una firma (mejora 14) ────────────────────────────────────────────────
# Esto es un guion que, cada cinco minutos y sin que nadie mire, se baja código de un servidor
# ajeno y lo ejecuta como el usuario del bar. Mientras la cadena sea «quien pueda escribir en
# GitHub puede ejecutar lo que quiera en el bar», basta con que se pierda una contraseña, se filtre
# un token de los que se usan a diario o alguien se equivoque de repositorio para que el TPV
# ejecute lo que le manden. La firma corta esa cadena: se aplica lo que viene firmado por una clave
# que el bar reconoce y nada más.
#
# Se firma el **commit** con git, no un fichero aparte: así la firma viaja con el código y cubre
# todo el árbol (el commit nombra el tree, el tree los ficheros), sin inventar ningún formato
# propio. Vale tanto SSH como GPG, porque quien verifica es `git verify-commit`.
#
# Montarlo, una vez, en el equipo de quien publica:
#
#     ssh-keygen -t ed25519 -C publica-kds -f ~/.ssh/kds_firma
#     git config --global gpg.format ssh
#     git config --global user.signingkey ~/.ssh/kds_firma.pub
#     git config --global commit.gpgsign true        # o firmar a mano con `git commit -S`
#
# Y en el bar, la lista de quién vale (la PÚBLICA, nunca la privada):
#
#     mkdir -p ~/.config/kds
#     echo 'publica-kds namespaces="git" ssh-ed25519 AAAA…' > ~/.config/kds/firmantes
#
# El primer campo de esa línea es UN identificador y no admite espacios: con «publica kds»,
# ssh-keygen contesta «invalid key» y da por mala una firma que es buena.
#
# Mientras no exista esa lista, con `KDS_FIRMA=exigir` (lo de fábrica) **no se aplica nada**: es
# preferible un bar que se queda en la versión de ayer a un bar que ejecuta lo primero que llegue.
# Para la temporada de transición, `KDS_FIRMA=avisar` deja pasar lo no firmado dejándolo escrito
# en el registro, y `KDS_FIRMA=no` apaga la comprobación (no se recomienda; está para una urgencia).
#
# ── Y por qué vuelve atrás también después de reiniciar ───────────────────────────────────────
# Que las pruebas pasen no quiere decir que el servicio arranque: una dependencia que falta en
# Raspa, un fichero de unidad cambiado o una migración a medias dejan la API muerta con las
# pruebas en verde. Por eso después de reiniciar se miran DOS cosas —que systemd dé el servicio
# por activo y que `/api/salud` conteste— y si cualquiera de las dos falla se vuelve al commit de
# antes, se publica otra vez el frontal viejo y se reinicia. El bar se queda en la versión de ayer,
# que es mala noticia, en vez de quedarse sin TPV, que es una noche perdida.
#
# ── De dónde salen las rutas y los nombres ───────────────────────────────────────────────────
# De `deploy/entorno.sh`, que es el único sitio donde se declaran (mejora 15). Aquí había
# escritos a mano el nombre de la unidad (`kds-tpv`), el puerto de la API y el document root del
# sitio de pruebas. Eso, en una máquina con dos instalaciones —distinto `KDS_PREFIJO`, que es
# justo para lo que existe— significaba que actualizar un local **reiniciaba el servicio del
# otro** y le publicaba su frontal encima. No es un detalle de estilo.
#
# Variables propias de este guion (todas con valor de fábrica; están para poder probarlo sin
# tocar el bar):
#   KDS_RAMA            rama que se sigue                     (ASIR-KDS-TPV)
#   KDS_FIRMA           exigir | avisar | no                  (exigir)
#   KDS_FIRMANTES       lista de claves públicas que valen    ($HOME/.config/kds/firmantes)
#   KDS_SERVICIO        unidad de systemd                     ($KDS_PREFIJO-tpv)
#   KDS_SYSTEMCTL       con qué se manda a systemd            (sudo systemctl)
#   KDS_SALUD_URL       a quién se le pregunta si está vivo   (127.0.0.1:$KDS_PUERTO_API)
#   KDS_SALUD_INTENTOS  cuántas veces                         (6)
#   KDS_SALUD_ESPERA    segundos entre intento e intento      (3)
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/entorno.sh"
DIR="$KDS_RAIZ"
RAMA="${KDS_RAMA:-ASIR-KDS-TPV}"
FIRMA="${KDS_FIRMA:-exigir}"
FIRMANTES="${KDS_FIRMANTES:-$HOME/.config/kds/firmantes}"
SERVICIO="${KDS_SERVICIO:-$KDS_PREFIJO-tpv}"
SYSTEMCTL="${KDS_SYSTEMCTL:-sudo systemctl}"
SALUD_URL="${KDS_SALUD_URL:-http://127.0.0.1:$KDS_PUERTO_API/api/salud}"
SALUD_INTENTOS="${KDS_SALUD_INTENTOS:-6}"
SALUD_ESPERA="${KDS_SALUD_ESPERA:-3}"
cd "$DIR"

# ─────────────── La firma ───────────────
# Devuelve 0 si se puede aplicar ese commit y 1 si no. Nunca cambia nada.
comprobar_firma() {
  local commit="$1" salida
  case "$FIRMA" in
    no)
      echo "⚠ comprobación de firma APAGADA (KDS_FIRMA=no)" >&2
      return 0 ;;
    exigir|avisar) ;;
    *)
      echo "✋ KDS_FIRMA solo admite exigir, avisar o no (hay «$FIRMA»)" >&2
      return 1 ;;
  esac

  if [ ! -s "$FIRMANTES" ]; then
    # Sin lista de firmantes no hay nada contra lo que verificar. Con «exigir» eso es un no.
    echo "✋ no hay lista de firmantes en $FIRMANTES" >&2
    echo "   Crea la lista (una línea por clave pública que valga) o actualiza con" >&2
    echo "   KDS_FIRMA=avisar si de verdad quieres entrar sin comprobar la firma." >&2
    if [ "$FIRMA" = "avisar" ]; then
      echo "⚠ sigo porque KDS_FIRMA=avisar" >&2
      return 0
    fi
    return 1
  fi

  # Lo verifica git, que es quien sabe de firmas: SSH o GPG, según venga el commit.
  if salida="$(git -c gpg.ssh.allowedSignersFile="$FIRMANTES" verify-commit "$commit" 2>&1)"; then
    echo "· firma correcta · $(echo "$salida" | grep -m1 -i 'good' || echo "$commit")"
    return 0
  fi
  echo "✋ ${commit:0:7} NO viene firmado por nadie de $FIRMANTES" >&2
  echo "$salida" | sed 's/^/    /' >&2
  if [ "$FIRMA" = "avisar" ]; then
    echo "⚠ sigo porque KDS_FIRMA=avisar; esto NO debería ser lo normal" >&2
    return 0
  fi
  return 1
}

ANTES="$(git rev-parse HEAD)"
git fetch -q origin "$RAMA"
NUEVO="$(git rev-parse "origin/$RAMA")"

# `--firma` es para poder mirar antes de que salte el temporizador: no aplica ni toca nada.
if [ "${1:-}" = "--firma" ]; then
  if comprobar_firma "$NUEVO"; then exit 0; else exit 1; fi
fi

if [ "$ANTES" = "$NUEVO" ] && [ "${1:-}" != "--forzar" ]; then
  echo "sin novedad · ${ANTES:0:7}"
  exit 0
fi

if [ -n "$(git status --porcelain)" ]; then
  echo "✋ hay cambios sin commitear en $DIR; no toco nada" >&2
  git status --short >&2
  exit 1
fi

# La firma se mira ANTES del merge: lo que no está firmado ni siquiera llega al árbol de trabajo.
# Mirarlo después sería inútil —el código ya estaría en disco— y además habría que deshacer.
# También con `--forzar`: reaplicar es volver a ejecutar ese código, así que hay que volver a
# preguntarse de quién es. Si lo que corre ahora es de antes de las firmas, `KDS_FIRMA=avisar`.
if ! comprobar_firma "$NUEVO"; then
  echo "✋ no aplico ${NUEVO:0:7}: me quedo en ${ANTES:0:7}" >&2
  exit 1
fi

git merge --ff-only -q "origin/$RAMA" || { echo "✋ la rama ha divergido, hace falta una persona" >&2; exit 1; }
CAMBIADOS="$(git diff --name-only "$ANTES" HEAD)"

# `--forzar` tiene que reaplicar TAMBIÉN cuando no hay nada nuevo que traer, que es justo el único
# caso en el que alguien lo escribe. Aquí los ficheros salían de `git diff ANTES HEAD`, y estando ya
# en ese commit el diff está vacío: ninguno de los pasos de abajo disparaba y `--forzar` no
# reaplicaba NADA. Decía «reaplica aunque no haya commits nuevos» y no reaplicaba nada.
#
# Lo encontró un despliegue de verdad: el 01/01/2027 a las 07:54 Raspa se reinició con el `merge`
# ya hecho y la suite a medias, y el bar se quedó con el código de la rama, el esquema de
# septiembre y el frontal de septiembre. El temporizador no lo arreglaba —veía el commit puesto y
# decía «sin novedad»— y `--forzar` tampoco. Es decir: el guion no sabía recuperarse de lo único
# de lo que hace falta recuperarse. Hubo que aplicar esquema y frontal a mano.
#
# Reaplicar el árbol entero es deliberadamente bruto, y no pasa nada: los cuatro pasos son
# idempotentes. `pip install` no reinstala lo que ya está, el aplicador de migraciones salta las
# que constan aplicadas, `publicar.sh` copia encima y el reinicio es un reinicio.
FORZADO=0
if [ -z "$CAMBIADOS" ] && [ "${1:-}" = "--forzar" ]; then
  CAMBIADOS="$(git ls-files)"
  FORZADO=1
  echo "== --forzar sin novedad · reaplico el árbol entero (${ANTES:0:7})"
fi

echo "== ${ANTES:0:7} → ${NUEVO:0:7} · $(echo "$CAMBIADOS" | grep -c . ) ficheros"

deshacer() {
  echo "✋ deshaciendo: vuelvo a ${ANTES:0:7}" >&2
  git reset -q --hard "$ANTES"
  # Si ya se había publicado o reiniciado, hay que devolver también lo que está sirviendo.
  bash deploy/raspa/publicar.sh >/dev/null 2>&1 || true
  $SYSTEMCTL restart "$SERVICIO" || true
  # Se dice en voz alta si la versión de antes ha vuelto o no: una vuelta atrás que tampoco
  # levanta es lo único peor que el despliegue que la ha provocado, y entonces hace falta una
  # persona YA. Sin esto, el registro decía «deshecho» y nadie sabía si el bar estaba sirviendo.
  if salud; then
    echo "✋ DESHECHO · ${ANTES:0:7} ha vuelto y contesta" >&2
  else
    echo "✋✋ DESHECHO pero ${ANTES:0:7} TAMPOCO contesta: hace falta una persona" >&2
  fi
  exit 1
}

# ¿Contesta la API? REINTENTA: con un solo intento, en un Pi cargado el arranque tarda más que la
# espera y se deshacía un despliegue que estaba perfectamente: el remedio era peor que la
# enfermedad, porque la vuelta atrás reinicia el servicio OTRA vez y tira las sesiones de quien
# esté trabajando (pasó el 28/09 con alguien conectado desde fuera).
salud() {
  local intento
  for intento in $(seq 1 "$SALUD_INTENTOS"); do
    if curl -fsS --max-time 8 "$SALUD_URL" >/dev/null 2>&1; then return 0; fi
    sleep "$SALUD_ESPERA"
  done
  return 1
}

# ¿Lo da systemd por vivo? Se mira aparte de la salud porque distingue dos averías distintas:
# «arrancó y no contesta» (código roto) de «ni siquiera arrancó» (dependencia, unidad, permisos).
# En el registro del bar esa diferencia es la mitad del diagnóstico.
servicio_en_marcha() {
  local intento
  for intento in $(seq 1 "$SALUD_INTENTOS"); do
    if $SYSTEMCTL is-active --quiet "$SERVICIO"; then return 0; fi
    sleep "$SALUD_ESPERA"
  done
  return 1
}

# 1 · Dependencias, solo si han cambiado
#
# **LOS DOS FICHEROS DE REQUISITOS, no solo uno.** Aquí se instalaba `requirements.txt` a secas y
# justo después se corre la suite, que necesita las de prueba: `test_gestoria.py` importa `lxml` a
# pelo, y por eso está declarada en `requirements-dev.txt`. En un venv hermético —que es lo que hay
# en el bar desde que se arregló eso— `lxml` no aparece por su cuenta, así que esas pruebas fallaban
# y el paso 2 deshacía el despliegue ENTERO con el código ya traído. Lo que se despliega y lo que se
# prueba tienen que instalarse a la vez o no hay forma de que el despliegue pase.
if echo "$CAMBIADOS" | grep -q '^backend/requirements'; then
  echo "· dependencias"
  backend/.venv/bin/pip install -q -r backend/requirements.txt \
                                   -r backend/requirements-dev.txt || deshacer
fi

# 2 · Pruebas, siempre que se toque el backend. Corren sobre una base efímera, nunca la real.
#
# El `pip install` de aquí ya no se calla ni se traga el fallo. Estaba con `>/dev/null 2>&1 || true`,
# y eso convertía «falta una dependencia de prueba y no se ha podido traer» en «trece pruebas rojas
# por un `ImportError`» treinta segundos después: el despliegue se deshacía igual, pero el registro
# del bar no decía por qué. Si esto falla, falta algo de verdad —la suite iba a caer de todas
# formas— así que vale más pararlo aquí y con el motivo escrito.
if echo "$CAMBIADOS" | grep -qE '^backend/(app|sql|pruebas)/'; then
  echo "· pruebas"
  backend/.venv/bin/pip install -q -r backend/requirements-dev.txt || {
    echo "✋ no se han podido instalar las dependencias de prueba: la suite no mediría nada" >&2
    deshacer
  }
  ( cd backend && .venv/bin/python -m pytest -q ) || deshacer
fi

# 3 · Ampliaciones del esquema que falten
#
# PRIMERO SE MIRA Y SE PARA, y solo después se aplica. `--mirar` sale 1 si alguna migración ya
# aplicada tiene el fichero cambiado, y entonces este despliegue **no sigue**: deshace y se queda
# con la versión de antes. Es el motivo entero de guardar huellas.
#
# Antes esto era un `migrar.sh` a secas. El aplicador avisaba de las cambiadas por la salida
# estándar y devolvía 0, así que el `|| deshacer` no saltaba nunca y el aviso se quedaba en una
# línea del journal que no lee nadie, con el despliegue ya dentro y el bar sirviendo. Avisar sin
# parar, en la máquina que lleva los pedidos del día, es casi lo mismo que no avisar.
#
# El orden importa: se mira ANTES de aplicar, no después. Si se dejara que aplicase y luego
# devolviera error, `deshacer` volvería al código viejo con la base ya migrada, que es el único
# estado peor que no desplegar.
if echo "$CAMBIADOS" | grep -q '^backend/sql/'; then
  echo "· esquema (primero se mira)"
  bash deploy/raspa/migrar.sh --mirar || deshacer
  echo "· esquema"
  bash deploy/raspa/migrar.sh || deshacer
fi

# 4 · Pantallas (con su sello de versión, que Apache no lo pone)
if echo "$CAMBIADOS" | grep -qE '^frontend/'; then
  echo "· pantallas"
  bash deploy/raspa/publicar.sh
  # El sitio de pruebas de la LAN (:8093) sirve OTRA copia del frontal y nadie la republicaba:
  # se quedó congelada el 28/09. Contra esa copia corren el QA del cliente y las capturas de los
  # vídeos, así que llevaban días dando por bueno código viejo y culpando al nuevo de fallos que
  # ya estaban arreglados. Una copia de pruebas que no se actualiza no avisa: miente. O se
  # publica junto con la de producción, o no tiene sentido tenerla.
  if [ -d "$KDS_WEB_PRUEBAS" ]; then
    echo "· pantallas del sitio de pruebas ($KDS_WEB_PRUEBAS)"
    bash deploy/raspa/publicar.sh "$KDS_RAIZ/frontend" "$KDS_WEB_PRUEBAS"
  fi
fi

# 5 · La API, si ha cambiado su código
if echo "$CAMBIADOS" | grep -qE '^backend/(app|requirements)'; then
  echo "· reiniciando la API"
  $SYSTEMCTL restart "$SERVICIO" || deshacer
  sleep 3
fi

# 6 · Configuración de Apache: se avisa, pero NO se instala sola. Tocar el servidor web de
#     Raspa afecta a Jellyfin, al Director y a todo lo demás que vive ahí.
#     Con `--forzar` sin novedad NO se avisa: ahí la lista son todos los ficheros del árbol, no los
#     que han cambiado, así que decir «han cambiado vhosts» sería una falsa alarma en el registro
#     del bar cada vez que alguien reaplique. Un aviso que salta sin motivo se deja de leer, y
#     entonces tampoco se lee el día que sí lo tiene.
if [ "$FORZADO" = "0" ] && echo "$CAMBIADOS" | grep -qE '^deploy/raspa/.*\.conf$'; then
  echo "⚠ han cambiado vhosts de Apache en el repo; revísalos e instálalos a mano:"
  echo "$CAMBIADOS" | grep -E '^deploy/raspa/.*\.conf$' | sed 's/^/    /'
fi

# 7 · Y ahora las dos preguntas que de verdad deciden si esto se queda: ¿levanta?, ¿contesta?
if ! servicio_en_marcha; then
  echo "✋ el servicio $SERVICIO no levanta tras actualizar" >&2
  $SYSTEMCTL status "$SERVICIO" 2>&1 | tail -15 >&2 || true
  deshacer
fi
if ! salud; then
  echo "✋ la API no responde tras actualizar ($SALUD_INTENTOS intentos contra $SALUD_URL)" >&2
  deshacer
fi

echo "ACTUALIZADO · $(git log --oneline -1)"
