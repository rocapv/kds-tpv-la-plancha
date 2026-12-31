"""Panel del parque (mejora 13): `/api/parque`.

Lo que de verdad hay que probar aquí no es que el JSON tenga las claves, sino que **el panel
cace lo que tiene que cazar**: que no haya copia, que la copia sea vieja, que las copias no se
cifren y que la clave privada se haya quedado en el equipo. Un panel de estado que siempre dice
«todo bien» es peor que no tener panel, porque además tranquiliza.

El directorio de copias se apunta a un `tmp_path` con `KDS_COPIAS`, la misma variable que usa
`deploy/copia.sh`: así se pueden fabricar las cuatro situaciones sin tocar las copias de nadie.
"""
import os
import time
from pathlib import Path

import pytest


def _clave(datos, clave):
    """El aviso con esa clave, o None. Lo que compararía un panel central es justo esto."""
    return next((a for a in datos["avisos"] if a["clave"] == clave), None)


@pytest.fixture
def copias_falsas(tmp_path, monkeypatch):
    """Un directorio de copias de mentira, vacío, en vez del del equipo."""
    monkeypatch.setenv("KDS_COPIAS", str(tmp_path))
    monkeypatch.delenv("KDS_COPIA_CLAVES", raising=False)
    monkeypatch.delenv("KDS_COPIA_PUBLICA", raising=False)
    monkeypatch.delenv("KDS_COPIA_FUERA", raising=False)
    (tmp_path / "completas").mkdir()
    (tmp_path / "incrementales").mkdir()
    return tmp_path


def _completa(directorio: Path, nombre="kds_tpv-20261231-0400.sql.gz.cms", antiguedad_horas=1.0):
    f = directorio / "completas" / nombre
    f.write_bytes(b"volcado de mentira")
    cuando = time.time() - antiguedad_horas * 3600
    os.utime(f, (cuando, cuando))
    return f


# ─────────────── Quién puede mirar ───────────────
def test_el_panel_es_del_encargado(cliente, camarero):
    assert cliente.get("/api/parque").status_code == 401
    assert cliente.get("/api/parque", headers=camarero).status_code == 403


def test_la_pantalla_del_parque_se_sirve(cliente):
    """La vista existe y pide sus datos a `/api/parque`: sin esto, el endpoint no lo mira nadie."""
    r = cliente.get("/parque.html")
    assert r.status_code == 200
    assert "/api/parque" in r.text or "api('/parque')" in r.text


# ─────────────── La fotografía ───────────────
def test_el_panel_resume_version_copia_arqueo_disco_y_salud(cliente, encargado, copias_falsas):
    _completa(copias_falsas)
    d = cliente.get("/api/parque", headers=encargado).json()

    # Las cinco cosas que pide la mejora, más el equipo: un panel central necesita saber de quién
    # es cada fila sin mirar la URL por la que preguntó.
    for clave in ("version", "copias", "arqueo", "discos", "salud", "bd", "equipo", "mirado_en"):
        assert clave in d, clave
    assert d["salud"] in ("ok", "aviso", "mal")
    assert d["equipo"]

    # Versión: en la copia de pruebas no hay repositorio, así que el commit puede venir vacío;
    # lo que no puede faltar nunca es desde cuándo es el código que está sirviendo.
    v = d["version"]
    assert set(("commit", "rama", "limpio", "codigo_tocado_en")) <= set(v)
    assert v["codigo_tocado_en"], "sin commit ni fecha del código, la versión no dice nada"
    assert v["commit"] is None or len(v["commit"]) == 40

    # Disco: al menos el del código, con el hueco en bytes y en porcentaje.
    assert d["discos"], "el panel tiene que decir cuánto disco queda"
    disco = d["discos"][0]
    assert disco["libre_bytes"] > 0 and 0 <= disco["libre_pct"] <= 100
    assert disco["libre_bytes"] <= disco["total_bytes"]

    # Base de datos: contesta, y se dice cuánto ha tardado.
    assert d["bd"]["ok"] is True and d["bd"]["ms"] >= 0

    # Arqueo: puede no haber ninguno cerrado todavía, pero la clave va siempre.
    assert "ultimo_cerrado" in d["arqueo"] and "dias_desde_el_cierre" in d["arqueo"]


def test_el_panel_ve_la_ultima_copia_con_su_tamano_y_si_esta_cifrada(cliente, encargado, copias_falsas):
    _completa(copias_falsas, antiguedad_horas=2.0)
    c = cliente.get("/api/parque", headers=encargado).json()["copias"]
    assert c["ultima_completa"]["fichero"].endswith(".sql.gz.cms")
    assert c["ultima_completa"]["cifrada"] is True
    assert c["ultima_completa"]["tamano_bytes"] == len(b"volcado de mentira")
    assert 1.5 <= c["ultima_completa"]["horas"] <= 2.5
    assert c["cuantas_completas"] == 1
    assert c["directorio"] == str(copias_falsas)


# ─────────────── Lo que tiene que cazar ───────────────
def test_sin_ninguna_copia_el_panel_lo_da_por_grave(cliente, encargado, copias_falsas):
    d = cliente.get("/api/parque", headers=encargado).json()
    aviso = _clave(d, "sin_copia")
    assert aviso and aviso["gravedad"] == "mal"
    assert d["salud"] == "mal"
    # Y el primero de la lista es uno grave: quien mira de reojo tiene que ver lo peor arriba.
    assert d["avisos"][0]["gravedad"] == "mal"


