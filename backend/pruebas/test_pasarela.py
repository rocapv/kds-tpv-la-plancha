"""La pasarela de cobro preparada y apagada (mejora 12, 33_pasarela.sql).

Lo que se prueba son los dos caminos del cobro —autorizado y rechazado—, la máquina de estados que
los separa, y el cuadre entre lo que dice la pasarela y lo que hay apuntado en la caja. Y, antes que
nada, lo que de verdad exige el encargo: que **viene apagada**, sin proveedor y sin credenciales, y
que así no cobra nada.

Ninguna prueba sale a la red, porque el módulo no sabe salir: el único adaptador que existe es
`PasarelaDePruebas`, que simula el desenlace. Hay una prueba que lo comprueba leyendo el propio
código fuente, para que nadie pueda meter un cliente HTTP sin que salte.

**Las pruebas encienden la pasarela y la dejan como estaba.** Encenderla es escribir dos ajustes, y
los ajustes son globales a la base de pruebas; si una prueba se dejara el interruptor puesto, las de
después estarían probando otra cosa.
"""
from datetime import date

import pytest

from conftest import mesa_libre

HOY = date.today().strftime("%Y-%m-%d")


def _db():
    """`app.db` dentro de la función, nunca arriba: ver la nota de `test_huella.py`."""
    from app import db
    return db


def _pasarela():
    from app import pasarela
    return pasarela


def _ajuste(clave: str) -> str:
    fila = _db().q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    return fila["valor"] if fila else None


def _poner(clave: str, valor: str) -> None:
    _db().q("UPDATE ajustes SET valor=%s WHERE clave=%s", (valor, clave))


def despachar(pedido_id: int) -> None:
    """Saca la comanda de la cola de cocina, como si se hubiera servido.

    Un pedido **cobrado** conserva sus líneas en «enviada», así que se queda en el pase para
    siempre. Y `/api/kds` manda como mucho las 60 comandas **más viejas** (ver
    `test_tope_pantallas.py`), de modo que un fichero de pruebas que abra decenas de mesas y no las
    despache empuja fuera de la lista a las comandas de las pruebas de después: lo caza
    `test_pedido_cliente.py::test_un_pedido_normal_va_directo_a_cocina`, que busca la suya en el
    pase y deja de encontrarla.

    Se marcan como servidas, que es donde acaba de verdad un plato que ya se ha cobrado. Va escrito
    igual en `test_gestoria.py`, repetido a propósito: importarlo de allí ataría este fichero al
    `importorskip` de `lxml` que aquel tiene arriba, y la pasarela no necesita `lxml` para nada.
    """
    _db().q("""UPDATE lineas_pedido SET estado='servida'
               WHERE pedido_id=%s AND estado IN ('enviada','preparando','lista')""", (pedido_id,))


@pytest.fixture
def encendida():
    """La pasarela encendida con el adaptador de pruebas, y apagada otra vez al salir."""
    antes = {c: _ajuste(c) for c in ("pasarela_activa", "pasarela_proveedor")}
    _poner("pasarela_activa", "si")
    _poner("pasarela_proveedor", "pruebas")
    yield
    for clave, valor in antes.items():
        _poner(clave, valor)


@pytest.fixture
def mesa_con_comanda(cliente, camarero):
    """Una mesa con dos líneas ya en cocina: el estado desde el que se cobra.

    Se devuelve el pedido y su total. Al terminar, si sigue abierto se anula, para no dejar la mesa
    ocupada a las pruebas de después (la misma cortesía que `conftest.pedido_enviado`).
    """
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    for producto, cantidad in ((2, 2), (15, 1)):
        cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                     json={"producto_id": producto, "cantidad": cantidad})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    total = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["total_cent"]
    yield pid, total
    if cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "abierto":
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    despachar(pid)              # y que la cocina quede como estaba; ver `despachar`


