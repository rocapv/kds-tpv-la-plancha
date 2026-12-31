#!/usr/bin/env bash
# EL ÚNICO SITIO donde se declaran las rutas, el usuario y los nombres de una instalación.
#
# Hasta el 31/12/2026 el despliegue daba por supuesto tres cosas: que la máquina era la Mint
# 22.3 del aula, que el usuario del sistema se llamaba `roca` y que el árbol colgaba de
# /home/roca. Las tres estaban escritas a mano en las unidades de systemd y repartidas por media
# docena de guiones, así que instalar el producto en el local de otro cliente era un buscar y
# reemplazar, que es justo lo que convierte un despliegue en algo que no se puede repetir.
#
# Aquí se declara todo lo que cambia de una máquina a otra, y el valor por defecto de cada cosa
# reproduce EXACTAMENTE lo que había antes: una instalación que ya funcione no nota este cambio.
# Para instalar en otro sitio NO se edita este fichero, se exportan las variables:
#
#   KDS_RAIZ=/opt/kds KDS_USUARIO=tpv KDS_PREFIJO=kdsbar bash deploy/instalar.sh
#
# Se carga desde un guion de bash con:
#   . "$(dirname "$0")/entorno.sh"        desde deploy/
#   . "$(dirname "$0")/../entorno.sh"     desde deploy/raspa/
#
# Necesita bash (usa BASH_SOURCE y arrays); no se puede cargar con `sh`.

# ── 1 · Dónde está instalado ──────────────────────────────────────────────────
# Raíz del árbol: la carpeta que contiene backend/, frontend/ y deploy/. Se deduce de dónde
# está este fichero, así que una copia del árbol en cualquier sitio se instala desde sí misma.
KDS_RAIZ="${KDS_RAIZ:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"

# Usuario y grupo del sistema que corren el servicio. Por defecto, quien ejecuta el instalador.
KDS_USUARIO="${KDS_USUARIO:-$(id -un)}"
KDS_GRUPO="${KDS_GRUPO:-$KDS_USUARIO}"

# Home de ese usuario. Se pregunta al sistema y solo se cae a /home/<usuario> si no existe,
# que es lo que pasa al generar unidades para un usuario que todavía no está dado de alta.
if [ -z "${KDS_HOME:-}" ]; then
  # El `|| true` no sobra: con un usuario que todavía no existe, `getent` devuelve 2 y, con
  # `pipefail` puesto, la asignación entera falla y el guion se va sin instalar nada.
  KDS_HOME="$(getent passwd "$KDS_USUARIO" 2>/dev/null | cut -d: -f6 || true)"
  KDS_HOME="${KDS_HOME:-/home/$KDS_USUARIO}"
fi

# Prefijo de los nombres: unidades de systemd (`<prefijo>-tpv.service`) y directorios de datos.
# Cambiarlo permite dos instalaciones en la misma máquina sin pisarse.
KDS_PREFIJO="${KDS_PREFIJO:-kds}"
# Nombre largo, el que sale en `systemctl status`.
KDS_NOMBRE="${KDS_NOMBRE:-KDS + TPV Cantina Vesta-9}"

KDS_VENV="${KDS_VENV:-$KDS_RAIZ/backend/.venv}"
KDS_DATOS="${KDS_DATOS:-$KDS_HOME/.local/share/$KDS_PREFIJO-tpv}"
KDS_CERT_DIR="${KDS_CERT_DIR:-$KDS_DATOS/certs}"

# Impresión de comandas a FICHERO (mejora 6). Vacío = no se permite, que es como se instala.
#
# Vive aquí y no en la tabla `ajustes` a propósito: es una guarda contra lo que puede hacer quien
# edita los ajustes, y una guarda que vive en la misma tabla que vigila no guarda nada —bastaría
# poner la carpeta a `/` para que el destino de la impresora volviera a estar libre—. Un local que
# quiera guardar copia de sus comandas en disco pone aquí una carpeta suya y reinstala la unidad.
KDS_IMPRESION_CARPETA="${KDS_IMPRESION_CARPETA:-}"
KDS_IMPRESION_TOPE_KB="${KDS_IMPRESION_TOPE_KB:-2048}"

