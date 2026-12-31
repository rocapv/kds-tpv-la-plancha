"""Integración continua y la puerta del despliegue (mejora 18).

El flujo de GitHub **no se puede ejecutar desde aquí** —haría falta subir, y este trabajo no sube
nada—, así que lo que se comprueba de él es lo que se puede comprobar sin ejecutarlo: que es YAML
válido, que los pasos llaman a los comandos de verdad del proyecto y que no se le ha olvidado nada
de lo que hace falta para que la suite arranque (MariaDB, el usuario, los dos ficheros de
requisitos, `PYTHONNOUSERSITE`). Queda dicho en `PENDIENTES.md` que su primera ejecución de verdad
está sin ver.

Lo que sí se prueba de arriba abajo es **la puerta**: `ci_estado.sh` contra un `gh` de mentira y un
fichero de marcas, y que `desplegar.sh` se niega en los tres casos en que tiene que negarse. Es el
mismo truco que usa `test_despliegue.py` con su `systemctl` de mentira, y es el que permite probar
un guion de despliegue sin desplegar nada.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
DEPLOY = RAIZ / "deploy"
FLUJO = RAIZ / ".github" / "workflows" / "pruebas.yml"

falta_deploy = pytest.mark.skipif(
    not (DEPLOY / "ci_estado.sh").is_file(),
    reason=f"este árbol no trae deploy/ ({RAIZ}); se prueba en un clon completo")
falta_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="hace falta bash")


def _bash(guion, *args, entorno=None, cwd=None):
    env = {**os.environ, "PATH": os.environ["PATH"], **(entorno or {})}
    return subprocess.run(["bash", str(guion), *args], capture_output=True, text=True,
                          env=env, cwd=str(cwd or RAIZ))


@pytest.fixture
def gh_de_mentira(tmp_path):
    """Un `gh` que contesta lo que le digamos, el primero del PATH.

    Así se prueban las cuatro respuestas de `ci_estado.sh` sin red y sin repositorio.
    """
    def poner(salida: str, codigo: int = 0):
        falso = tmp_path / "gh"
        falso.write_text("#!/usr/bin/env bash\n"
                         f"cat <<'FIN'\n{salida}\nFIN\n"
                         f"exit {codigo}\n", encoding="utf-8")
        falso.chmod(0o755)
        return {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    return poner


# ─────────────── El flujo ───────────────
@falta_deploy
def test_el_flujo_existe_y_es_yaml_valido():
    assert FLUJO.is_file(), f"falta {FLUJO}"
    import yaml           # declarado en requirements-dev.txt: si falta, que falle a gritos
    d = yaml.safe_load(FLUJO.read_text(encoding="utf-8"))
    # `on:` lo lee YAML como el booleano True, que es la gracia de YAML 1.1.
    assert d[True] or d.get("on"), "el flujo no dice cuándo se ejecuta"
    assert "pytest" in d["jobs"]


@falta_deploy
def test_el_flujo_monta_lo_que_la_suite_necesita():
    """Si falta una de estas cosas, el flujo falla en su primera ejecución y nadie sabe por qué."""
    texto = FLUJO.read_text(encoding="utf-8")
    # MariaDB de verdad: `conftest.py` habla por socket UNIX, no por TCP, así que un contenedor de
    # servicio de GitHub no vale. Esto es justo lo que se olvida al copiar un flujo de otro sitio.
    assert "mariadb-server" in texto and "systemctl start mariadb" in texto
    assert "mysqld.sock" in texto, "hace falta decirle dónde está el socket"
    assert "KDS_DB_USER" in texto, "db.py coge el usuario de ahí"
    # Los DOS ficheros de requisitos: sin el de desarrollo no hay pytest ni lxml.
    assert "backend/requirements.txt" in texto and "backend/requirements-dev.txt" in texto
    # Y el entorno hermético, por lo mismo que en el banco de Raspa.
    assert "PYTHONNOUSERSITE" in texto
    assert re.search(r"python -m pytest", texto), "el flujo tiene que correr la suite"


@falta_deploy
def test_el_flujo_acota_los_permisos_de_la_base():
    """La misma acotación que hay en Raspa, que ya cazó un fallo real: si una prueba se equivoca de
    nombre de base, falla en vez de tocar otra cosa."""
    texto = FLUJO.read_text(encoding="utf-8")
    assert "kds" in texto and "test%" in texto
    assert "ON *.*" not in texto, "no se dan permisos sobre todas las bases"


# ─────────────── La puerta: ci_estado.sh ───────────────
@falta_deploy
@falta_bash
@pytest.mark.parametrize("respuesta, espera", [
    ('[{"status":"completed","conclusion":"success"}]', "exito"),
    ('[{"status":"completed","conclusion":"failure"}]', "fallo"),
    ('[{"status":"in_progress","conclusion":null}]', "en_marcha"),
    ('[]', None),          # sin ejecuciones: cae a los otros caminos
])
def test_ci_estado_lee_lo_que_dice_gh(gh_de_mentira, respuesta, espera):
    entorno = gh_de_mentira(respuesta)
    r = _bash(DEPLOY / "ci_estado.sh", "abc123", entorno=entorno)
    assert r.returncode == 0, r.stderr
    if espera:
        assert r.stdout.strip() == espera
    else:
        assert r.stdout.strip() == "desconocido"


@falta_deploy
@falta_bash
def test_sin_saber_nada_dice_desconocido_y_no_exito(gh_de_mentira):
    """Lo más importante de este guion: **ante la duda no dice que todo va bien.**"""
    entorno = gh_de_mentira("", codigo=1)
    r = _bash(DEPLOY / "ci_estado.sh", "commitquenoexiste", entorno=entorno)
    assert r.stdout.strip() == "desconocido"


@falta_deploy
@falta_bash
def test_el_fichero_local_vale_para_un_local_sin_internet(gh_de_mentira, tmp_path):
    """Un bar sin internet no puede preguntarle a GitHub, pero sí puede saber que las pruebas de
    ESTE commit pasaron en esta máquina hace un rato."""
    entorno = gh_de_mentira("[]")
    marca = DEPLOY / ".ultima_ejecucion"
    previo = marca.read_text(encoding="utf-8") if marca.exists() else None
    try:
        marca.write_text("abc123 exito 2026-12-31T16:00:00\n", encoding="utf-8")
        assert _bash(DEPLOY / "ci_estado.sh", "abc123", entorno=entorno).stdout.strip() == "exito"
        marca.write_text("abc123 fallo 2026-12-31T16:00:00\n", encoding="utf-8")
        assert _bash(DEPLOY / "ci_estado.sh", "abc123", entorno=entorno).stdout.strip() == "fallo"
        # Y la marca de OTRO commit no vale: es justo el fallo que haría inútil todo esto.
        assert _bash(DEPLOY / "ci_estado.sh", "otrocommit",
                     entorno=entorno).stdout.strip() == "desconocido"
    finally:
        if previo is None:
            marca.unlink(missing_ok=True)
        else:
            marca.write_text(previo, encoding="utf-8")


# ─────────────── La puerta: desplegar.sh ───────────────
@falta_deploy
@falta_bash
@pytest.mark.parametrize("respuesta, en_la_salida", [
    ('[{"status":"completed","conclusion":"failure"}]', "FALLARON en integración continua"),
    ('[{"status":"in_progress","conclusion":null}]', "todavía se están ejecutando"),
    ('[]', "no se ha podido saber"),
])
def test_desplegar_se_niega_si_la_ultima_ejecucion_no_fue_bien(gh_de_mentira, respuesta,
                                                               en_la_salida):
    """Lo que pedía el encargo. Y se comprueba que **se niega antes de tocar nada**: la copia de
    seguridad es el paso siguiente, así que si el guion llegara a hacerla ya habría pasado la
    puerta.
    """
    # `KDS_CI_COMMIT` porque el árbol donde corren las pruebas no es un clon de git: sin ella,
    # `ci_estado.sh` no tendría commit que consultar y contestaría «desconocido» antes de llegar a
    # preguntarle a nadie, que es lo que hace de verdad —y está bien que lo haga— pero no es el
    # camino que esta prueba quiere medir.
    entorno = {**gh_de_mentira(respuesta), "KDS_CI_COMMIT": "abc123"}
    marca = DEPLOY / ".ultima_ejecucion"
    previo = marca.read_text(encoding="utf-8") if marca.exists() else None
    try:
        marca.unlink(missing_ok=True)
        r = _bash(DEPLOY / "desplegar.sh", entorno=entorno)
        assert r.returncode == 1, f"tenía que abortar:\n{r.stdout}\n{r.stderr}"
        assert "DESPLIEGUE ABORTADO" in r.stdout
        assert en_la_salida in r.stdout, r.stdout
        assert "Copia de seguridad previa" not in r.stdout, \
            "se ha negado DESPUÉS de empezar a trabajar"
    finally:
        if previo is not None:
            marca.write_text(previo, encoding="utf-8")


@falta_deploy
@falta_bash
def test_la_puerta_se_puede_saltar_a_proposito_y_lo_dice(gh_de_mentira):
    """`KDS_SIN_CI=1` para un local sin internet. Lo que no puede es saltarse por descuido ni en
    silencio: lo dice por pantalla, y el que lo pone asume la comprobación."""
    entorno = {**gh_de_mentira("[]"), "KDS_SIN_CI": "1"}
    r = _bash(DEPLOY / "desplegar.sh", entorno=entorno)
    assert "KDS_SIN_CI=1" in r.stdout
    # Pasa la puerta y sigue con el despliegue de verdad; aquí no nos interesa cómo acabe —no hay
    # servicio que reiniciar en esta máquina—, solo que la puerta no lo haya parado.
    assert "DESPLIEGUE ABORTADO: no se ha podido saber" not in r.stdout


@falta_deploy
def test_la_marca_no_entra_en_el_repositorio():
    """Es un resultado local, no código: si se commiteara, un despliegue daría por bueno el
    resultado de la máquina de otro."""
    assert "deploy/.ultima_ejecucion" in (RAIZ / ".gitignore").read_text(encoding="utf-8")


@falta_deploy
@falta_bash
def test_sin_repositorio_no_se_despliega_y_se_dice_como_arreglarlo(gh_de_mentira):
    """Un despliegue desde un paquete sin `.git` no tiene commit que consultar.

    La respuesta correcta es negarse —no se puede saber, no se despliega— pero **diciendo cómo se
    arregla**, porque si no el mensaje es «no se ha podido saber» y quien lo lee no tiene por dónde
    empezar. Para eso está `KDS_CI_COMMIT`.
    """
    entorno = gh_de_mentira('[{"status":"completed","conclusion":"success"}]')
    marca = DEPLOY / ".ultima_ejecucion"
    previo = marca.read_text(encoding="utf-8") if marca.exists() else None
    try:
        marca.unlink(missing_ok=True)
        r = _bash(DEPLOY / "desplegar.sh", entorno={**entorno, "KDS_CI_COMMIT": ""})
        assert r.returncode == 1
        assert "no se ha podido saber" in r.stdout
        assert "KDS_SIN_CI=1" in r.stdout, "tiene que decir la salida de emergencia"
    finally:
        if previo is not None:
            marca.write_text(previo, encoding="utf-8")
