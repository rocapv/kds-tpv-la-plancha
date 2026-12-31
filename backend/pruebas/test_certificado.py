"""Certificado en el que confíen las tabletas (mejora 16): la CA propia del local.

Lo que importa aquí no es que el guion diga que ha hecho un certificado, sino que `openssl` dé
la cadena por buena: sin eso el navegador de la tableta no registra el service worker y el TPV
se queda sin modo sin red, que es el fallo que trajo esta mejora.

Si el árbol donde corren las pruebas no trae `deploy/` —`deploy/pruebas_en_raspa.sh` solo copia
`backend` y `frontend`— se saltan diciéndolo, en vez de dar un verde que no ha comprobado nada.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
DEPLOY = RAIZ / "deploy"

falta_deploy = pytest.mark.skipif(
    not (DEPLOY / "entorno.sh").is_file(),
    reason=f"este árbol no trae deploy/ ({RAIZ}); se prueba en un clon completo")
falta_bash = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("openssl") is None,
    reason="hacen falta bash y openssl")


def _bash(guion, *args, entorno=None, espera_fallo=False):
    # Se quitan TODAS las KDS_* heredadas: conftest deja puestas KDS_DB_NAME, KDS_DB_SOCKET y
    # KDS_DB_USER para las pruebas de la API, y si se colaran aquí estaríamos comprobando el
    # entorno de las pruebas en vez del que resuelve entorno.sh por su cuenta.
    env = {k: v for k, v in os.environ.items() if not k.startswith("KDS_")}
    env.update(entorno or {})
    r = subprocess.run(["bash", str(DEPLOY / guion), *args],
                       capture_output=True, text=True, env=env)
    if not espera_fallo:
        assert r.returncode == 0, f"{guion} falló:\n{r.stdout}\n{r.stderr}"
    return r


@pytest.fixture(scope="module")
def certificados(tmp_path_factory):
    """Una CA y un certificado de servidor recién hechos, en un directorio de usar y tirar."""
    if not (DEPLOY / "entorno.sh").is_file() or shutil.which("openssl") is None:
        pytest.skip("hacen falta deploy/ y openssl")
    dir_cert = tmp_path_factory.mktemp("certs")
    _bash("certificado.sh", str(dir_cert), entorno={
        "KDS_SERVIDOR": "tpv.bar", "KDS_IP": "10.0.0.5",
        "KDS_CERT_NOMBRES": "DNS:cocina.bar,IP:10.0.0.9", "KDS_CERT_ORG": "Bar de abajo"})
    return dir_cert


def _openssl(*args):
    return subprocess.run(["openssl", *args], capture_output=True, text=True)


@falta_deploy
@falta_bash
def test_la_cadena_valida(certificados):
    """Lo que de verdad importa: que `openssl` dé la cadena por buena."""
    r = _openssl("verify", "-CAfile", str(certificados / "ca.pem"),
                 str(certificados / "cert.pem"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert ": OK" in r.stdout


@falta_deploy
@falta_bash
def test_la_ca_firma_y_el_servidor_no(certificados):
    """Una CA que no es CA no sirve, y un servidor que SÍ es CA es un agujero."""
    ca = _openssl("x509", "-in", str(certificados / "ca.pem"), "-noout",
                  "-ext", "basicConstraints").stdout
    assert "CA:TRUE" in ca
    servidor = _openssl("x509", "-in", str(certificados / "cert.pem"), "-noout",
                        "-ext", "basicConstraints").stdout
    assert "CA:FALSE" in servidor
    uso = _openssl("x509", "-in", str(certificados / "cert.pem"), "-noout",
                   "-ext", "extendedKeyUsage").stdout
    assert "TLS Web Server Authentication" in uso


@falta_deploy
@falta_bash
def test_el_certificado_cubre_los_nombres_por_los_que_se_entra(certificados):
    """Sin subjectAltName no hay navegador moderno que lo acepte, CA o no CA."""
    san = _openssl("x509", "-in", str(certificados / "cert.pem"), "-noout",
                   "-ext", "subjectAltName").stdout
    for nombre in ("DNS:tpv.bar", "DNS:localhost", "IP Address:10.0.0.5",
                   "IP Address:127.0.0.1", "DNS:cocina.bar", "IP Address:10.0.0.9"):
        assert nombre in san, f"falta {nombre} en {san}"


@falta_deploy
@falta_bash
def test_lo_que_se_lleva_a_la_tableta_y_lo_que_no(certificados):
    """La tableta se lleva ca.crt; la clave de la CA se queda, y con permisos de solo dueño."""
    assert (certificados / "ca.crt").is_file()
    assert (certificados / "ca.crt").read_text() == (certificados / "ca.pem").read_text()
    assert oct((certificados / "ca-key.pem").stat().st_mode)[-3:] == "600"
    assert oct((certificados / "key.pem").stat().st_mode)[-3:] == "600"
    # La cadena que sirve el proceso TLS: servidor primero, CA después.
    cadena = (certificados / "fullchain.pem").read_text()
    assert cadena.count("BEGIN CERTIFICATE") == 2
    assert cadena.startswith((certificados / "cert.pem").read_text().split("\n")[0])
    leeme = (certificados / "LEEME-CA.txt").read_text(encoding="utf-8")
    assert "ANDROID" in leeme and "Certificado de CA" in leeme
    assert "SOLO el fichero ca.crt" in leeme
    assert "ca-key.pem" in leeme            # dice qué NO se copia, que es lo importante
    assert "WINDOWS" in leeme and "IPAD" in leeme and "LINUX" in leeme


@falta_deploy
@falta_bash
def test_rehacer_el_certificado_no_obliga_a_volver_a_las_tabletas(certificados):
    """--rehacer cambia el del servidor y CONSERVA la CA: ese es todo el sentido de tener CA."""
    huella_ca = _openssl("x509", "-in", str(certificados / "ca.pem"), "-noout",
                         "-fingerprint", "-sha256").stdout
    serie = _openssl("x509", "-in", str(certificados / "cert.pem"), "-noout", "-serial").stdout
    _bash("certificado.sh", "--rehacer", str(certificados),
          entorno={"KDS_SERVIDOR": "tpv.bar", "KDS_IP": "10.0.0.5",
                   "KDS_CERT_NOMBRES": "DNS:cocina.bar,IP:10.0.0.9",
                   "KDS_CERT_ORG": "Bar de abajo"})
    assert _openssl("x509", "-in", str(certificados / "ca.pem"), "-noout",
                    "-fingerprint", "-sha256").stdout == huella_ca
    assert _openssl("x509", "-in", str(certificados / "cert.pem"), "-noout",
                    "-serial").stdout != serie
    assert _openssl("verify", "-CAfile", str(certificados / "ca.pem"),
                    str(certificados / "cert.pem")).returncode == 0


@falta_deploy
@falta_bash
def test_verificar_caza_una_clave_descasada(certificados, tmp_path):
    """Un cert.pem y un key.pem que no son pareja dan un error de TLS que no dice nada."""
    suplantada = tmp_path / "otra.pem"
    _openssl("genrsa", "-out", str(suplantada), "2048")
    copia = (certificados / "key.pem").read_text()
    (certificados / "key.pem").write_text(suplantada.read_text())
    try:
        r = _bash("certificado.sh", "--verificar", str(certificados), espera_fallo=True)
        assert r.returncode != 0
        assert "NO es la clave" in r.stdout + r.stderr
    finally:
        (certificados / "key.pem").write_text(copia)


@falta_deploy
@falta_bash
def test_letsencrypt_sin_dominio_no_inventa_nada(tmp_path):
    """Sin dominio, el camino DNS-01 no se puede andar: hay que decirlo, no fingirlo."""
    r = _bash("certificado.sh", "--letsencrypt", str(tmp_path), espera_fallo=True,
              entorno={"KDS_DOMINIO": ""})
    assert r.returncode != 0
    assert "KDS_DOMINIO" in r.stderr


@falta_deploy
@falta_bash
def test_letsencrypt_con_dominio_explica_el_camino(tmp_path):
    r = _bash("certificado.sh", "--letsencrypt", str(tmp_path),
              entorno={"KDS_DOMINIO": "tpv.ejemplo.es", "KDS_DNS_HOOK": "dns-ovh",
                       "KDS_CERT_CORREO": "yo@ejemplo.es"})
    assert "certbot certonly --dns-ovh" in r.stdout
    assert "--preferred-challenges dns" in r.stdout
    assert "-d 'tpv.ejemplo.es'" in r.stdout
    # DNS-01 justamente para no tener que abrir el 80 del bar a internet.
    assert "no toca el puerto 80" in r.stdout


@falta_deploy
@falta_bash
def test_una_instalacion_con_el_autofirmado_viejo_no_se_rompe_sola(tmp_path):
    """Quien venga del autofirmado sigue sirviendo mientras no pida el cambio, pero se le dice."""
    viejo = tmp_path / "viejo"
    viejo.mkdir()
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
             "-keyout", str(viejo / "key.pem"), "-out", str(viejo / "cert.pem"),
             "-subj", "/CN=kds.local")
    r = _bash("certificado.sh", str(viejo))
    assert "autofirmado anterior" in r.stdout
    assert "--rehacer" in r.stdout
    assert not (viejo / "ca.pem").exists()
    # Y aun así deja fullchain.pem, que es lo que la unidad de systemd va a servir.
    assert (viejo / "fullchain.pem").read_text() == (viejo / "cert.pem").read_text()