# ── 2 · Base de datos ─────────────────────────────────────────────────────────
KDS_DB_NAME="${KDS_DB_NAME:-kds_tpv}"
KDS_DB_USER="${KDS_DB_USER:-$KDS_USUARIO}"
# Directorio de la MariaDB de usuario, la que se levanta cuando no se tiene root.
KDS_DB_DATOS="${KDS_DB_DATOS:-$KDS_HOME/.local/share/$KDS_PREFIJO-mariadb}"
# Socket: se coge el primero que exista, igual que hacen las pruebas. En la Mint hay MariaDB de
# usuario; en Raspa, la del sistema. Sin esto las ampliaciones se aplicaban «en el aire».
if [ -z "${KDS_DB_SOCKET:-}" ]; then
  for _kds_s in "$KDS_DB_DATOS/kds.sock" /run/mysqld/mysqld.sock /var/run/mysqld/mysqld.sock; do
    [ -S "$_kds_s" ] && { KDS_DB_SOCKET="$_kds_s"; break; }
  done
  KDS_DB_SOCKET="${KDS_DB_SOCKET:-$KDS_DB_DATOS/kds.sock}"
  unset _kds_s
fi

# Cliente de MariaDB ya montado, para que ningún guion vuelva a decidir por su cuenta por qué
# socket habla ni con qué usuario.
KDS_MARIADB=(mariadb --socket="$KDS_DB_SOCKET" --skip-ssl -u "$KDS_DB_USER")
kds_mariadb() { "${KDS_MARIADB[@]}" "$@"; }

# ── 3 · Red ───────────────────────────────────────────────────────────────────
# Ojo con las tuberías de aquí: este fichero lo cargan guiones con `set -o pipefail`, y un
# `awk … exit` que cierra la tubería antes de tiempo mata al de la izquierda con SIGPIPE y deja
# la orden entera en 141. Pasó de verdad y además **de vez en cuando**, según lo larga que fuera
# la tabla de rutas: el instalador se iba sin decir nada. Por eso ningún awk sale antes de leerlo
# todo, y cada tubería lleva su `|| true`.
KDS_IP="${KDS_IP:-$(hostname -I 2>/dev/null | awk '{print $1}' || true)}"
KDS_IP="${KDS_IP:-127.0.0.1}"
if [ -z "${KDS_RED:-}" ]; then
  # Solo valen las rutas que son una red (llevan barra). La ruta `default` también lleva el
  # `src` de esta máquina, y antes se colaba: la lista de redes acababa diciendo
  # «127.0.0.0/8,default», que no es una red y deja la guarda del proceso sin sentido.
  KDS_RED="$(ip -4 route 2>/dev/null |
             awk -v ip="$KDS_IP" '$0 ~ "src "ip && $1 ~ /\// && r == "" {r = $1}
                                  END {print r}' || true)"
  KDS_RED="${KDS_RED:-192.168.1.0/24}"
fi
# Redes que la aplicación atiende (segunda capa, dentro del proceso).
KDS_REDES="${KDS_REDES:-127.0.0.0/8,$KDS_RED}"
# IP en la que escucha. En la Mint es la de la LAN; tras un frontal (Apache/nginx), 127.0.0.1.
KDS_BIND="${KDS_BIND:-$KDS_IP}"
KDS_PUERTO_HTTPS="${KDS_PUERTO_HTTPS:-8443}"   # TLS lo termina el propio uvicorn
KDS_PUERTO_HTTP="${KDS_PUERTO_HTTP:-8090}"     # solo devuelve un 301 al anterior
KDS_PUERTO_API="${KDS_PUERTO_API:-8092}"       # en Raspa, detrás de Apache, sin TLS propio

# ── 4 · Frontal web (la máquina donde el frontal lo sirve Apache o nginx) ──────
KDS_WEB_RAIZ="${KDS_WEB_RAIZ:-/var/www/html}"
KDS_WEB_PRUEBAS="${KDS_WEB_PRUEBAS:-/var/www/kds_pruebas}"

