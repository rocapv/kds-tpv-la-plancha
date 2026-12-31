"""Instalación reproducible (mejora 15): ni rutas ni usuario escritos a mano.

Estas pruebas no tocan ni la base de datos ni systemd: ejecutan los guiones de `deploy/` en un
directorio temporal y miran lo que generan. Lo que se comprueba es justo lo que se rompía antes:
que para instalar en otra máquina hubiera que buscar y reemplazar `/home/roca`.

Si el árbol donde corren las pruebas no trae `deploy/` —`deploy/pruebas_en_raspa.sh` solo copia
`backend` y `frontend`— se saltan diciéndolo, en vez de dar un verde que no ha comprobado nada.
"""
import configparser
import os
import re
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

# Plantillas con marcas @COSA@. No entran los vhosts de Apache de Raspa: esos se instalan a mano
# sobre un servidor compartido con Jellyfin y el Director, y se dejan literales a propósito.
PLANTILLAS = ["kds-tpv.service", "kds-tpv-http.service", "kds-mariadb.service",
              "nginx-kds-tpv.conf", "00_crear_bd.sql",
              "raspa/kds-tpv.service", "raspa/kds-actualiza.service",
              "raspa/kds-actualiza.timer"]

# Guiones que ya no pueden tener rutas propias: todo lo suyo sale de entorno.sh.
GUIONES = ["instalar.sh", "certificado.sh", "raspa/publicar.sh", "raspa/migrar.sh",
           # `desplegar.sh` entra el 31/12/2026, y entra porque faltaba: llevaba los nombres de
           # las unidades y el puerto de la comprobación de salud escritos a mano, y esta lista
           # es justo lo que lo habría cantado. El primer despliegue real en Raspa habría fallado
           # en el paso 5 de 5 —con el servicio ya actualizado— porque allí esas unidades de
           # usuario no existen y en el 8443 no escucha nadie.
           "desplegar.sh"]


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


def _marcas_declaradas():
    r = _bash("entorno.sh", "--marcas")
    return {linea.split("=", 1)[0] for linea in r.stdout.splitlines() if linea.startswith("@")}


# ── Mejora 15 · instalación reproducible ──────────────────────────────────────

@falta_deploy
@falta_bash
def test_todas_las_marcas_estan_declaradas():
    """Las dos direcciones: ni plantilla con marca sin declarar, ni marca que nadie use.

    La primera deja un fichero con un `@COSA@` literal dentro de /etc, que es un servicio que no
    arranca. La segunda es basura que se queda para siempre porque nadie se atreve a borrarla.
    """
    declaradas = _marcas_declaradas()
    assert declaradas, "entorno.sh --marcas no devuelve nada"
    todas_usadas = set()
    for nombre in PLANTILLAS:
        texto = (DEPLOY / nombre).read_text(encoding="utf-8")
        usadas = set(re.findall(r"@[A-Z_]+@", texto))
        assert usadas <= declaradas, f"{nombre} usa marcas sin declarar: {usadas - declaradas}"
        todas_usadas |= usadas
    assert declaradas <= todas_usadas, f"marcas declaradas que no usa nadie: {declaradas - todas_usadas}"


@falta_deploy
def test_ningun_guion_lleva_rutas_ni_usuarios_a_mano():
    """`/home/<alguien>` solo puede aparecer en entorno.sh, que es donde se declara."""
    for nombre in GUIONES + PLANTILLAS:
        texto = (DEPLOY / nombre).read_text(encoding="utf-8")
        for linea in texto.splitlines():
            if linea.lstrip().startswith("#") or linea.lstrip().startswith("--"):
                continue    # los comentarios sí pueden citar un ejemplo
            assert "/home/" not in linea, f"{nombre}: ruta de home a mano → {linea}"
            assert "roca" not in linea, f"{nombre}: usuario a mano → {linea}"


@falta_deploy
@falta_bash
def test_instalacion_con_otro_usuario_y_otro_prefijo(tmp_path):
    """El caso que antes obligaba a buscar y reemplazar: otro usuario, otra raíz, otro nombre."""
    destino = tmp_path / "unidades"
    _bash("instalar.sh", "--solo-unidades", str(destino), entorno={
        "KDS_RAIZ": "/opt/kds", "KDS_USUARIO": "camarero", "KDS_HOME": "/srv/camarero",
        "KDS_PREFIJO": "kdsbar", "KDS_NOMBRE": "TPV del bar de abajo",
        "KDS_DB_NAME": "bar", "KDS_DB_SOCKET": "/run/mysqld/mysqld.sock",
        "KDS_IP": "10.0.0.5", "KDS_RED": "10.0.0.0/24", "KDS_SERVIDOR": "tpv.bar"})

    generadas = sorted(p.name for p in destino.glob("*")) + \
                sorted(p.name for p in (destino / "sistema").glob("*"))
    assert "kdsbar-tpv.service" in generadas
    assert "kdsbar-tpv-http.service" in generadas
    # Con el socket de la MariaDB del sistema no se genera la unidad de MariaDB de usuario, y el
    # servicio no debe depender de ella: un Requires= a una unidad que no existe no arranca.
    assert "kdsbar-mariadb.service" not in generadas
    assert "kdsbar-actualiza.service" in generadas
    assert "kdsbar-actualiza.timer" in generadas

    unidad = configparser.ConfigParser(strict=False, interpolation=None)
    unidad.optionxform = str
    unidad.read(destino / "kdsbar-tpv.service")
    assert unidad["Service"]["WorkingDirectory"] == "/opt/kds/backend"
    assert "/opt/kds/backend/.venv/bin/uvicorn" in unidad["Service"]["ExecStart"]
    assert "Requires" not in unidad["Unit"]

    sistema = configparser.ConfigParser(strict=False, interpolation=None)
    sistema.optionxform = str
    sistema.read(destino / "sistema" / "kdsbar-tpv.service")
    assert sistema["Service"]["User"] == "camarero"
    assert sistema["Service"]["Group"] == "camarero"
    assert sistema["Service"]["WorkingDirectory"] == "/opt/kds/backend"

    for fichero in list(destino.glob("*")) + list((destino / "sistema").glob("*")):
        if fichero.is_dir():
            continue
        texto = fichero.read_text(encoding="utf-8")
        assert "roca" not in texto, f"{fichero.name} sigue nombrando al usuario de antes"
        assert "/home/" not in texto, f"{fichero.name} sigue con un home a mano"
        assert "@" not in texto, f"{fichero.name} tiene marcas sin sustituir"


