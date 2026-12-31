"""Migraciones con versión en la base (41_esquema_version.sql, mejora 19).

Se prueba lo que el encargo pide y en los dos escenarios que importan: **una base vacía** y **una
base ya migrada**, que es el caso de verdad —el local está en la 27 y el repositorio en la 41, así
que al actualizar se aplican catorce de golpe—.

Cada prueba trabaja sobre su propia base desechable, creada y destruida aquí. No se toca
`kds_tpv_test`: el montaje de la suite la levanta aplicando TODOS los ficheros, que es justo el
escenario que estas pruebas no pueden usar, porque esconde los dos problemas que vienen a medir
(que una migración no se pueda reaplicar, y que una ya aplicada haya cambiado).

OJO con el nombre de las bases: en Raspa el usuario solo tiene permisos sobre `kds_tpv_test` y
`kds_tpv_test_%`, así que cualquier otro nombre falla con error de permisos y no con error de
prueba.
"""
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

falta_mariadb = pytest.mark.skipif(shutil.which("mariadb") is None,
                                   reason="hace falta el cliente mariadb")


def _migraciones():
    from app import migraciones
    return migraciones


@pytest.fixture
def base():
    """Una base desechable, con su cliente. Se destruye al terminar, pase lo que pase."""
    m = _migraciones()
    nombre = f"kds_tpv_test_mig{uuid.uuid4().hex[:8]}"
    cli = m.Cliente(nombre)
    sin_base = m.Cliente("")
    sin_base.ejecuta(f"CREATE DATABASE `{nombre}` CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci")
    try:
        yield cli
    finally:
        sin_base.ejecuta(f"DROP DATABASE IF EXISTS `{nombre}`")


# ─────────────── El orden, que nace sucio ───────────────
def test_el_orden_sale_del_nombre_y_no_solo_del_numero():
    """**El número 11 está duplicado** —`11_carta_completa.sql` y `11_cliente.sql`, las dos aplicadas
    el 22/09/2026— así que la serie nace sucia y hay que convivir con ello sin renumerar el pasado.

    Ordenar solo por número dejaría esos dos al azar del sistema de ficheros, y un orden que depende
    de la máquina es justo lo que no se quiere en un aplicador de migraciones.
    """
    m = _migraciones()
    nombres = [f.name for f in m.ficheros(RAIZ)]
    assert nombres == sorted(nombres, key=lambda n: (int(n[:2]), n))
    once = [n for n in nombres if n.startswith("11_")]
    assert len(once) == 2, f"el 11 duplicado es parte del paisaje: {once}"
    assert once == ["11_carta_completa.sql", "11_cliente.sql"], "y en un orden estable"
    # Y el 9 va antes que el 10, que es lo que rompe un orden alfabético a secas.
    assert nombres.index("09_estaciones.sql") < nombres.index("10_escalafones.sql")


def test_las_dos_que_no_se_aplican_solas_estan_fuera():
    """`01_schema.sql` empieza con `DROP TABLE`: aplicarlo en un local en marcha es borrar el
    servicio del día."""
    m = _migraciones()
    assert m.A_MANO == ("01_schema.sql", "02_seed.sql")
    assert "DROP TABLE" in (RAIZ / "sql" / "01_schema.sql").read_text(encoding="utf-8").upper()


# ─────────────── Sobre una base vacía ───────────────
@falta_mariadb
def test_sobre_una_base_vacia_lo_aplica_todo_en_orden(base):
    m = _migraciones()
    d = m.aplicar(RAIZ, base, instalar=True)
    assert d["fallo"] is None, d["fallo"]
    assert not d["pendientes"], f"queda algo sin aplicar: {d['pendientes']}"
    assert not d["cambiadas"] and not d["huerfanas"]
    # Y la base tiene lo que tiene que tener: las tablas de las últimas migraciones.
    tablas = {f[0] for f in base.consulta("SHOW TABLES")}
    for tabla in ("pedidos", "lineas_pedido", "auditoria", "modificador_grupos",
                  "kds_dispositivos", "esquema_version"):
        assert tabla in tablas, f"falta {tabla}"