# ── 5 · systemd ───────────────────────────────────────────────────────────────
KDS_SYSTEMD_DIR="${KDS_SYSTEMD_DIR:-${XDG_CONFIG_HOME:-$KDS_HOME/.config}/systemd/user}"
# Unidad de la base de datos de la que depende el servicio. Vacía = la base la gestiona el
# sistema y el servicio no depende de ninguna unidad nuestra.
#
# Por defecto se deduce del socket: si se está hablando con la MariaDB de usuario que levanta
# este proyecto (la de la Mint, para cuando no hay root), el servicio depende de su unidad; si
# el socket es el de la MariaDB del sistema (Raspa), no. Antes esa dependencia estaba escrita a
# mano en la unidad y en una máquina sin MariaDB de usuario dejaba el servicio sin arrancar,
# porque `Requires=` a una unidad inexistente es un error de arranque, no un aviso.
if [ -z "${KDS_UNIDAD_BD+puesta}" ]; then
  case "$KDS_DB_SOCKET" in
    "$KDS_DB_DATOS"/*) KDS_UNIDAD_BD="$KDS_PREFIJO-mariadb.service";;
    *)                 KDS_UNIDAD_BD="";;
  esac
fi
# `no` genera las unidades pero no habla con systemd: sirve para revisar lo generado y para
# instalar en un directorio de pruebas sin arrancar nada.
KDS_SERVICIOS="${KDS_SERVICIOS:-si}"

# ── 6 · Nombre y certificado (mejora 16) ──────────────────────────────────────
# Vacío = no hay dominio; se usa la CA propia. Con dominio se puede pedir un certificado de
# Let's Encrypt sin abrir el puerto 80: `bash deploy/certificado.sh --letsencrypt`.
KDS_DOMINIO="${KDS_DOMINIO:-}"
# Nombre por el que se llega al servidor: el que va en el certificado y en el frontal web.
KDS_SERVIDOR="${KDS_SERVIDOR:-${KDS_DOMINIO:-kds.local}}"
# Nombres y direcciones de más que deben valer en el certificado, separados por comas, en el
# formato de subjectAltName de OpenSSL:  "DNS:barra.local,IP:10.0.0.5"
KDS_CERT_NOMBRES="${KDS_CERT_NOMBRES:-}"
# Organización que firma: sale en el nombre de la CA y en el del servidor.
KDS_CERT_ORG="${KDS_CERT_ORG:-Cantina Vesta-9}"
KDS_CERT_DIAS="${KDS_CERT_DIAS:-825}"      # tope que aceptan los navegadores para un servidor
KDS_CA_DIAS="${KDS_CA_DIAS:-3650}"         # la CA se instala una vez y dura diez años
# Tamaño de clave. 2048 en los dos a propósito: una CA de 4096 no añade nada cuando el
# certificado que firma es de 2048 —la cadena vale lo que su eslabón más flojo— y en una
# Raspberry Pi cargada generarla costaba minutos, con el instalador parado esperando.
KDS_CA_BITS="${KDS_CA_BITS:-2048}"
KDS_CERT_BITS="${KDS_CERT_BITS:-2048}"
KDS_CERT_CORREO="${KDS_CERT_CORREO:-}"
# Complemento de certbot que sabe escribir el registro TXT en el DNS (dns-ovh, dns-cloudflare…).
KDS_DNS_HOOK="${KDS_DNS_HOOK:-}"

export KDS_RAIZ KDS_USUARIO KDS_GRUPO KDS_HOME KDS_PREFIJO KDS_NOMBRE KDS_VENV KDS_DATOS \
       KDS_CERT_DIR KDS_DB_NAME KDS_DB_USER KDS_DB_DATOS KDS_DB_SOCKET KDS_IP KDS_RED \
       KDS_REDES KDS_BIND KDS_PUERTO_HTTPS KDS_PUERTO_HTTP KDS_PUERTO_API KDS_WEB_RAIZ \
       KDS_WEB_PRUEBAS KDS_SYSTEMD_DIR KDS_UNIDAD_BD KDS_SERVICIOS KDS_DOMINIO \
       KDS_SERVIDOR KDS_CERT_NOMBRES KDS_CERT_ORG KDS_CERT_DIAS KDS_CA_DIAS \
       KDS_CA_BITS KDS_CERT_BITS KDS_CERT_CORREO KDS_DNS_HOOK

# ── 7 · Plantillas ────────────────────────────────────────────────────────────
# Las unidades de systemd y la configuración de nginx se guardan con marcas `@algo@` que se
# sustituyen al instalar. La lista está aquí, en un solo sitio, y una prueba comprueba que no
# haya marcas sin declarar ni variables declaradas que nadie use (`test_despliegue.py`).
#
# @DEP_BD@ es la única que ocupa una línea entera y puede valer dos líneas o ninguna: con la base
# en manos del sistema no hay ninguna unidad nuestra de la que depender.
# Aquí están SOLO las marcas que alguna plantilla usa de verdad: la prueba mira las dos
# direcciones, así que una marca de más se nota igual que una de menos. Las demás variables de
# este fichero (KDS_WEB_RAIZ, KDS_RED, KDS_IP…) las leen los guiones directamente.
kds_marcas() {
  printf '%s\n' \
    "@RAIZ@=$KDS_RAIZ" \
    "@USUARIO@=$KDS_USUARIO" \
    "@GRUPO@=$KDS_GRUPO" \
    "@PREFIJO@=$KDS_PREFIJO" \
    "@NOMBRE@=$KDS_NOMBRE" \
    "@VENV@=$KDS_VENV" \
    "@CERT_DIR@=$KDS_CERT_DIR" \
    "@DB_NAME@=$KDS_DB_NAME" \
    "@DB_USER@=$KDS_DB_USER" \
    "@DB_DATOS@=$KDS_DB_DATOS" \
    "@DB_SOCKET@=$KDS_DB_SOCKET" \
    "@REDES@=$KDS_REDES" \
    "@BIND@=$KDS_BIND" \
    "@PUERTO_HTTPS@=$KDS_PUERTO_HTTPS" \
    "@PUERTO_HTTP@=$KDS_PUERTO_HTTP" \
    "@PUERTO_API@=$KDS_PUERTO_API" \
    "@SERVIDOR@=$KDS_SERVIDOR" \
    "@IMPRESION_CARPETA@=$KDS_IMPRESION_CARPETA" \
    "@IMPRESION_TOPE_KB@=$KDS_IMPRESION_TOPE_KB" \
    "@DEP_BD@="
}

# kds_plantilla <origen> <destino>
# La sustitución se hace en bash, no con sed, por dos razones: el valor puede llevar barras,
# comas o almohadillas sin tener que escaparlas, y @DEP_BD@ puede valer dos líneas o ninguna.
#
# Las líneas que empiezan por `#@` (o `--@` en la SQL) son notas para quien lee la plantilla en
# el repositorio y NO salen en lo generado: un fichero ya sustituido que siga diciendo «esto es
# una plantilla» confunde a quien lo abra dentro de /etc.
kds_plantilla() {
  local origen="$1" destino="$2" texto par marca dep=""
  texto="$(grep -vE '^[[:space:]]*(#|--)@' "$origen")"
  [ -n "$KDS_UNIDAD_BD" ] && dep="Requires=$KDS_UNIDAD_BD
After=$KDS_UNIDAD_BD"
  texto="${texto//@DEP_BD@/$dep}"
  while read -r par; do
    marca="${par%%=*}"
    [ "$marca" = "@DEP_BD@" ] && continue
    texto="${texto//$marca/${par#*=}}"
  done < <(kds_marcas)
  if grep -qE '@[A-Z_]+@' <<<"$texto"; then
    echo "ERROR: $(basename "$origen") deja marcas sin sustituir:" \
         "$(grep -oE '@[A-Z_]+@' <<<"$texto" | sort -u | tr '\n' ' ')" >&2
    return 1
  fi
  mkdir -p "$(dirname "$destino")"
  printf '%s\n' "$texto" > "$destino"
}

# Qué ha quedado resuelto, para poder mirarlo antes de instalar:
#   bash deploy/entorno.sh
kds_resumen() {
  echo "raíz        $KDS_RAIZ"
  echo "usuario     $KDS_USUARIO:$KDS_GRUPO  (home $KDS_HOME)"
  echo "prefijo     $KDS_PREFIJO  → $KDS_PREFIJO-tpv.service, $KDS_PREFIJO-tpv-http.service"
  echo "venv        $KDS_VENV"
  echo "datos       $KDS_DATOS"
  echo "certs       $KDS_CERT_DIR"
  echo "base        $KDS_DB_NAME como $KDS_DB_USER por $KDS_DB_SOCKET"
  echo "red         escucha en $KDS_BIND:$KDS_PUERTO_HTTPS (301 desde $KDS_PUERTO_HTTP); atiende $KDS_REDES"
  echo "systemd     $KDS_SYSTEMD_DIR  (unidad de base: ${KDS_UNIDAD_BD:-ninguna}; servicios: $KDS_SERVICIOS)"
  echo "web         $KDS_WEB_RAIZ"
  echo "servidor    $KDS_SERVIDOR · dominio ${KDS_DOMINIO:-(ninguno: CA propia)}"
}

# Ejecutado en vez de cargado, enseña lo resuelto y se calla.
#   bash deploy/entorno.sh            el resumen
#   bash deploy/entorno.sh --marcas   las marcas de plantilla y su valor (lo usa la prueba)
if [ "${BASH_SOURCE[0]}" = "${0}" ]; then
  case "${1:-}" in
    --marcas) kds_marcas;;
    *)        kds_resumen;;
  esac
fi