@falta_deploy
@falta_bash
def test_los_valores_por_defecto_no_cambian_la_instalacion_de_siempre(tmp_path):
    """Sin exportar nada, lo generado tiene que ser lo que había antes del 31/12/2026."""
    destino = tmp_path / "porDefecto"
    _bash("instalar.sh", "--solo-unidades", str(destino),
          entorno={"KDS_HOME": "/home/quien", "KDS_USUARIO": "quien",
                   "KDS_DB_SOCKET": "/home/quien/.local/share/kds-mariadb/kds.sock"})
    unidad = (destino / "kds-tpv.service").read_text(encoding="utf-8")
    assert "--port 8443" in unidad
    assert "Requires=kds-mariadb.service" in unidad     # hay MariaDB de usuario: sí depende
    assert (destino / "kds-mariadb.service").is_file()
    assert (destino / "kds-tpv-http.service").read_text(encoding="utf-8").count("--port 8090") == 1
    assert "KDS_SOLO_REDIRECCION=8443" in (destino / "kds-tpv-http.service").read_text(encoding="utf-8")


@falta_deploy
@falta_bash
def test_systemd_entiende_las_unidades_generadas(tmp_path):
    """Que no basten nuestros ojos: lo generado se lo damos a `systemd-analyze verify`."""
    if shutil.which("systemd-analyze") is None:
        pytest.skip("no hay systemd-analyze en esta máquina")
    destino = tmp_path / "u"
    _bash("instalar.sh", "--solo-unidades", str(destino),
          entorno={"KDS_HOME": str(tmp_path), "KDS_PREFIJO": "kdsver"})
    for unidad in sorted(destino.glob("*.service")):
        r = subprocess.run(["systemd-analyze", "verify", str(unidad)],
                           capture_output=True, text=True)
        salida = r.stdout + r.stderr
        # No se mira el código de salida: avisa de cosas del entorno (un usuario que no existe,
        # una unidad de la que depende y que no está instalada aquí). Lo que no puede haber es
        # un error de sintaxis, que es lo que deja el servicio sin arrancar.
        for roto in ("Unknown lvalue", "Failed to parse", "Unknown section",
                     "Invalid section header"):
            assert roto not in salida, f"{unidad.name}: {salida}"


@falta_deploy
@falta_bash
def test_entorno_se_carga_sin_romperse_con_pipefail():
    """Regresión del 31/12/2026: `set -o pipefail` + un `awk … exit` = SIGPIPE y salida 141.

    Lo peor era que fallaba **a veces**, según lo larga que fuera la tabla de rutas de la máquina:
    el instalador se iba con 141 sin haber dicho nada. Se carga diez veces seguidas, y también
    con un usuario que no existe, que es cuando `getent` devuelve 2 y arrastra a la tubería.
    """
    guion = DEPLOY / "entorno.sh"
    for _ in range(10):
        r = subprocess.run(["bash", "-c", f'set -euo pipefail; . "{guion}"; echo listo'],
                           capture_output=True, text=True,
                           env={k: v for k, v in os.environ.items() if not k.startswith("KDS_")})
        assert r.returncode == 0 and "listo" in r.stdout, f"{r.returncode}: {r.stderr}"
    r = _bash("entorno.sh", entorno={"KDS_USUARIO": "nadie_de_este_sistema"})
    assert "/home/nadie_de_este_sistema" in r.stdout


@falta_deploy
@falta_bash
def test_la_sql_de_alta_de_la_base_sale_sustituida():
    r = _bash("instalar.sh", "--sql-bd",
              entorno={"KDS_DB_NAME": "bar_del_puerto", "KDS_DB_USER": "tpv"})
    assert "CREATE DATABASE IF NOT EXISTS bar_del_puerto" in r.stdout
    assert "TO 'tpv'@'localhost'" in r.stdout
    assert "@" not in r.stdout.replace("'tpv'@'localhost'", "")
