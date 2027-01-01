"""Migraciones con versión en la base (41_esquema_version.sql, mejora 19).

Se prueba lo que el encargo pide y en los dos escenarios que importan: **una base vacía** y **una
base ya migrada**, que era el caso de verdad: el local estaba en la 27 con la cuenta en la tabla
VIEJA, y al actualizar se aplicaban catorce de golpe.

Ese salto YA SE DIO: el 01/01/2027 se remató el despliegue del bar y su base pasó a tener las 40
apuntadas en `esquema_version`. El escenario se queda aquí de todas formas, y no por nostalgia: es
el único sitio donde se comprueba que una base con la tabla vieja se importa, se sella y no se
reaplica. Lo que cambia con el tiempo es cuántos ficheros tiene el salto —al añadirse la 42 son
quince—, no lo que la prueba vigila.

Cada prueba trabaja sobre su propia base desechable, creada y destruida aquí. No se toca
`kds_tpv_test`: el montaje de la suite la levanta aplicando TODOS los ficheros, que es justo el
escenario que estas pruebas no pueden usar, porque esconde los dos problemas que vienen a medir
(que una migración no se pueda reaplicar, y que una ya aplicada haya cambiado).

OJO con el nombre de las bases: en Raspa el usuario solo tiene permisos sobre `kds_tpv_test` y
`kds_tpv_test_%`, así que cualquier otro nombre falla con error de permisos y no con error de
prueba.
"""
import shutil
import uuid
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]

# AQUÍ NO HAY NINGÚN `skipif` POR EL CLIENTE DE MARIADB, y es a propósito. Había uno
# (`falta_mariadb`) en ocho de las pruebas de este fichero, y **no podía dispararse nunca**: la fixture
# de sesión de `conftest.py` monta la base con ese mismo cliente, así que si faltara se llevaría por
# delante la suite entera antes de llegar a esta línea. Un skip que no protege de nada es peor que
# ninguno: parece que cubre un caso, y lo que hace es dejar la puerta abierta a que un día todo esto
# se salte en silencio y el verde no signifique nada. Es el patrón que este proyecto tiene prohibido.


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


def test_no_repite_lo_que_ya_esta_puesto(base):
    """«Sabe qué falta y lo aplica sin repetir», que es el encargo. La segunda pasada no toca nada."""
    m = _migraciones()
    primera = m.aplicar(RAIZ, base, instalar=True)
    assert primera["aplicadas"], "la primera vez tiene que aplicar algo"
    segunda = m.aplicar(RAIZ, base)
    assert segunda["aplicadas"] == [], f"ha vuelto a aplicar: {segunda['aplicadas']}"
    assert segunda["fallo"] is None