@falta_mariadb
def test_no_repite_lo_que_ya_esta_puesto(base):
    """«Sabe qué falta y lo aplica sin repetir», que es el encargo. La segunda pasada no toca nada."""
    m = _migraciones()
    primera = m.aplicar(RAIZ, base, instalar=True)
    assert primera["aplicadas"], "la primera vez tiene que aplicar algo"
    segunda = m.aplicar(RAIZ, base)
    assert segunda["aplicadas"] == [], f"ha vuelto a aplicar: {segunda['aplicadas']}"
    assert segunda["fallo"] is None


# ─────────────── Sobre una base ya migrada: el caso de verdad ───────────────
@falta_mariadb
def test_sobre_una_base_ya_migrada_aplica_solo_el_salto(base):
    """El caso del local: está en la 27 y el repositorio en la 41, así que al actualizar se aplican
    catorce de golpe. Esto reproduce ese salto exacto.
    """
    m = _migraciones()
    # Se monta una base «como la del bar»: todo hasta la 27 aplicado, y apuntado en la tabla VIEJA,
    # que es lo que hay allí de verdad.
    base.ejecuta_fichero(RAIZ / "sql" / "01_schema.sql")
    base.ejecuta_fichero(RAIZ / "sql" / "02_seed.sql")
    base.ejecuta("""CREATE TABLE IF NOT EXISTS migraciones (
        fichero VARCHAR(120) NOT NULL PRIMARY KEY,
        aplicada TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB""")
    hasta_la_27 = [f for f in m.ficheros(RAIZ)
                   if f.name not in m.A_MANO and int(f.name[:2]) <= 27]
    for f in hasta_la_27:
        base.ejecuta_fichero(f)
        base.ejecuta(f"INSERT IGNORE INTO migraciones (fichero) VALUES ('{f.name}')")

    # Y ahora el salto.
    d = m.aplicar(RAIZ, base)
    assert d["fallo"] is None, d["fallo"]
    assert not d["pendientes"]
    assert len(d["aplicadas"]) >= 13, f"el salto tenía que ser grande: {d['aplicadas']}"
    assert all(int(n[:2]) > 27 for n in d["aplicadas"]), \
        f"no se puede reaplicar nada de lo que ya estaba: {d['aplicadas']}"

    # La cuenta vieja se importa, no se pierde: es el único registro de cuándo se aplicó cada cosa.
    puestas = m.aplicadas(base)
    assert "27_factura_a_peticion.sql" in puestas
    assert puestas["27_factura_a_peticion.sql"] is None, \
        "lo importado va con huella NULL: aplicado antes de que hubiera huellas"
    assert puestas["41_esquema_version.sql"], "lo aplicado ahora sí lleva huella"


@falta_mariadb
def test_todas_las_migraciones_se_pueden_aplicar_dos_veces(base):
    """Una migración que no se puede reaplicar es una mina para cualquier recuperación de copia o
    cualquier reintento, y había una: `22_pedido_cliente.sql` fallaba con «Duplicate CHECK
    constraint name». No lo cazaba nadie porque el aplicador nunca repite y el montaje de la suite
    levanta la base de cero.
    """
    m = _migraciones()
    base.ejecuta_fichero(RAIZ / "sql" / "01_schema.sql")
    base.ejecuta_fichero(RAIZ / "sql" / "02_seed.sql")
    rotas = []
    for f in m.ficheros(RAIZ):
        if f.name in m.A_MANO:
            continue
        try:
            base.ejecuta_fichero(f)
            base.ejecuta_fichero(f)          # la segunda vez es la que importa
        except RuntimeError as e:
            rotas.append(f"{f.name}: {e}")
    assert not rotas, "migraciones que no se pueden aplicar dos veces:\n" + "\n".join(rotas)