def test_una_copia_vieja_pasa_de_aviso_a_grave_segun_los_dias(cliente, encargado, copias_falsas,
                                                              monkeypatch):
    # Todo lo demás en su sitio (cifrado puesto y destino fuera), para que lo único que pueda
    # encender el panel sea la edad de la copia.
    (copias_falsas / "claves").mkdir()
    (copias_falsas / "claves/publica.pem").write_text("-----BEGIN CERTIFICATE-----")
    monkeypatch.setenv("KDS_COPIA_FUERA", "copias@otro-sitio:/copias/bar1")

    # 60 h: por encima del umbral de fábrica (48) pero menos de una semana → aviso
    _completa(copias_falsas, antiguedad_horas=60)
    d = cliente.get("/api/parque", headers=encargado).json()
    assert _clave(d, "copia_vieja")["gravedad"] == "aviso"
    assert d["salud"] == "aviso"

    # Diez días sin copia ya no es un aviso, es que no hay copias.
    for f in (copias_falsas / "completas").iterdir():
        f.unlink()
    _completa(copias_falsas, antiguedad_horas=240)
    d = cliente.get("/api/parque", headers=encargado).json()
    assert _clave(d, "copia_vieja")["gravedad"] == "mal"
    assert d["salud"] == "mal"


def test_el_umbral_de_la_copia_se_puede_aflojar_desde_ajustes(cliente, encargado, copias_falsas):
    """El bar que abre tres días por semana no tiene por qué estar siempre en rojo."""
    _completa(copias_falsas, antiguedad_horas=60)
    assert _clave(cliente.get("/api/parque", headers=encargado).json(), "copia_vieja")
    try:
        cliente.put("/api/ajustes/parque_copia_max_horas", headers=encargado, json={"valor": "168"})
        d = cliente.get("/api/parque", headers=encargado).json()
        assert _clave(d, "copia_vieja") is None
        assert d["umbrales"]["copia_max_horas"] == 168
    finally:
        cliente.put("/api/ajustes/parque_copia_max_horas", headers=encargado, json={"valor": "48"})


def test_un_umbral_escrito_a_mano_con_letras_no_tumba_el_panel(cliente, encargado, copias_falsas):
    _completa(copias_falsas)
    try:
        cliente.put("/api/ajustes/parque_disco_min_pct", headers=encargado, json={"valor": "mucho"})
        d = cliente.get("/api/parque", headers=encargado).json()
        assert d["umbrales"]["disco_min_pct"] == 10          # el de fábrica
    finally:
        cliente.put("/api/ajustes/parque_disco_min_pct", headers=encargado, json={"valor": "10"})


def test_copias_sin_cifrar_y_clave_privada_en_el_equipo(cliente, encargado, copias_falsas):
    """Las dos maneras de que el cifrado de las copias sea puro decorado."""
    _completa(copias_falsas)
    d = cliente.get("/api/parque", headers=encargado).json()
    assert d["copias"]["cifradas"] is False
    assert _clave(d, "copia_en_claro")["gravedad"] == "mal"

    claves = copias_falsas / "claves"
    claves.mkdir()
    (claves / "publica.pem").write_text("-----BEGIN CERTIFICATE-----")
    d = cliente.get("/api/parque", headers=encargado).json()
    assert d["copias"]["cifradas"] is True
    assert _clave(d, "copia_en_claro") is None
    assert _clave(d, "privada_aqui") is None

    # Y lo que de verdad importa: la privada no se queda al lado de lo que descifra.
    (claves / "privada.pem").write_text("-----BEGIN PRIVATE KEY-----")
    d = cliente.get("/api/parque", headers=encargado).json()
    assert d["copias"]["privada_aqui"] is True
    assert _clave(d, "privada_aqui")["gravedad"] == "mal"
    assert d["salud"] == "mal"


def test_una_copia_que_no_sale_del_equipo_es_un_aviso(cliente, encargado, copias_falsas, monkeypatch):
    _completa(copias_falsas)
    assert _clave(cliente.get("/api/parque", headers=encargado).json(), "copia_dentro")
    monkeypatch.setenv("KDS_COPIA_FUERA", "copias@otro-sitio:/copias/bar1")
    d = cliente.get("/api/parque", headers=encargado).json()
    assert _clave(d, "copia_dentro") is None
    assert d["copias"]["destino_fuera"] == "copias@otro-sitio:/copias/bar1"


def test_el_panel_lee_el_ultimo_envio_del_registro_de_copias(cliente, encargado, copias_falsas):
    _completa(copias_falsas)
    (copias_falsas / "copias.log").write_text(
        "2026-12-30 04:00:01 completa CIFRADA x\n"
        "2026-12-30 04:00:09 enviado a copias@otro:/copias\n"
        "2026-12-31 04:00:11 enviado a copias@otro:/copias\n", encoding="utf-8")
    c = cliente.get("/api/parque", headers=encargado).json()["copias"]
    assert c["ultimo_envio"].startswith("2026-12-31"), "tiene que ser el último, no el primero"
