#!/usr/bin/env bash
# Certificado del servidor, firmado por una CA propia del local.
#
# POR QUÉ UNA CA Y NO UN AUTOFIRMADO. El autofirmado obligaba a aceptar una excepción en cada
# tableta, y una excepción no es lo mismo que confiar: con ella el navegador NO registra el
# service worker, y sin service worker el TPV pierde el modo sin red (apartado 4.9 de la
# memoria) justo el día que se cae el wifi. Con una CA propia instalada en la tableta, el
# certificado del servidor valida de verdad, el candado sale cerrado y el modo sin red funciona.
# Además la CA se instala UNA vez y sirve para los certificados que vengan después: renovar deja
# de ser pasearse por las tabletas.
#
#   bash deploy/certificado.sh                 crea CA y certificado si faltan; si están, los enseña
#   bash deploy/certificado.sh --rehacer       rehace el del servidor y CONSERVA la CA
#   bash deploy/certificado.sh --rehacer-ca    rehace también la CA (hay que reinstalarla en todas
#                                              las tabletas: solo cuando la clave se ha perdido)
#   bash deploy/certificado.sh --verificar     comprueba la cadena con openssl y las fechas
#   bash deploy/certificado.sh --letsencrypt   camino de Let's Encrypt por DNS-01 (con dominio)
#   bash deploy/certificado.sh [opciones] DIR  usa DIR en vez de $KDS_CERT_DIR
#
# Qué deja en el directorio:
#   ca-key.pem   clave de la CA (0600). No sale del servidor y no se copia a ninguna tableta.
#   ca.pem/.crt  certificado de la CA. ESTO es lo que se instala en tabletas y portátiles.
#   key.pem      clave del servidor (0600)
#   cert.pem     certificado del servidor, firmado por la CA
#   fullchain.pem  cert.pem + ca.pem, que es lo que debe servir el proceso TLS
#   LEEME-CA.txt instrucciones de instalación en Android, Linux, Windows y iPad
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/entorno.sh"

MODO=normal; DIR=""
for arg in "$@"; do
  case "$arg" in
    --rehacer)     MODO=rehacer;;
    --rehacer-ca)  MODO=rehacer-ca;;
    --verificar)   MODO=verificar;;
    --letsencrypt) MODO=letsencrypt;;
    -*) echo "opción desconocida: $arg" >&2; exit 2;;
    *)  DIR="$arg";;
  esac
done
DIR="${DIR:-$KDS_CERT_DIR}"
mkdir -p "$DIR"

CA="$DIR/ca.pem"; CA_KEY="$DIR/ca-key.pem"
CERT="$DIR/cert.pem"; KEY="$DIR/key.pem"; CADENA="$DIR/fullchain.pem"

# Si el certificado es un enlace, lo pone otro (Let's Encrypt, --letsencrypt): aquí no se toca
# nada. Sin esto el instalador abortaría en una máquina con dominio, que es la buena.
if [ -L "$CERT" ] && [ "$MODO" = normal ]; then
  echo "· $CERT es un enlace a $(readlink "$CERT"): lo gestiona Let's Encrypt, no este guion"
  openssl x509 -in "$CERT" -noout -subject -enddate
  exit 0
fi

# subjectAltName: sin esto ningún navegador moderno acepta el certificado, mire la CA que mire.
# Se juntan el nombre del servidor, localhost, la IP de la máquina y lo que añada
# KDS_CERT_NOMBRES; los repetidos se quitan, que OpenSSL protesta por ellos.
nombres() {
  local lista="DNS:$KDS_SERVIDOR,DNS:localhost,IP:$KDS_IP,IP:127.0.0.1"
  [ -n "$KDS_CERT_NOMBRES" ] && lista="$lista,$KDS_CERT_NOMBRES"
  tr ',' '\n' <<<"$lista" | sed 's/^ *//; s/ *$//' | grep -v '^$' | awk '!visto[$0]++' |
    paste -sd, -
}

cadena() {   # el proceso TLS tiene que servir servidor + CA: a la tableta le falta el eslabón
  cat "$CERT" "$CA" > "$CADENA" 2>/dev/null || cp "$CERT" "$CADENA"
  chmod 644 "$CADENA"
}

verificar() {
  echo "· cadena"
  openssl verify -CAfile "$CA" "$CERT"
  echo "· CA       $(openssl x509 -in "$CA" -noout -subject -enddate | tr '\n' ' ')"
  echo "· servidor $(openssl x509 -in "$CERT" -noout -subject -enddate | tr '\n' ' ')"
  echo "· nombres  $(openssl x509 -in "$CERT" -noout -ext subjectAltName | tail -n +2 | tr -s ' \n' ' ')"
  # Que la clave sea la del certificado: un cert.pem y un key.pem descasados dan un error de
  # TLS que no dice nada, y pasa cada vez que se rehace uno de los dos a mano.
  local a b
  a="$(openssl x509 -in "$CERT" -noout -pubkey | openssl sha256)"
  b="$(openssl pkey -in "$KEY" -pubout | openssl sha256)"
  [ "$a" = "$b" ] || { echo "✋ key.pem NO es la clave de cert.pem" >&2; return 1; }
  echo "· clave    key.pem corresponde a cert.pem"
}