# ─────────────── Lo que le faltaba al aplicador viejo ───────────────
@falta_mariadb
def test_avisa_de_una_migracion_aplicada_cuyo_fichero_ha_cambiado(base, tmp_path):
    """Lo que de verdad añade esta mejora, y lo que más falta ha hecho aquí: **dos veces en un mismo
    día se editó una migración ya commiteada**, y las dos veces hubo que ir a comprobar a mano
    contra la máquina viva si estaba aplicada. Ahora lo contesta la base.

    No se reaplica —muchas no son idempotentes y reaplicar a ciegas es peor— pero se avisa, que es
    lo contrario de lo que pasaba antes.
    """
    m = _migraciones()
    copia = tmp_path / "sql"
    copia.mkdir()
    for f in m.ficheros(RAIZ):
        shutil.copy(f, copia / f.name)
    for n in m.A_MANO:
        shutil.copy(RAIZ / "sql" / n, copia / n)

    d = m.aplicar(tmp_path, base, instalar=True)
    assert d["fallo"] is None and not d["cambiadas"]

    # Se le añade un comentario a una ya aplicada: el SQL no cambia, pero el fichero sí.
    tocada = copia / "39_alertas.sql"
    tocada.write_text(tocada.read_text(encoding="utf-8") + "\n-- un comentario de más\n",
                      encoding="utf-8")
    despues = m.estado(tmp_path, base)
    assert despues["cambiadas"] == ["39_alertas.sql"], despues
    assert not despues["pendientes"], "cambiada no es lo mismo que pendiente"

    # Y no se reaplica por su cuenta.
    otra = m.aplicar(tmp_path, base)
    assert otra["aplicadas"] == []


@falta_mariadb
def test_una_que_falla_para_el_aplicador_y_deja_lo_anterior_apuntado(base, tmp_path):
    """Si la novena falla, las ocho anteriores quedan apuntadas y el reintento sigue por donde se
    quedó. Seguir adelante dejaría la base a medias sin decirlo, que es como se pierde una tarde
    buscando por qué falta una columna."""
    m = _migraciones()
    copia = tmp_path / "sql"
    copia.mkdir()
    for n in m.A_MANO:
        shutil.copy(RAIZ / "sql" / n, copia / n)
    for f in m.ficheros(RAIZ):
        shutil.copy(f, copia / f.name)
    (copia / "98_rota.sql").write_text("ESTO NO ES SQL;\n", encoding="utf-8")
    (copia / "99_despues.sql").write_text(
        "CREATE TABLE IF NOT EXISTS no_deberia_existir (id INT PRIMARY KEY);\n", encoding="utf-8")

    d = m.aplicar(tmp_path, base, instalar=True)
    assert d["fallo"] and "98_rota.sql" in d["fallo"], d["fallo"]
    assert "39_alertas.sql" in d["aplicadas"], "lo anterior a la rota sí se aplica"
    assert "99_despues.sql" not in d["aplicadas"], "y lo posterior NO"
    tablas = {f[0] for f in base.consulta("SHOW TABLES")}
    assert "no_deberia_existir" not in tablas
    # El reintento sigue por donde se quedó, no desde el principio.
    assert d["pendientes"] == ["98_rota.sql", "99_despues.sql"]


@falta_mariadb
def test_el_que_mira_no_toca_nada(base):
    """`--mirar` tiene que poder usarse en un local en marcha sin miedo."""
    m = _migraciones()
    m.aplicar(RAIZ, base, instalar=True)
    antes = m.aplicadas(base)
    d = m.estado(RAIZ, base)
    assert d["pendientes"] == [] and m.aplicadas(base) == antes


@falta_mariadb
def test_detecta_una_apuntada_que_ya_no_esta_en_el_repositorio(base):
    """Casi siempre significa un fichero renombrado, y entonces el renombrado se va a aplicar otra
    vez con otro nombre. Conviene verlo antes de que pase, no después."""
    m = _migraciones()
    m.aplicar(RAIZ, base, instalar=True)
    base.ejecuta("INSERT IGNORE INTO esquema_version (fichero, huella) "
                 "VALUES ('77_que_ya_no_esta.sql', 'x')")
    assert m.estado(RAIZ, base)["huerfanas"] == ["77_que_ya_no_esta.sql"]