def _abrir(cliente, camarero, pid, **extra) -> dict:
    r = cliente.post("/api/pasarela/cobros", headers=camarero,
                     json={"pedido_id": pid, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _resolver(cliente, camarero, referencia, simulacion="autoriza"):
    return cliente.post(f"/api/pasarela/cobros/{referencia}/resolver", headers=camarero,
                        json={"simulacion": simulacion})


# ─────────────── Apagada de fábrica ───────────────
def test_viene_apagada_sin_proveedor_y_sin_credenciales():
    """Lo que pide el encargo, dicho en los ajustes: creados y vacíos."""
    assert _ajuste("pasarela_activa") == "no"
    assert _ajuste("pasarela_proveedor") == ""
    for clave in ("pasarela_comercio", "pasarela_terminal", "pasarela_url"):
        assert _ajuste(clave) == "", f"{clave} tendría que nacer vacío"
    assert _ajuste("pasarela_entorno") == "pruebas"


def test_apagada_no_abre_ningun_cobro(cliente, camarero, encargado, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
    assert r.status_code == 409
    assert "apagada" in r.json()["detail"]
    e = cliente.get("/api/pasarela/estado", headers=encargado).json()
    assert e["activa"] is False and e["lista"] is False and e["proveedor"] is None


def test_encendida_sin_proveedor_sigue_sin_cobrar(cliente, camarero, mesa_con_comanda):
    """El interruptor solo no basta: sin comercio dado de alta no hay pasarela."""
    pid, _ = mesa_con_comanda
    antes = _ajuste("pasarela_activa")
    _poner("pasarela_activa", "si")
    try:
        r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
        assert r.status_code == 409
        assert "pasarela_proveedor" in r.json()["detail"]
    finally:
        _poner("pasarela_activa", antes)


def test_un_proveedor_que_no_tiene_adaptador_se_dice_claro(cliente, camarero, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    antes = _ajuste("pasarela_activa"), _ajuste("pasarela_proveedor")
    _poner("pasarela_activa", "si")
    _poner("pasarela_proveedor", "redsys")
    try:
        r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
        assert r.status_code == 409
        assert "no tiene adaptador" in r.json()["detail"]
    finally:
        _poner("pasarela_activa", antes[0])
        _poner("pasarela_proveedor", antes[1])


def test_la_clave_de_firma_no_vive_en_los_ajustes(cliente, cocina, encargado):
    """`GET /api/ajustes` se lo sirve a cualquiera con sesión, pantalla de cocina incluida.

    Por eso la clave del comercio no está en esa tabla sino en una variable de entorno. Esta prueba
    es la que impide que alguien «ordene» los ajustes metiéndola ahí: si aparece una clave con pinta
    de secreto, salta.
    """
    ajustes = cliente.get("/api/ajustes", headers=cocina).json()
    sospechosas = [c for c in ajustes
                   if c.startswith("pasarela_")
                   and any(p in c for p in ("clave", "secreto", "firma", "password", "token"))]
    assert sospechosas == [], f"credenciales expuestas en /api/ajustes: {sospechosas}"

    # El estado dice **si** hay clave, nunca cuánto vale: lo único que viaja es el nombre de la
    # variable de entorno donde ponerla.
    e = cliente.get("/api/pasarela/estado", headers=encargado).json()
    assert e["clave_puesta"] is False            # en las pruebas no hay ninguna puesta
    assert e["clave_en"] == _pasarela().VARIABLE_DE_LA_CLAVE
    assert "clave" not in [c for c in e if c not in ("clave_puesta", "clave_en")]


def test_el_modulo_no_sabe_salir_a_la_red():
    """«Sin llamadas a ningún proveedor, sin red» se comprueba, no se promete.

    Se lee el propio fichero: si alguien mete un cliente HTTP o abre un socket, esto salta antes de
    que llegue a producción. Es la clase de regla que no se sostiene sola con un comentario.
    """
    import inspect

    fuente = inspect.getsource(_pasarela())
    for prohibido in ("import requests", "import httpx", "import socket",
                      "urllib.request", "http.client", "aiohttp"):
        assert prohibido not in fuente, f"la pasarela ha empezado a tocar la red: {prohibido}"
    p = _pasarela()
    assert sorted(p.PROVEEDORES) == ["pruebas"], "se ha colado un proveedor real sin contrato"
    assert p.PasarelaDePruebas.usa_red is False


# ─────────────── Los estados ───────────────
def test_los_estados_del_cobro_son_los_cuatro_y_el_esquema_dice_lo_mismo():
    """Si el código y la columna no coinciden, uno de los dos miente en producción."""
    p = _pasarela()
    assert p.ESTADOS == ("iniciado", "autorizado", "rechazado", "devuelto")
    assert set(p.TRANSICIONES) == set(p.ESTADOS)
    columna = _db().q1("SHOW COLUMNS FROM cobros_pasarela LIKE 'estado'")["Type"]
    for estado in p.ESTADOS:
        assert f"'{estado}'" in columna
    # Y los finales son finales: de un rechazo o una devolución no se sale.
    assert p.TRANSICIONES[p.RECHAZADO] == () and p.TRANSICIONES[p.DEVUELTO] == ()


# ─────────────── Camino autorizado ───────────────
def test_cobro_autorizado_entra_en_la_caja_y_cierra_la_mesa(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    assert cobro["estado"] == "iniciado"
    assert cobro["importe_cent"] == total == cobro["pendiente_cent"]
    assert cobro["pago_id"] is None            # todavía no hay dinero de nadie
    assert cobro["proveedor"] == "pruebas" and cobro["moneda"] == "EUR"

    r = _resolver(cliente, camarero, cobro["referencia"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["estado"] == "autorizado"
    assert d["autorizacion"] and d["referencia_externa"]
    assert d["pago_id"] is not None

    # El cobro está en la caja con su propio método, y la mesa ha quedado cobrada.
    pago = _db().q1("SELECT metodo, importe_cent, pedido_id FROM pagos WHERE id=%s", (d["pago_id"],))
    assert pago == {"metodo": "pasarela", "importe_cent": total, "pedido_id": pid}
    assert cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "cobrado"

    # Y el rastro de por dónde pasó.
    pasos = [e["estado"] for e in cliente.get(f"/api/pasarela/cobros/{cobro['referencia']}",
                                             headers=camarero).json()["eventos"]]
    assert pasos == ["iniciado", "autorizado"]


def test_el_arqueo_separa_lo_de_la_pasarela_y_no_lo_cuenta_como_efectivo(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    """La conciliación con el arqueo: el cierre Z lo ve, y el cajón no.

    Es el motivo de que «pasarela» sea un método propio y no «tarjeta»: el dinero no está en el
    cajón —así que no puede subir lo esperado— pero tiene que aparecer en el reparto por método,
    que es contra lo que el encargado cuadra el extracto de la pasarela.
    """
    pid, total = mesa_con_comanda
    antes = cliente.get(f"/api/arqueo?fecha={HOY}", headers=encargado).json()
    efectivo_antes = antes["ventas_efectivo_cent"]

    cobro = _abrir(cliente, camarero, pid)
    assert _resolver(cliente, camarero, cobro["referencia"]).status_code == 200

    despues = cliente.get(f"/api/arqueo?fecha={HOY}", headers=encargado).json()
    por_metodo = {m["metodo"]: int(m["total_cent"]) for m in despues["por_metodo"]}
    assert "pasarela" in por_metodo, "el cierre Z no está viendo los cobros de la pasarela"
    assert por_metodo["pasarela"] >= total
    # Y el efectivo no se ha movido: no ha entrado un euro en el cajón.
    assert despues["ventas_efectivo_cent"] == efectivo_antes


# ─────────────── Camino rechazado ───────────────
def test_cobro_rechazado_no_toca_la_caja_ni_cierra_la_mesa(
        cliente, camarero, encendida, mesa_con_comanda):
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid, simulacion="rechaza")

    r = _resolver(cliente, camarero, cobro["referencia"], simulacion="rechaza")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["estado"] == "rechazado"
    assert d["motivo"] == _pasarela().PasarelaDePruebas.MOTIVO_RECHAZO
    assert d["pago_id"] is None

    # Ni una fila en la caja, y la mesa sigue abierta esperando a que se cobre de otra manera.
    assert _db().q1("SELECT COUNT(*) AS n FROM pagos WHERE pedido_id=%s", (pid,))["n"] == 0
    p = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()
    assert p["estado"] == "abierto" and p["total_cent"] == total


def test_una_simulacion_que_no_existe_se_rechaza_en_vez_de_colar(
        cliente, camarero, encendida, mesa_con_comanda):
    """Lo que no se entiende no se autoriza. El valor por omisión no puede ser «que pase»."""
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    d = _resolver(cliente, camarero, cobro["referencia"], simulacion="lo_que_sea").json()
    assert d["estado"] == "rechazado" and "desconocida" in d["motivo"]


# ─────────────── La máquina de estados ───────────────
def test_un_cobro_no_se_resuelve_dos_veces(cliente, camarero, encendida, mesa_con_comanda):
    """Resolver dos veces sería cobrarle dos veces al mismo cliente."""
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    assert _resolver(cliente, camarero, cobro["referencia"]).status_code == 200
    r = _resolver(cliente, camarero, cobro["referencia"])
    assert r.status_code == 409
    assert "autorizado" in r.json()["detail"]
    assert _db().q1("SELECT COUNT(*) AS n FROM pagos WHERE pedido_id=%s", (pid,))["n"] == 1


def test_un_rechazo_no_se_vuelve_a_intentar_sobre_el_mismo_cobro(
        cliente, camarero, encendida, mesa_con_comanda):
    """Un cobro rechazado está muerto: para reintentar se abre otro, con su referencia."""
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid, simulacion="rechaza")
    _resolver(cliente, camarero, cobro["referencia"], simulacion="rechaza")
    r = _resolver(cliente, camarero, cobro["referencia"])
    assert r.status_code == 409
    # Y abrir otro sí se puede, porque el anterior ya no está en curso.
    assert cliente.post("/api/pasarela/cobros", headers=camarero,
                        json={"pedido_id": pid}).status_code == 201


def test_no_se_devuelve_lo_que_nunca_se_autorizo(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    r = cliente.post(f"/api/pasarela/cobros/{cobro['referencia']}/devolver",
                     headers=encargado, json={})
    assert r.status_code == 409 and "iniciado" in r.json()["detail"]


def test_la_devolucion_deja_el_cobro_devuelto_y_no_borra_la_venta(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    """Una venta facturada no se borra: se rectifica. Lo que falta, el cuadre lo dice.

    Es una decisión escrita, no un olvido: borrar la fila de `pagos` dejaría una factura emitida
    apuntando a una operación que ya no existe, y una factura emitida no se reescribe (mejora 1).
    """
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    pago_id = _resolver(cliente, camarero, cobro["referencia"]).json()["pago_id"]

    r = cliente.post(f"/api/pasarela/cobros/{cobro['referencia']}/devolver",
                     headers=encargado, json={"motivo": "El cliente anuló el pedido"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["estado"] == "devuelto" and d["devuelto_en"]
    assert d["motivo"] == "El cliente anuló el pedido"

    # El pago sigue en la caja, y el cuadre lo dice en vez de callarlo.
    assert _db().q1("SELECT importe_cent FROM pagos WHERE id=%s", (pago_id,))["importe_cent"] == total
    c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
    pendientes = [x["referencia"] for x in c["devoluciones_sin_rectificar"]]
    assert cobro["referencia"] in pendientes
    assert c["pasarela"]["devuelto_cent"] >= total
    # Una devolución no es un descuadre de caja: el dinero salió y la venta sigue apuntada.
    assert c["ok"] is True

    pasos = [e["estado"] for e in cliente.get(f"/api/pasarela/cobros/{cobro['referencia']}",
                                             headers=camarero).json()["eventos"]]
    assert pasos == ["iniciado", "autorizado", "devuelto"]


# ─────────────── Las reglas de la caja ───────────────
def test_una_mesa_no_tiene_dos_cobros_en_curso(cliente, camarero, encendida, mesa_con_comanda):
    """Dos cobros abiertos a la vez acaban en dos autorizaciones y un cliente cobrado dos veces."""
    pid, _ = mesa_con_comanda
    _abrir(cliente, camarero, pid)
    r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
    assert r.status_code == 409 and "en curso" in r.json()["detail"]


def test_no_se_cobra_mas_de_lo_pendiente(cliente, camarero, encendida, mesa_con_comanda):
    pid, total = mesa_con_comanda
    r = cliente.post("/api/pasarela/cobros", headers=camarero,
                     json={"pedido_id": pid, "importe_cent": total + 100})
    assert r.status_code == 422


def test_no_se_cobra_una_mesa_con_lineas_sin_enviar_a_cocina(
        cliente, camarero, encendida, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": 2, "cantidad": 1})       # se queda pendiente
    r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
    assert r.status_code == 409 and "cocina" in r.json()["detail"]


def test_no_se_cobra_una_mesa_ya_cobrada(cliente, camarero, encendida, mesa_con_comanda):
    pid, total = mesa_con_comanda
    cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero, json={"metodo": "tarjeta"})
    r = cliente.post("/api/pasarela/cobros", headers=camarero, json={"pedido_id": pid})
    assert r.status_code == 409 and "cobrado" in r.json()["detail"]


def test_un_cobro_parcial_no_cierra_la_mesa(cliente, camarero, encendida, mesa_con_comanda):
    """Cobrar la mitad por la pasarela deja la mesa abierta por el resto, como cualquier parcial."""
    pid, total = mesa_con_comanda
    mitad = total // 2
    cobro = _abrir(cliente, camarero, pid, importe_cent=mitad)
    assert _resolver(cliente, camarero, cobro["referencia"]).status_code == 200
    p = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()
    assert p["estado"] == "abierto"
    assert _pasarela().pendiente_de(pid) == total - mitad


def test_si_la_cuenta_cambia_no_se_le_pide_el_cobro_a_la_pasarela(
        cliente, camarero, encendida, mesa_con_comanda):
    """Entre abrir el cobro y resolverlo, alguien ha pagado en efectivo.

    Lo que no puede pasar es pedirle el dinero a la pasarela igualmente: eso sí sería cobrar de
    más. Se para antes de llamarla y se dice cuánto queda de verdad.
    """
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero,
                 json={"metodo": "efectivo", "entregado_cent": total})
    r = _resolver(cliente, camarero, cobro["referencia"])
    assert r.status_code == 409 and "ha cambiado" in r.json()["detail"]
    # Y no se ha apuntado nada por la pasarela.
    assert _db().q1("""SELECT COUNT(*) AS n FROM pagos
                       WHERE pedido_id=%s AND metodo='pasarela'""", (pid,))["n"] == 0


def test_un_camarero_no_puede_marcar_un_cobro_como_de_la_pasarela(
        cliente, camarero, mesa_con_comanda):
    """«pasarela» solo lo escribe este módulo cuando la pasarela ha dicho que sí.

    La misma regla que «app» en `26_pago_app.sql`: un camarero no es la pasarela.
    """
    pid, _ = mesa_con_comanda
    r = cliente.post(f"/api/pedidos/{pid}/cobrar", headers=camarero, json={"metodo": "pasarela"})
    assert r.status_code == 422


# ─────────────── El cuadre ───────────────
def test_el_cuadre_cuadra_cuando_todo_esta_bien(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    _resolver(cliente, camarero, cobro["referencia"])

    c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
    assert c["dia"] == HOY
    assert c["ok"] is True
    assert c["descuadre_cent"] == 0
    assert c["pasarela"]["cobrado_cent"] == c["caja"]["importe_cent"]
    assert c["pasarela"]["cobrado_cent"] >= total
    assert c["caja"]["metodo"] == "pasarela"
    assert c["sin_apuntar"] == [] and c["apuntado_de_mas"] == []
    assert c["pasarela"]["por_estado"]["autorizado"]["cobros"] >= 1


def test_el_cuadre_caza_un_cobro_que_no_esta_apuntado_en_la_caja(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    """El descuadre de verdad: la pasarela cobró y en el local no consta.

    Se provoca borrando la fila de `pagos` por debajo de la API, que es justo lo que pasa cuando
    alguien deshace un cobro de caja: la clave ajena es `ON DELETE SET NULL`, el rastro del cobro
    sobrevive y el descuadre sale con su referencia.
    """
    db = _db()
    pid, total = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    pago_id = _resolver(cliente, camarero, cobro["referencia"]).json()["pago_id"]
    copia = db.q1("SELECT * FROM pagos WHERE id=%s", (pago_id,))

    db.q("UPDATE lineas_pedido SET pago_id=NULL WHERE pago_id=%s", (pago_id,))
    db.q("DELETE FROM pagos WHERE id=%s", (pago_id,))
    try:
        # Lo primero: el borrado NO se ha llevado el cobro por delante.
        d = cliente.get(f"/api/pasarela/cobros/{cobro['referencia']}", headers=camarero).json()
        assert d["estado"] == "autorizado" and d["pago_id"] is None

        c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
        assert c["ok"] is False
        assert c["descuadre_cent"] == total
        assert cobro["referencia"] in [x["referencia"] for x in c["sin_apuntar"]]
    finally:
        # Se devuelve la fila tal cual estaba y se vuelve a enganchar el cobro.
        columnas = ", ".join(f"`{col}`" for col in copia)
        huecos = ", ".join(["%s"] * len(copia))
        db.q(f"INSERT INTO pagos ({columnas}) VALUES ({huecos})", tuple(copia.values()))
        db.q("UPDATE cobros_pasarela SET pago_id=%s WHERE referencia=%s",
             (pago_id, cobro["referencia"]))
    assert cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()["ok"] is True


def test_el_cuadre_caza_un_apunte_sin_cobro_detras(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    """Una fila de `pagos` con método «pasarela» que no cuelga de ningún cobro autorizado.

    No debería poder existir, porque solo este módulo escribe ese método; se mira precisamente por
    eso, porque el día que aparezca significa que alguien ha escrito en la caja por otro sitio.
    """
    db = _db()
    pid, total = mesa_con_comanda
    concepto = "apunte colado sin cobro detrás"
    db.q("""INSERT INTO pagos (pedido_id, metodo, concepto, importe_cent)
            VALUES (%s,'pasarela',%s,%s)""", (pid, concepto, 123))
    # El identificador se busca por el concepto y **no** con `LAST_INSERT_ID()`: `db.q` abre una
    # conexión nueva en cada llamada, así que el último identificador de la conexión siguiente es
    # cero. Con cero, el borrado del final no borraría nada y el descuadre se quedaría puesto para
    # las pruebas de después.
    colado = db.q1("SELECT id FROM pagos WHERE concepto=%s ORDER BY id DESC LIMIT 1",
                   (concepto,))["id"]
    try:
        c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
        assert c["ok"] is False
        assert colado in [x["pago_id"] for x in c["apuntado_de_mas"]]
        assert c["descuadre_cent"] == -123        # hay más apuntado que cobrado
    finally:
        db.q("DELETE FROM pagos WHERE id=%s", (colado,))
    assert cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()["ok"] is True


def test_el_cuadre_lista_los_cobros_que_se_quedaron_a_medias(
        cliente, camarero, encargado, encendida, mesa_con_comanda):
    """El cliente abrió el pago y cerró el navegador.

    No es dinero descuadrado —no se ha cobrado nada— pero es lo que el encargado tiene que mirar
    antes de cerrar la caja, porque alguno puede estar autorizado al otro lado sin notificar. El
    plazo sale de `pasarela_espera_min`, y aquí se prueba moviéndolo: con 0 minutos el cobro recién
    abierto ya cuenta, y con un día entero no.
    """
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    antes = _ajuste("pasarela_espera_min")
    try:
        _poner("pasarela_espera_min", "0")
        c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
        assert cobro["referencia"] in [x["referencia"] for x in c["abandonados"]]
        # Y no es un descuadre: nadie ha cobrado nada todavía.
        assert c["descuadre_cent"] == 0 and c["ok"] is True

        _poner("pasarela_espera_min", "1440")
        c = cliente.get(f"/api/pasarela/cuadre?dia={HOY}", headers=encargado).json()
        assert cobro["referencia"] not in [x["referencia"] for x in c["abandonados"]]
    finally:
        _poner("pasarela_espera_min", antes)


def test_el_cuadre_de_un_dia_sin_pasarela_sale_a_cero(cliente, encargado):
    c = cliente.get("/api/pasarela/cuadre?dia=2020-01-01", headers=encargado).json()
    assert c["ok"] is True and c["descuadre_cent"] == 0
    assert c["pasarela"]["cobrado_cent"] == 0 and c["caja"]["importe_cent"] == 0
    assert c["abandonados"] == [] and c["devoluciones_sin_rectificar"] == []


def test_un_dia_mal_escrito_no_llega_a_la_consulta(cliente, encargado):
    for malo in ("01/01/2020", "ayer", "2020-13-40"):
        r = cliente.get(f"/api/pasarela/cuadre?dia={malo}", headers=encargado)
        assert r.status_code == 422, (malo, r.status_code)


# ─────────────── Quién puede qué ───────────────
def test_el_estado_y_el_cuadre_son_de_gestion(cliente, camarero, cocina):
    for ruta in ("/api/pasarela/estado", f"/api/pasarela/cuadre?dia={HOY}"):
        assert cliente.get(ruta, headers=camarero).status_code == 403
        assert cliente.get(ruta, headers=cocina).status_code == 403
        assert cliente.get(ruta).status_code == 401


def test_cocina_no_abre_cobros_y_sin_sesion_tampoco(cliente, cocina, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    assert cliente.post("/api/pasarela/cobros", headers=cocina,
                        json={"pedido_id": pid}).status_code == 403
    assert cliente.post("/api/pasarela/cobros", json={"pedido_id": pid}).status_code == 401


def test_devolver_dinero_es_de_encargado(cliente, camarero, encargado, encendida, mesa_con_comanda):
    pid, _ = mesa_con_comanda
    cobro = _abrir(cliente, camarero, pid)
    _resolver(cliente, camarero, cobro["referencia"])
    assert cliente.post(f"/api/pasarela/cobros/{cobro['referencia']}/devolver",
                        headers=camarero, json={}).status_code == 403
    assert cliente.post(f"/api/pasarela/cobros/{cobro['referencia']}/devolver",
                        headers=encargado, json={}).status_code == 200


def test_un_cobro_que_no_existe_es_un_404(cliente, camarero, encendida):
    assert cliente.get("/api/pasarela/cobros/noexiste", headers=camarero).status_code == 404
    assert _resolver(cliente, camarero, "noexiste").status_code == 404


def test_el_aviso_de_pantallas_esta_enchufado(cliente):
    """Que `main.py` conecte `hub.emitir` a la pasarela, que entró sin prueba.

    Sin esa línea `_aviso` se queda en `None`: un cobro autorizado por la pasarela se apunta igual,
    pero las mesas no se enteran hasta el siguiente refresco, y nadie lo nota mirando el código de
    este módulo, que a propósito no sabe nada del hub. Es una línea fácil de perder en un conflicto
    o en un reordenado de imports, y esta prueba es lo que lo impide.
    """
    from app import main, pasarela
    assert pasarela._aviso is not None, "falta `pasarela.conectar_aviso(hub.emitir)` en main.py"
    assert pasarela._aviso == main.hub.emitir