instrucciones() {
  cat > "$DIR/LEEME-CA.txt" <<FIN
CA de $KDS_CERT_ORG · instalar en los equipos que abran el TPV
=============================================================

Lo que se copia a cada equipo es SOLO el fichero ca.crt. La clave ca-key.pem se queda en el
servidor: quien la tenga puede firmar certificados a nombre de cualquier sitio.

Comprobar que es el nuestro antes de instalar (huella SHA-256):
  $(openssl x509 -in "$CA" -noout -fingerprint -sha256 | cut -d= -f2)

TABLETA ANDROID (Android 11 o posterior)
  1. Pasar ca.crt a la tableta (cable, memoria USB o descargándolo de la red del local).
  2. Ajustes → Seguridad → Cifrado y credenciales → Instalar un certificado →
     **Certificado de CA** → Instalar de todas formas → elegir ca.crt.
     Ojo: desde Android 11 no vale abrir el fichero desde el navegador; hay que entrar por
     Ajustes. Y hay que elegir «Certificado de CA», no «Certificado de VPN y aplicaciones».
  3. Sale un aviso de que la red puede estar supervisada: es normal con cualquier CA propia.
  4. Comprobar: Ajustes → Seguridad → Credenciales de confianza → pestaña USUARIO.
  5. Abrir https://$KDS_SERVIDOR/ en Chrome: candado cerrado y sin aviso. Entonces —y solo
     entonces— se registra el service worker y el TPV aguanta una caída de red.

PORTÁTIL LINUX (Debian, Ubuntu, Mint)
  sudo cp ca.crt /usr/local/share/ca-certificates/$KDS_PREFIJO-ca.crt
  sudo update-ca-certificates
  Firefox lleva su propio almacén: Ajustes → Privacidad y seguridad → Ver certificados →
  Autoridades → Importar → ca.crt → marcar «Confiar en esta CA para identificar sitios web».

PORTÁTIL WINDOWS
  certutil -addstore -user Root ca.crt
  (o doble clic en ca.crt → Instalar certificado → Usuario actual → Colocar todos los
  certificados en: Entidades de certificación raíz de confianza)

IPAD / IPHONE
  1. Mandar ca.crt al dispositivo y abrirlo: queda como «perfil descargado».
  2. Ajustes → Perfil descargado → Instalar.
  3. IMPRESCINDIBLE: Ajustes → General → Información → Ajustes de confianza de certificados →
     activar la confianza completa para esta CA. Sin este tercer paso el perfil está instalado
     pero el navegador sigue sin fiarse.

SI SE REHACE LA CA (--rehacer-ca) hay que repetir esto en todos los equipos. Por eso renovar el
certificado del servidor se hace con --rehacer, que conserva la CA y no obliga a tocar nada.
FIN
  echo "· instrucciones en $DIR/LEEME-CA.txt"
}

case "$MODO" in
verificar)
  [ -f "$CA" ] || { echo "✋ no hay $CA; ejecuta sin --verificar para crearlo" >&2; exit 1; }
  verificar; exit 0;;

letsencrypt)
  # Camino para quien tenga dominio propio. DNS-01 y no HTTP-01 a propósito: el servidor de un
  # bar no tiene por qué tener el puerto 80 abierto a internet, y con DNS-01 no hace falta.
  echo "Let's Encrypt por DNS-01"
  [ -n "$KDS_DOMINIO" ] || { cat >&2 <<FIN
✋ falta KDS_DOMINIO. Este camino es solo para quien tenga dominio propio; sin él, la CA del
   local (este mismo guion sin opciones) es la respuesta correcta.
     KDS_DOMINIO=tpv.ejemplo.es KDS_CERT_CORREO=yo@ejemplo.es KDS_DNS_HOOK=dns-ovh \\
       bash deploy/certificado.sh --letsencrypt
FIN
    exit 1; }
  VIVO="/etc/letsencrypt/live/$KDS_DOMINIO"
  if [ -r "$VIVO/fullchain.pem" ]; then
    echo "· ya hay certificado en $VIVO; lo enlazo en $DIR"
    ln -sf "$VIVO/fullchain.pem" "$CADENA"
    ln -sf "$VIVO/fullchain.pem" "$CERT"
    ln -sf "$VIVO/privkey.pem"   "$KEY"
    echo "· listo. El servicio ya sirve el certificado de Let's Encrypt."
    echo "  Nada que instalar en las tabletas: su CA ya viene de fábrica."
    exit 0
  fi
  command -v certbot >/dev/null || echo "⚠ certbot no está instalado: sudo apt install certbot"
  [ -n "$KDS_DNS_HOOK" ] || echo "⚠ falta KDS_DNS_HOOK (dns-ovh, dns-cloudflare, dns-route53…)"
  cat <<FIN

