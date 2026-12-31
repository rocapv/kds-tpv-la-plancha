"""Actualización firmada y con vuelta atrás (mejora 14): `deploy/raspa/actualizar.sh`.

Este guion es el que más miedo da del proyecto: cada cinco minutos, sin que nadie mire, se baja
código y lo ejecuta en el equipo del bar. Las dos cosas que se prueban aquí son justo las dos que
no se pueden comprobar «a ojo» el día que hagan falta:

  1. que **lo que no viene firmado no se aplica** (y que con `KDS_FIRMA=avisar` sí, avisando), y
  2. que si después de actualizar **el servicio no levanta o `/api/salud` no contesta**, se vuelve
     sola a la versión de antes.

Cómo se prueba sin tocar nada de verdad: se monta un repositorio de mentira (origen pelado +
publicador + «bar»), se firma con una clave ed25519 de usar y tirar, y se le pasan al guion sus
variables para que `systemctl` sea un guion de dos líneas que apunta lo que le mandan y
`/api/salud` sea una URL que no contesta. **Nunca se ejecuta contra `~/kds_tpv` ni se toca
`kds-tpv.service`**: aquí no hay ni un `sudo`.

El commit de prueba toca un fichero de `docs/`, no `backend/`, a propósito: así el guion no
intenta correr pytest dentro del repositorio de mentira (no hay venv) y la vuelta atrás que se
mide es la del arranque, que es la que añade la mejora 14, y no la de las pruebas, que ya existía.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAMA = "ASIR-KDS-TPV"


def _guion() -> Path | None:
    """El `actualizar.sh` de verdad, subiendo desde esta prueba.

    En la carpeta donde corren las pruebas (`deploy/pruebas_en_raspa.sh` copia solo `backend` y
    `frontend`) no está, y entonces estas pruebas se saltan: lo dicen en voz alta en vez de dar
    un falso verde. Para correrlas, el árbol entero tiene que estar donde corre pytest.
    """
    for padre in Path(__file__).resolve().parents:
        f = padre / "deploy/raspa/actualizar.sh"
        if f.is_file():
            return f
    return None


GUION = _guion()
pytestmark = [
    pytest.mark.skipif(GUION is None,
                       reason="deploy/raspa/actualizar.sh no está en el árbol copiado a pruebas"),
    pytest.mark.skipif(os.name != "posix", reason="el guion es de bash"),
    pytest.mark.skipif(not shutil.which("git") or not shutil.which("ssh-keygen")
                       or not shutil.which("curl"),
                       reason="hacen falta git, ssh-keygen y curl"),
]


def correr(orden, cwd, entorno=None):
    return subprocess.run(orden, cwd=str(cwd), capture_output=True, text=True,
                          env={**os.environ, **(entorno or {})})


def git(cwd, *args, entorno=None):
    r = correr(["git", *args], cwd, entorno)
    assert r.returncode == 0, f"git {' '.join(args)} → {r.stderr}"
    return r.stdout.strip()


@pytest.fixture
def bar(tmp_path):
    """Un «bar» de mentira: origen pelado, publicador que firma y la copia que se actualiza.

    Devuelve un objeto con lo que hace falta para empujar commits y ejecutar el guion.
    """
    # Clave de firma de usar y tirar y su lista de firmantes (solo la pública, como en el bar).
    clave = tmp_path / "clave"
    assert correr(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "publica-kds",
                   "-f", str(clave)], tmp_path).returncode == 0
    firmantes = tmp_path / "firmantes"
    # Ojo con el formato de `allowed_signers`: el primer campo es UN identificador, sin espacios
    # (si lleva un espacio, ssh-keygen contesta «invalid key» y la firma buena se da por mala).
    firmantes.write_text(f'publica-kds namespaces="git" {(clave.with_suffix(".pub")).read_text()}',
                         encoding="utf-8")

    # git aislado del de la máquina: ni configuración global ni del sistema.
    entorno_git = {"HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_NAME": "Prueba", "GIT_AUTHOR_EMAIL": "prueba@local",
                   "GIT_COMMITTER_NAME": "Prueba", "GIT_COMMITTER_EMAIL": "prueba@local"}

    origen = tmp_path / "origen.git"
    git(tmp_path, "init", "-q", "--bare", "-b", RAMA, str(origen), entorno=entorno_git)
    pub = tmp_path / "publicador"
    git(tmp_path, "clone", "-q", str(origen), str(pub), entorno=entorno_git)
    # Clonar un repositorio vacío deja el HEAD donde diga el remoto; se fija a mano para no
    # depender de la versión de git que haya en la máquina.
    git(pub, "symbolic-ref", "HEAD", f"refs/heads/{RAMA}", entorno=entorno_git)
    git(pub, "config", "gpg.format", "ssh", entorno=entorno_git)
    git(pub, "config", "user.signingkey", str(clave.with_suffix(".pub")), entorno=entorno_git)
    git(pub, "config", "user.email", "prueba@local", entorno=entorno_git)
    git(pub, "config", "user.name", "Prueba", entorno=entorno_git)

    # El contenido mínimo: el guion que se prueba, el `entorno.sh` de verdad —de donde saca las
    # rutas y el nombre de la unidad— y un publicar.sh de mentira que solo apunta que lo han
    # llamado (el de verdad copia el frontal a /var/www y aquí no se toca nada).
    (pub / "deploy/raspa").mkdir(parents=True)
    shutil.copy(GUION, pub / "deploy/raspa/actualizar.sh")
    entorno = GUION.parent.parent / "entorno.sh"
    if not entorno.is_file():
        pytest.skip("falta deploy/entorno.sh, de donde el guion saca rutas y nombres")
    shutil.copy(entorno, pub / "deploy/entorno.sh")
    (pub / "deploy/raspa/publicar.sh").write_text(
        '#!/usr/bin/env bash\necho "publicar $*" >> "${REGISTRO:?}"\n', encoding="utf-8")
    (pub / "docs").mkdir()
    (pub / "docs/nota.txt").write_text("version 1\n", encoding="utf-8")
    git(pub, "add", "-A", entorno=entorno_git)
    git(pub, "commit", "-q", "-S", "-m", "v1", entorno=entorno_git)
    git(pub, "push", "-q", "origin", RAMA, entorno=entorno_git)

    copia = tmp_path / "bar"
    git(tmp_path, "clone", "-q", "-b", RAMA, str(origen), str(copia), entorno=entorno_git)

    # systemctl de mentira: apunta lo que le mandan y contesta lo que diga ESTADO_IS_ACTIVE.
    stub = tmp_path / "systemctl-falso"
    stub.write_text('#!/bin/sh\necho "$*" >> "${REGISTRO:?}"\n'
                    'if [ "$1" = "is-active" ]; then exit "${ESTADO_IS_ACTIVE:-0}"; fi\nexit 0\n',
                    encoding="utf-8")
    stub.chmod(0o755)
    registro = tmp_path / "registro.txt"
    registro.write_text("", encoding="utf-8")
    # Un /api/salud que contesta: un fichero. curl sabe leer file://, así que el camino feliz se
    # puede probar sin levantar ningún servidor ni abrir ningún puerto.
    salud_ok = tmp_path / "salud.json"
    salud_ok.write_text('{"ok":true}', encoding="utf-8")

    class Bar:
        ruta = copia
        publicador = pub
        env_git = entorno_git
        lista_firmantes = firmantes
        bitacora = registro
        SALUD_OK = f"file://{salud_ok}"
        SALUD_MUERTA = "http://127.0.0.1:1/api/salud"       # nadie escucha en el puerto 1

        def publica(self, texto, firmado=True, fichero="docs/nota.txt"):
            (pub / fichero).write_text(texto, encoding="utf-8")
            git(pub, "add", "-A", entorno=entorno_git)
            git(pub, "commit", "-q", "-S" if firmado else "--no-gpg-sign", "-m", texto.strip(),
                entorno=entorno_git)
            git(pub, "push", "-q", "origin", RAMA, entorno=entorno_git)
            return git(pub, "rev-parse", "HEAD", entorno=entorno_git)

        def actualiza(self, *args, salud=None, is_active=0, firma=None, firmantes_puestos=True,
                      servicio="kds-prueba", extra=None):
            entorno = {**entorno_git,
                       "REGISTRO": str(registro),
                       "ESTADO_IS_ACTIVE": str(is_active),
                       "KDS_RAMA": RAMA,
                       "KDS_SYSTEMCTL": str(stub),
                       "KDS_SALUD_URL": salud or self.SALUD_MUERTA,
                       "KDS_SALUD_INTENTOS": "1",
                       "KDS_SALUD_ESPERA": "0"}
            if servicio:
                entorno["KDS_SERVICIO"] = servicio
            entorno["KDS_FIRMANTES"] = str(firmantes) if firmantes_puestos else str(tmp_path / "no-existe")
            if firma:
                entorno["KDS_FIRMA"] = firma
            entorno.update(extra or {})
            return correr(["bash", "deploy/raspa/actualizar.sh", *args], copia, entorno)

        def en_que_commit_esta(self):
            return git(copia, "rev-parse", "HEAD", entorno=entorno_git)

        def lo_apuntado(self):
            return registro.read_text(encoding="utf-8")

    return Bar()


# ─────────────── La firma ───────────────
def test_un_commit_sin_firmar_no_se_aplica(bar):
    antes = bar.en_que_commit_esta()
    bar.publica("version 2 sin firmar\n", firmado=False)
    r = bar.actualiza()
    assert r.returncode != 0
    assert "NO viene firmado" in r.stderr
    assert bar.en_que_commit_esta() == antes, "se ha aplicado código sin firma"
    assert (bar.ruta / "docs/nota.txt").read_text() == "version 1\n"
    # Y no se ha tocado el servicio: si no se aplica nada, no hay nada que reiniciar.
    assert "restart" not in bar.lo_apuntado()


def test_sin_lista_de_firmantes_no_se_aplica_nada(bar):
    antes = bar.en_que_commit_esta()
    bar.publica("version 2 firmada\n")
    r = bar.actualiza(firmantes_puestos=False)
    assert r.returncode != 0
    assert "no hay lista de firmantes" in r.stderr
    assert bar.en_que_commit_esta() == antes


def test_un_commit_firmado_pasa_la_comprobacion(bar):
    bar.publica("version 2 firmada\n")
    r = bar.actualiza("--firma")
    assert r.returncode == 0, r.stderr
    assert "firma correcta" in r.stdout
    # `--firma` solo mira: no puede haber aplicado nada.
    assert (bar.ruta / "docs/nota.txt").read_text() == "version 1\n"


def test_avisar_deja_pasar_lo_no_firmado_pero_lo_deja_escrito(bar):
    """La temporada de transición: entra, pero queda dicho en el registro del bar."""
    nuevo = bar.publica("version 2 sin firmar\n", firmado=False)
    r = bar.actualiza(firma="avisar", salud=bar.SALUD_OK)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "KDS_FIRMA=avisar" in r.stderr
    assert bar.en_que_commit_esta() == nuevo
    assert "ACTUALIZADO" in r.stdout


# ─────────────── La vuelta atrás ───────────────
def test_si_la_api_no_contesta_vuelve_a_la_version_de_antes(bar):
    antes = bar.en_que_commit_esta()
    nuevo = bar.publica("version 2 firmada\n")
    assert nuevo != antes

    r = bar.actualiza(is_active=0)                    # systemd dice que vive, pero no contesta

    assert r.returncode != 0
    assert "la API no responde" in r.stderr
    assert "deshaciendo" in r.stderr
    assert bar.en_que_commit_esta() == antes, "se ha quedado con la versión que no contesta"
    assert (bar.ruta / "docs/nota.txt").read_text() == "version 1\n"
    # La vuelta atrás tiene que devolver también lo que está sirviendo: frontal y servicio.
    apuntado = bar.lo_apuntado()
    assert "publicar" in apuntado
    assert "restart kds-prueba" in apuntado
    # Y avisa de que la versión de antes tampoco contesta, porque en esta prueba no contesta nadie.
    assert "TAMPOCO contesta" in r.stderr


def test_si_el_servicio_no_levanta_vuelve_a_la_version_de_antes(bar):
    """La avería que las pruebas no cazan: arranca systemd y la unidad se queda muerta."""
    antes = bar.en_que_commit_esta()
    bar.publica("version 2 firmada\n")

    r = bar.actualiza(is_active=3, salud=bar.SALUD_OK)   # contestaría, pero la unidad no está viva

    assert r.returncode != 0
    assert "no levanta" in r.stderr
    assert bar.en_que_commit_esta() == antes
    assert "restart kds-prueba" in bar.lo_apuntado()


def test_un_despliegue_sano_se_queda(bar):
    """El control de la prueba anterior: con las mismas piezas pero sanas, NO se deshace."""
    nuevo = bar.publica("version 2 firmada\n")
    r = bar.actualiza(is_active=0, salud=bar.SALUD_OK)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "ACTUALIZADO" in r.stdout
    assert "deshaciendo" not in r.stderr
    assert bar.en_que_commit_esta() == nuevo
    assert (bar.ruta / "docs/nota.txt").read_text() == "version 2 firmada\n"


def test_la_unidad_que_se_reinicia_sale_de_entorno_sh(bar):
    """En una máquina con dos instalaciones, actualizar una NO puede reiniciar la otra.

    El nombre de la unidad no está escrito a mano en el guion: sale del `KDS_PREFIJO` de
    `deploy/entorno.sh`. Con prefijo «otrobar» se reinicia `otrobar-tpv` y nadie más.
    """
    antes = bar.en_que_commit_esta()
    bar.publica("version 2 firmada\n")

    r = bar.actualiza(servicio=None, extra={"KDS_PREFIJO": "otrobar"},
                      salud=bar.SALUD_OK, is_active=3)

    assert "otrobar-tpv no levanta" in r.stderr
    apuntado = bar.lo_apuntado()
    assert "restart otrobar-tpv" in apuntado
    assert "kds-tpv" not in apuntado, "ha tocado la unidad de otra instalación"
    assert bar.en_que_commit_esta() == antes


def test_no_se_pisa_trabajo_sin_commitear(bar):
    """Lo de siempre, que sigue valiendo: con el árbol sucio no se toca nada (ni se verifica)."""
    antes = bar.en_que_commit_esta()
    bar.publica("version 2 firmada\n")
    (bar.ruta / "docs/nota.txt").write_text("alguien estaba escribiendo aquí\n", encoding="utf-8")
    r = bar.actualiza()
    assert r.returncode != 0
    assert "sin commitear" in r.stderr
    assert bar.en_que_commit_esta() == antes
    assert (bar.ruta / "docs/nota.txt").read_text() == "alguien estaba escribiendo aquí\n"