# ─────────────── Sobre una base ya migrada: el caso de verdad ───────────────
def test_sobre_una_base_ya_migrada_aplica_solo_el_salto(base):
    """El salto que dio el local: estaba en la 27, con la cuenta en la tabla vieja, y el
    repositorio por delante. Esto lo reproduce exacto.

    El bar ya está al día desde el 01/01/2027 (40 apuntadas en `esquema_version`), así que esto
    vigila el mecanismo, no una situación pendiente: que lo de la tabla vieja se importe y se
    selle, que no se reaplique nada de lo que ya estaba, y que el salto entre exactamente.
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
        base.ejecuta(f"INSERT IGNORE INTO migraciones (fichero) VALUES ({m.comilla(f.name)})")

    # Y ahora el salto.
    d = m.aplicar(RAIZ, base)
    assert d["fallo"] is None, d["fallo"]
    assert not d["pendientes"]
    # **Quince exactas, no «catorce o más».** Con un suelo, una migración puede desaparecer del
    # repositorio sin que esta prueba se entere, que es justo lo que viene a vigilar.
    #
    # Eran catorce (de la 27 a la 41) y ahora son quince porque el 01/01/2027 entró la 42, que
    # quita el decorado espacial. El número se sube A MANO, como pedía la nota anterior, y con él
    # se ha mirado la cabecera del módulo: el salto del bar ya se dio, así que lo que queda aquí es
    # el mecanismo. Este número se vuelve a subir con cada migración nueva, y eso es lo que se
    # quiere: obliga a pasar por aquí y mirar qué se está añadiendo.
    assert len(d["aplicadas"]) == 15, f"el salto es de quince: {d['aplicadas']}"
    assert all(int(n[:2]) > 27 for n in d["aplicadas"]), \
        f"no se puede reaplicar nada de lo que ya estaba: {d['aplicadas']}"

    # La cuenta vieja se importa, no se pierde: es el único registro de cuándo se aplicó cada cosa.
    puestas = m.aplicadas(base)
    assert "27_factura_a_peticion.sql" in puestas
    assert puestas["41_esquema_version.sql"], "lo aplicado ahora sí lleva huella"
    # Y lo importado se SELLA en esta misma pasada: entró con huella NULL —«aplicada antes de que
    # hubiera huellas»— y sale con la del contenido de hoy. Lo que eso significa y lo que no está
    # en `migraciones.sellar_las_de_antes`, y resumido: no comprueba el pasado, pero a partir de
    # aquí esos ficheros se pueden verificar igual que los demás. Sin esto, las veintiséis que el
    # bar ya tiene puestas se podían editar eternamente sin que saltara nada.
    assert puestas["27_factura_a_peticion.sql"] == m.huella_de(RAIZ / "sql" / "27_factura_a_peticion.sql"), \
        "lo importado se sella con el contenido de hoy en la primera pasada que aplica"
    assert "27_factura_a_peticion.sql" in d["selladas"]
    assert len(d["selladas"]) == len(hasta_la_27), \
        f"se sellan todas las que venían de la tabla vieja: {d['selladas']}"
    nota = base.consulta("SELECT notas FROM esquema_version "
                         "WHERE fichero='27_factura_a_peticion.sql'")[0][0]
    assert "sellada" in nota, f"una fila sellada tiene que decirlo: {nota}"
    # Y una segunda pasada no vuelve a sellar nada ni a aplicar nada.
    otra = m.aplicar(RAIZ, base)
    assert otra["selladas"] == [] and otra["aplicadas"] == []
    assert not otra["cambiadas"], f"recién sellada no puede salir como cambiada: {otra['cambiadas']}"


def test_todas_las_migraciones_se_pueden_aplicar_dos_veces(base):
    """Una migración que no se puede reaplicar es una mina para cualquier recuperación de copia o
    cualquier reintento, y había una: `22_pedido_cliente.sql` fallaba con «Duplicate CHECK
    constraint name». No lo cazaba nadie porque el aplicador nunca repite y el montaje de la suite
    levanta la base de cero.
    """
    m = _migraciones()
    base.ejecuta_fichero(RAIZ / "sql" / "01_schema.sql")
    base.ejecuta_fichero(RAIZ / "sql" / "02_seed.sql")
    rotas, miradas = [], 0
    for f in m.ficheros(RAIZ):
        if f.name in m.A_MANO:
            continue
        miradas += 1
        try:
            base.ejecuta_fichero(f)
            base.ejecuta_fichero(f)          # la segunda vez es la que importa
        except RuntimeError as e:
            rotas.append(f"{f.name}: {e}")
    # SUELO. `assert not rotas` aprueba con la lista vacía, así que sin esto la prueba también
    # aprobaría si `ficheros()` dejara de encontrar nada —un glob que cambie, un directorio que se
    # mueva— y nadie se enteraría de que ya no se está mirando ni un fichero.
    assert miradas >= 39, f"solo se han mirado {miradas} migraciones: ¿dónde está el resto?"
    assert not rotas, "migraciones que no se pueden aplicar dos veces:\n" + "\n".join(rotas)


# ─────────────── Lo que le faltaba al aplicador viejo ───────────────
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


def test_con_una_migracion_cambiada_el_aplicador_sale_con_error(base, tmp_path, monkeypatch):
    """**Avisar no basta: tiene que parar el despliegue.** Esta es la prueba del arreglo.

    `deploy/raspa/actualizar.sh` hace `bash deploy/raspa/migrar.sh || deshacer`, y `migrar.sh`
    delega aquí. Mientras aplicar devolviera 0, el aviso de «esta migración ha cambiado» se quedaba
    en una línea del journal con el despliegue ya dentro y el bar sirviendo: exactamente el aviso que
    nadie lee. Ahora el aplicador sale distinto de 0 y el despliegue se deshace solo.

    Se prueba sobre el `_cli` de verdad —la puerta por la que entra `migrar.sh`— y no sobre
    `aplicar()`, porque lo que se arregló es el código de salida, que vive en `_cli`.
    """
    m = _migraciones()
    copia = tmp_path / "sql"
    copia.mkdir()
    for f in m.ficheros(RAIZ):
        shutil.copy(f, copia / f.name)
    for n in m.A_MANO:
        shutil.copy(RAIZ / "sql" / n, copia / n)
    # `_cli` saca la raíz de su propio `__file__`; lo único que hace con ella es pedir los ficheros.
    monkeypatch.setattr(m, "ficheros", lambda raiz: sorted(copia.glob("[0-9][0-9]_*.sql"),
                                                           key=m._orden))
    monkeypatch.setenv("KDS_DB_NAME", base.base)

    assert m._cli(["--instalar"]) == 0, "sin nada cambiado, el aplicador sale bien"
    tocada = copia / "39_alertas.sql"
    tocada.write_text(tocada.read_text(encoding="utf-8") + "\n-- un comentario de más\n",
                      encoding="utf-8")

    assert m._cli(["--mirar"]) == 1, "mirar ya salía con error, y tiene que seguir saliendo"
    assert m._cli([]) == 1, "y APLICANDO también: es lo que para el despliegue"
    # Y no ha reaplicado nada para llegar a ese 1: parar no es deshacer.
    assert m.estado(tmp_path, base)["cambiadas"] == ["39_alertas.sql"]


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


def test_el_que_mira_no_toca_nada(base):
    """`--mirar` tiene que poder usarse en un local en marcha sin miedo."""
    m = _migraciones()
    m.aplicar(RAIZ, base, instalar=True)
    antes = m.aplicadas(base)
    d = m.estado(RAIZ, base)
    assert d["pendientes"] == [] and m.aplicadas(base) == antes


# ─────────────── La comprobación al arrancar, que es parte del criterio ───────────────
# «Comprobación al arrancar» estaba en el «hecho =» de la mejora y no estaba hecha: nadie fuera del
# aplicador leía `esquema_version`, así que la respuesta existía y había que ir a buscarla por SSH.
# Ahora se mira en el arranque del servicio, en `/api/salud` y en `/api/parque`.
def test_al_arrancar_se_comprueba_el_esquema_y_se_dice_en_voz_alta():
    """Contra la base de pruebas de verdad, que tiene el esquema entero puesto y apuntado."""
    m = _migraciones()
    dicho = []
    r = m.avisar_al_arrancar(imprimir=dicho.append)
    assert r["tabla"] and r["ok"], r
    assert r["aplicadas"] >= 39, f"la base de pruebas tiene el esquema entero: {r}"
    assert not r["pendientes"] and not r["cambiadas"]
    assert dicho and "esquema al día" in dicho[0], dicho


def test_al_arrancar_se_avisa_de_lo_que_no_cuadra(monkeypatch):
    """Y los tres casos dicen cuál es, no «algo pasa»: lo que se lee es el journal de una máquina
    que está en un bar, y el nombre del fichero es la diferencia entre entender el problema y
    tener que ir a buscarlo."""
    m = _migraciones()
    casos = [
        ({"tabla": False, "error": "no existe la tabla"}, "no se puede comprobar"),
        ({"tabla": True, "cambiadas": ["22_pedido_cliente.sql"], "pendientes": []},
         "22_pedido_cliente.sql"),
        ({"tabla": True, "cambiadas": [], "pendientes": ["42_lo_nuevo.sql"]}, "42_lo_nuevo.sql"),
    ]
    for falso, esperado in casos:
        monkeypatch.setattr(m, "revision", lambda **_: falso)
        dicho = []
        m.avisar_al_arrancar(imprimir=dicho.append)
        assert dicho and esperado in dicho[0], (falso, dicho)


def test_la_salud_dice_en_que_version_esta_el_esquema(cliente):
    """Es lo que consulta `actualizar.sh` nada más reiniciar: si el despliegue ha dejado la base y
    el código en versiones distintas, se ve ahí sin preguntar nada más."""
    r = cliente.get("/api/salud")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True
    esq = d["esquema"]
    assert esq["tabla"] is True and esq["ok"] is True, esq
    assert esq["aplicadas"] >= 39 and esq["pendientes"] == [] and esq["cambiadas"] == []


def test_el_parque_ensena_el_esquema_y_lo_da_por_grave_si_ha_cambiado(cliente, encargado,
                                                                      monkeypatch):
    """El panel del encargado es lo que mira una persona cuando «va raro», y «la base no es de la
    misma versión que el código» explica de golpe media lista de síntomas."""
    from app import parque

    d = cliente.get("/api/parque", headers=encargado).json()
    assert d["esquema"]["ok"] is True, d["esquema"]
    assert not [a for a in d["avisos"] if a["clave"].startswith("esquema")]

    # Y con una cambiada, aviso grave y con su clave estable, que es lo que compara un panel central.
    monkeypatch.setattr(parque, "esquema", lambda: {
        "ok": False, "tabla": True, "aplicadas": 40, "pendientes": [],
        "cambiadas": ["22_pedido_cliente.sql"], "sin_huella": 0})
    d = cliente.get("/api/parque", headers=encargado).json()
    grave = [a for a in d["avisos"] if a["clave"] == "esquema_cambiado"]
    assert grave and grave[0]["gravedad"] == "mal", d["avisos"]
    assert "22_pedido_cliente.sql" in grave[0]["texto"]
    assert d["salud"] == "mal"


def test_detecta_una_apuntada_que_ya_no_esta_en_el_repositorio(base):
    """Casi siempre significa un fichero renombrado, y entonces el renombrado se va a aplicar otra
    vez con otro nombre. Conviene verlo antes de que pase, no después."""
    m = _migraciones()
    m.aplicar(RAIZ, base, instalar=True)
    base.ejecuta("INSERT IGNORE INTO esquema_version (fichero, huella) "
                 "VALUES ('77_que_ya_no_esta.sql', 'x')")
    assert m.estado(RAIZ, base)["huerfanas"] == ["77_que_ya_no_esta.sql"]