Lo que falta es dar de alta el dominio; el resto está preparado. Pasos, con root:

 1 · Complemento de DNS de tu proveedor y sus credenciales (solo lectura de zona + escritura
     de TXT; nunca la clave de toda la cuenta):
       sudo apt install python3-certbot-${KDS_DNS_HOOK:-dns-PROVEEDOR}
       sudo install -m 600 /dev/null /etc/letsencrypt/${KDS_DNS_HOOK:-dns-PROVEEDOR}.ini

 2 · Pedir el certificado (no toca el puerto 80, así que no hay que abrirlo):
       sudo certbot certonly --${KDS_DNS_HOOK:-dns-PROVEEDOR} \\
         --${KDS_DNS_HOOK:-dns-PROVEEDOR}-credentials /etc/letsencrypt/${KDS_DNS_HOOK:-dns-PROVEEDOR}.ini \\
         --preferred-challenges dns -d '$KDS_DOMINIO' -d '*.$KDS_DOMINIO' \\
         ${KDS_CERT_CORREO:+-m '$KDS_CERT_CORREO' }--agree-tos --non-interactive

 3 · Engancharlo al servicio (esto ya lo hace este mismo guion):
       bash deploy/certificado.sh --letsencrypt

 4 · Que la renovación reinicie el servicio, en /etc/letsencrypt/renewal-hooks/deploy/$KDS_PREFIJO:
       #!/bin/sh
       systemctl --user -M $KDS_USUARIO@ restart $KDS_PREFIJO-tpv.service

Mientras no haya dominio, la CA del local hace el mismo trabajo dentro del local.
FIN
  exit 0;;
esac

# ── CA ────────────────────────────────────────────────────────────────────────
if [ ! -f "$CA" ] || [ "$MODO" = rehacer-ca ]; then
  if [ -f "$CERT" ] && [ ! -f "$CA" ] && [ "$MODO" = normal ]; then
    # Instalación anterior al 31/12/2026: tiene el autofirmado y ninguna CA. No se toca nada
    # sin que lo pidan, porque rehacer el certificado tira las sesiones TLS en marcha.
    echo "· hay un certificado autofirmado anterior en $DIR y ninguna CA propia."
    echo "  Para pasar a la CA propia (y recuperar el service worker):"
    echo "     bash deploy/certificado.sh --rehacer"
    cadena
    openssl x509 -in "$CERT" -noout -subject -enddate
    exit 0
  fi
  [ "$MODO" = rehacer-ca ] && echo "⚠ CA nueva: hay que reinstalarla en TODAS las tabletas."
  echo "· CA propia de $KDS_CERT_ORG ($KDS_CA_DIAS días)"
  openssl req -x509 -newkey "rsa:$KDS_CA_BITS" -nodes -days "$KDS_CA_DIAS" \
    -keyout "$CA_KEY" -out "$CA" \
    -subj "/C=ES/ST=Valencia/L=Burjassot/O=$KDS_CERT_ORG/CN=$KDS_CERT_ORG CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "subjectKeyIdentifier=hash" 2>/dev/null
  chmod 600 "$CA_KEY"; chmod 644 "$CA"
  cp "$CA" "$DIR/ca.crt"          # la extensión que Android reconoce al instalar
  rm -f "$CERT" "$KEY"            # el certificado viejo ya no lo firma esta CA
fi

# ── Certificado del servidor ──────────────────────────────────────────────────
if [ -f "$CERT" ] && [ "$MODO" = normal ]; then
  echo "· ya existe $CERT (usa --rehacer para regenerarlo)"
  cadena; [ -f "$DIR/LEEME-CA.txt" ] || instrucciones
  verificar
  exit 0
fi

SAN="$(nombres)"
echo "· certificado del servidor para $SAN ($KDS_CERT_DIAS días)"
CSR="$(mktemp)"; EXT="$(mktemp)"
trap 'rm -f "$CSR" "$EXT"' EXIT
cat > "$EXT" <<FIN
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$SAN
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
FIN
openssl req -newkey "rsa:$KDS_CERT_BITS" -nodes -keyout "$KEY" -out "$CSR" \
  -subj "/C=ES/ST=Valencia/L=Burjassot/O=$KDS_CERT_ORG/CN=$KDS_SERVIDOR" 2>/dev/null
openssl x509 -req -in "$CSR" -CA "$CA" -CAkey "$CA_KEY" -CAcreateserial \
  -days "$KDS_CERT_DIAS" -sha256 -extfile "$EXT" -out "$CERT" 2>/dev/null
chmod 600 "$KEY"; chmod 644 "$CERT"
cadena
instrucciones
verificar
