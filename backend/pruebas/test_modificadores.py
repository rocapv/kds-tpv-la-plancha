"""Modificadores y variantes (36_modificadores.sql).

Lo que se vigila, y casi todo es lo mismo dicho de varias formas: **que el dinero cuadre**. El
precio de los modificadores entra en el unitario congelado de la línea, así que si eso se rompe se
rompen a la vez el total del pedido, la vista `v_totales_pedido`, el cobro, el arqueo y la factura.
Por eso aquí se comprueba el total por los dos lados: el que calcula la API y el que calcula la
base de datos.

Y lo segundo: que los mínimos y los máximos **se comprueban en el servidor**. La pantalla los aplica
para que el camarero no pierda el tiempo, pero quien no puede dejarlos pasar es la API.
"""
import pytest

from conftest import mesa_libre

CHEESEBURGER = 2      # 10,50 en la semilla; el tema lo renombra, pero sigue en la categoría 1
AGUA = 14             # 2,00, sin modificadores


def _db():
    """`app.db` importado dentro de la función: ver la nota de `test_factura.py`."""
    from app import db
    return db


def _grupos(cliente, encargado, producto_id=CHEESEBURGER):
    return cliente.get(f"/api/productos/{producto_id}/modificadores", headers=encargado).json()


def _opcion(cliente, encargado, grupo, nombre):
    g = next(x for x in _grupos(cliente, encargado) if x["nombre"] == grupo)
    return next(o for o in g["opciones"] if o["nombre"] == nombre)


@pytest.fixture
def mesa(cliente, camarero):
    """Una mesa con pedido abierto, que se deja como estaba."""
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    yield pid
    if cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "abierto":
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    else:
        # Un pedido COBRADO deja sus líneas en «enviada», y `/api/kds` mira el estado de la línea y
        # no el del pedido: se quedarían en la cola de cocina para siempre y, al pasar del tope de
        # 60, harían fallar pruebas de otros ficheros. Mismo cuidado que en `test_huella.py`.
        _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s AND estado<>'anulada'",
                (pid,))


def _anadir(cliente, camarero, pid, producto=CHEESEBURGER, cantidad=1, mods=None, notas=None):
    return cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                        json={"producto_id": producto, "cantidad": cantidad,
                              "modificadores": mods, "notas": notas})


# ─────────────── Que el dinero cuadre ───────────────
def test_el_precio_de_la_linea_incluye_los_modificadores(cliente, camarero, encargado, mesa):
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    base = cliente.get("/api/catalogo", headers=camarero).json()
    precio = next(p["precio_cent"] for c in base for p in c["productos"] if p["id"] == CHEESEBURGER)

    r = _anadir(cliente, camarero, mesa, mods=[queso["id"]])
    assert r.status_code == 200, r.text
    linea = r.json()["lineas"][-1]
    assert linea["precio_cent"] == precio + queso["precio_cent"]
    assert [m["nombre"] for m in linea["modificadores"]] == ["Extra de queso"]
    # Y el total del pedido es el de la línea, sin sumar los extras por separado en ningún sitio.
    assert r.json()["total_cent"] == precio + queso["precio_cent"]


def test_el_total_cuadra_por_los_dos_lados_y_con_varias_unidades(cliente, camarero, encargado, mesa):
    """El cálculo de la API y el de la base de datos tienen que decir lo mismo.

    `v_totales_pedido` hace `cantidad * precio_cent` en SQL y `pedido_completo` lo hace en Python:
    son dos implementaciones del mismo total, y el día que los extras sumaran por su cuenta solo en
    una de las dos, el informe y el arqueo empezarían a discrepar sin que nadie lo viera.
    """
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    bacon = _opcion(cliente, encargado, "Extras", "Bacon")
    r = _anadir(cliente, camarero, mesa, cantidad=3, mods=[queso["id"], bacon["id"]])
    assert r.status_code == 200, r.text
    p = r.json()
    linea = p["lineas"][-1]
    assert linea["precio_cent"] == 1050 + 100 + 150          # 10,50 + 1,00 + 1,50
    assert p["total_cent"] == 3 * 1300

    en_la_base = _db().q1("SELECT total_cent FROM v_totales_pedido WHERE pedido_id=%s", (mesa,))
    assert en_la_base["total_cent"] == p["total_cent"]


def test_un_modificador_puede_restar(cliente, camarero, encargado, mesa):
    """«Sin queso, −0,50» es como se hace un menú infantil sin duplicar la carta."""
    sin_queso = _opcion(cliente, encargado, "Extras", "Sin queso")
    assert sin_queso["precio_cent"] == -50
    r = _anadir(cliente, camarero, mesa, mods=[sin_queso["id"]])
    assert r.json()["lineas"][-1]["precio_cent"] == 1050 - 50


def test_un_modificador_de_cero_no_mueve_el_precio(cliente, camarero, encargado, mesa):
    sin_cebolla = _opcion(cliente, encargado, "Extras", "Sin cebolla")
    r = _anadir(cliente, camarero, mesa, mods=[sin_cebolla["id"]])
    linea = r.json()["lineas"][-1]
    assert linea["precio_cent"] == 1050
    assert [m["nombre"] for m in linea["modificadores"]] == ["Sin cebolla"]


def test_el_precio_queda_congelado_aunque_cambie_la_carta(cliente, camarero, encargado, mesa):
    """Lo mismo que hace `lineas_pedido.precio_cent` con el producto: cambiar la carta no reescribe
    el pasado. Si el nombre y el precio del modificador no se congelaran, una comanda de hace un mes
    diría lo que vale hoy el bacon, no lo que se cobró."""
    bacon = _opcion(cliente, encargado, "Extras", "Bacon")
    r = _anadir(cliente, camarero, mesa, mods=[bacon["id"]])
    linea = r.json()["lineas"][-1]
    try:
        assert cliente.patch(f"/api/modificadores/{bacon['id']}", headers=encargado,
                             json={"precio_cent": 900}).status_code == 200
        otra = cliente.get(f"/api/pedidos/{mesa}", headers=camarero).json()["lineas"][-1]
        assert otra["precio_cent"] == linea["precio_cent"] == 1050 + 150
        assert otra["modificadores"][0]["precio_cent"] == 150
    finally:
        cliente.patch(f"/api/modificadores/{bacon['id']}", headers=encargado,
                      json={"precio_cent": 150})


def test_dar_de_baja_una_opcion_no_borra_lo_ya_vendido(cliente, camarero, encargado, mesa):
    bacon = _opcion(cliente, encargado, "Extras", "Bacon")
    _anadir(cliente, camarero, mesa, mods=[bacon["id"]])
    try:
        assert cliente.delete(f"/api/modificadores/{bacon['id']}",
                              headers=encargado).status_code == 200
        # Fuera de la carta…
        carta = cliente.get("/api/catalogo", headers=camarero).json()
        extras = next(g for c in carta for p in c["productos"] if p["id"] == CHEESEBURGER
                      for g in p["modificadores"] if g["nombre"] == "Extras")
        assert "Bacon" not in [o["nombre"] for o in extras["opciones"]]
        # …pero la comanda sigue diciendo lo que llevaba y lo que costó.
        linea = cliente.get(f"/api/pedidos/{mesa}", headers=camarero).json()["lineas"][-1]
        assert [m["nombre"] for m in linea["modificadores"]] == ["Bacon"]
        assert linea["precio_cent"] == 1200
    finally:
        cliente.patch(f"/api/modificadores/{bacon['id']}", headers=encargado,
                      json={"activo": True})


# ─────────────── Mínimos, máximos y lo que no cuela ───────────────
def test_un_grupo_obligatorio_no_se_puede_saltar(cliente, camarero, encargado, mesa):
    """El mínimo es lo que impide mandar a cocina una hamburguesa sin punto de la carne.

    El grupo se crea aquí con `minimo=1` en vez de usar el de la semilla, que va opcional a
    propósito (ver `36_modificadores.sql`: la app del cliente todavía no sabe preguntar).
    """
    g = cliente.post(f"/api/productos/{AGUA}/modificadores", headers=encargado,
                     json={"nombre": "Temperatura", "minimo": 1, "maximo": 1}).json()
    fria = cliente.post(f"/api/modificador-grupos/{g['id']}/opciones", headers=encargado,
                        json={"nombre": "Fría"}).json()
    try:
        r = _anadir(cliente, camarero, mesa, producto=AGUA)
        assert r.status_code == 422, r.text
        assert "Temperatura" in r.json()["detail"]
        # Y con la respuesta puesta, entra.
        assert _anadir(cliente, camarero, mesa, producto=AGUA,
                       mods=[fria["id"]]).status_code == 200
    finally:
        cliente.delete(f"/api/modificador-grupos/{g['id']}", headers=encargado)


def test_no_se_pasa_del_maximo_del_grupo(cliente, camarero, encargado, mesa):
    extras = next(g for g in _grupos(cliente, encargado) if g["nombre"] == "Extras")
    assert extras["maximo"] == 3
    todas = [o["id"] for o in extras["opciones"]][:4]
    assert len(todas) == 4, "la semilla trae cuatro extras, para poder pasarse del máximo"
    r = _anadir(cliente, camarero, mesa, mods=todas)
    assert r.status_code == 422 and "Extras" in r.json()["detail"]


def test_un_modificador_de_otro_producto_no_cuela(cliente, camarero, encargado, mesa):
    """Con el identificador de un extra de otro plato se le colaría a este un precio que no es suyo."""
    g = cliente.post(f"/api/productos/{AGUA}/modificadores", headers=encargado,
                     json={"nombre": "Hielo", "minimo": 0, "maximo": 1}).json()
    opcion = cliente.post(f"/api/modificador-grupos/{g['id']}/opciones", headers=encargado,
                          json={"nombre": "Con hielo", "precio_cent": 5000}).json()
    try:
        r = _anadir(cliente, camarero, mesa, mods=[opcion["id"]])
        assert r.status_code == 422 and "no es de este producto" in r.json()["detail"]
    finally:
        cliente.delete(f"/api/modificador-grupos/{g['id']}", headers=encargado)


def test_un_modificador_repetido_no_cuela(cliente, camarero, encargado, mesa):
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    r = _anadir(cliente, camarero, mesa, mods=[queso["id"], queso["id"]])
    assert r.status_code == 422 and "repetido" in r.json()["detail"]


def test_un_producto_sin_modificadores_no_acepta_ninguno(cliente, camarero, encargado, mesa):
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    r = _anadir(cliente, camarero, mesa, producto=7, mods=[queso["id"]])   # patatas fritas
    assert r.status_code == 422


def test_el_maximo_no_puede_ser_menor_que_el_minimo(cliente, encargado):
    r = cliente.post(f"/api/productos/{AGUA}/modificadores", headers=encargado,
                     json={"nombre": "Imposible", "minimo": 3, "maximo": 2})
    assert r.status_code == 422


# ─────────────── Que salga por donde tiene que salir ───────────────
def test_la_carta_trae_los_grupos_para_que_el_tpv_pregunte(cliente, camarero):
    carta = cliente.get("/api/catalogo", headers=camarero).json()
    hamburguesa = next(p for c in carta for p in c["productos"] if p["id"] == CHEESEBURGER)
    nombres = [g["nombre"] for g in hamburguesa["modificadores"]]
    assert "Punto de la carne" in nombres and "Extras" in nombres
    extras = next(g for g in hamburguesa["modificadores"] if g["nombre"] == "Extras")
    assert extras["maximo"] == 3 and extras["minimo"] == 0
    assert {"id", "nombre", "precio_cent"} <= set(extras["opciones"][0])
    # Y un producto sin variantes trae la lista vacía, no falta la clave.
    agua = next(p for c in carta for p in c["productos"] if p["id"] == AGUA)
    assert agua["modificadores"] == []


def test_la_comanda_de_cocina_lleva_los_modificadores(cliente, camarero, cocina, encargado, mesa):
    """Si «sin cebolla» no llega a la plancha, el plato vuelve de la mesa."""
    sin_cebolla = _opcion(cliente, encargado, "Extras", "Sin cebolla")
    _anadir(cliente, camarero, mesa, mods=[sin_cebolla["id"]])
    cliente.post(f"/api/pedidos/{mesa}/enviar", headers=camarero)
    comanda = next(c for c in cliente.get("/api/kds", headers=cocina).json()["comandas"]
                   if c["pedido_id"] == mesa)
    assert [m["nombre"] for m in comanda["lineas"][0]["modificadores"]] == ["Sin cebolla"]


def test_el_ticket_y_la_factura_llevan_los_modificadores(cliente, camarero, encargado, mesa):
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    _anadir(cliente, camarero, mesa, mods=[queso["id"]])
    cliente.post(f"/api/pedidos/{mesa}/enviar", headers=camarero)
    assert cliente.post(f"/api/pedidos/{mesa}/cobrar", headers=camarero,
                        json={"metodo": "tarjeta"}).status_code == 200

    doc = cliente.get(f"/api/pedidos/{mesa}/documento", headers=camarero).json()
    assert [m["nombre"] for m in doc["pedido"]["lineas"][0]["modificadores"]] == ["Extra de queso"]

    f = cliente.post(f"/api/pedidos/{mesa}/factura", headers=encargado, json={}).json()
    detalle = cliente.get(f"/api/facturas/{f['id']}", headers=encargado).json()["documento"]
    assert detalle["lineas"][0]["modificadores"] == ["Extra de queso"]
    # El importe de la línea ya lleva el extra dentro: la factura tiene que cuadrar con el total.
    assert sum(l["importe_cent"] for l in detalle["lineas"]) == detalle["total_cent"]


def test_el_precio_de_un_modificador_se_audita(cliente, encargado):
    """Cambiar «Extra de queso» de 1,00 a 2,00 mueve dinero en todas las comandas que vengan."""
    queso = _opcion(cliente, encargado, "Extras", "Extra de queso")
    try:
        cliente.patch(f"/api/modificadores/{queso['id']}", headers=encargado,
                      json={"precio_cent": 200})
        f = _db().q1("""SELECT * FROM auditoria WHERE accion='precio_cambiado'
                        AND objeto='modificadores' ORDER BY id DESC LIMIT 1""")
        assert f and f["objeto_id"] == queso["id"]
        assert f["antes"] == "1,00 €" and f["despues"] == "2,00 €"
        assert "Extra de queso" in f["detalle"]
    finally:
        cliente.patch(f"/api/modificadores/{queso['id']}", headers=encargado,
                      json={"precio_cent": 100})


def test_solo_gestion_toca_las_variantes_de_la_carta(cliente, camarero, cocina, encargado):
    assert cliente.get(f"/api/productos/{CHEESEBURGER}/modificadores",
                       headers=camarero).status_code == 403
    assert cliente.post(f"/api/productos/{CHEESEBURGER}/modificadores", headers=cocina,
                        json={"nombre": "Coladita"}).status_code == 403
    assert cliente.get(f"/api/productos/{CHEESEBURGER}/modificadores").status_code == 401
    # Y el camarero, que es quien los usa, los recibe con la carta sin tener que pedirlos.
    carta = cliente.get("/api/catalogo", headers=camarero).json()
    assert any(p["modificadores"] for c in carta for p in c["productos"])


# ─────────────── El arreglo: el mínimo manda en los CUATRO caminos ───────────────
# `validar()` solo se llamaba desde el alta de línea del TPV, que es la única pantalla que
# pregunta. Había tres caminos más que insertan en `lineas_pedido` y los tres se saltaban el
# mínimo: el pedido desde el móvil, aceptar una petición de la sala y soltar una reserva. Mientras
# esas pantallas no sepan preguntar, lo que no pueden hacer es colar una línea inválida en
# silencio. Estas pruebas crean el grupo obligatorio a propósito, porque la siembra de fábrica no
# trae ninguno (y no lo trae por el hueco del móvil, que sigue anotado en `PENDIENTES.md`).
@pytest.fixture
def mesa_con_visita(cliente, encargado, camarero):
    """Una mesa con su pantalla, su QR leído y la visita abierta: el cliente ya está sentado.

    Se llama así y no `mesa` porque en este fichero `mesa` ya es otra cosa —el pedido abierto de
    las pruebas de arriba—, y la colisión de nombres entre fixtures de un mismo módulo no avisa:
    la prueba recibe el entero del pedido y revienta con un `TypeError` que no dice nada.
    """
    m = mesa_libre(cliente, camarero)
    alta = cliente.post("/api/pantallas", headers=encargado,
                        json={"mesa_id": m["id"], "nombre": "prueba-mods"}).json()
    codigo = cliente.post("/api/pantalla/codigo",
                          headers={"X-Pantalla": alta["secreto"]}).json()["codigo"]
    v = cliente.post("/api/publico/mesa/canjear",
                     json={"codigo": codigo, "alias": "Ana"}).json()
    yield {"mesa": m, "visita": v, "cab": {"X-Visita": v["token"]}}
    estado = cliente.get("/api/publico/visita/comanda", headers={"X-Visita": v["token"]})
    if estado.status_code == 200:
        todas = cliente.get("/api/mesas", headers=camarero).json()
        pedido = next((x["pedido_id"] for x in todas if x["nombre"] == m["nombre"]), None)
        if pedido:
            cliente.post(f"/api/pedidos/{pedido}/anular", headers=camarero)
    cliente.post(f"/api/visitas/{v['id']}/cerrar", headers=camarero)
    cliente.delete(f"/api/pantallas/{alta['id']}", headers=encargado)


@pytest.fixture
def agua_con_obligatorio(cliente, encargado):
    """Pone al agua un grupo con `minimo=1` y lo quita al terminar."""
    g = cliente.post(f"/api/productos/{AGUA}/modificadores", headers=encargado,
                     json={"nombre": "Temperatura", "minimo": 1, "maximo": 1}).json()
    fria = cliente.post(f"/api/modificador-grupos/{g['id']}/opciones", headers=encargado,
                        json={"nombre": "Fría"}).json()
    yield {"grupo": g, "opcion": fria}
    cliente.delete(f"/api/modificador-grupos/{g['id']}", headers=encargado)
    _db().q("DELETE FROM modificadores WHERE grupo_id=%s", (g["id"],))
    _db().q("DELETE FROM modificador_grupos WHERE id=%s", (g["id"],))


def test_el_pedido_desde_la_mesa_no_cuela_un_plato_sin_elegir(cliente, mesa_con_visita,
                                                             agua_con_obligatorio):
    """El hueco conocido del móvil: la app no pregunta. Lo que NO puede hacer es insertar igual."""
    r = cliente.post("/api/publico/visita/pedido", headers=mesa_con_visita["cab"],
                     json={"lineas": [{"producto_id": AGUA, "cantidad": 1}]})
    assert r.status_code == 422, r.text
    assert "Temperatura" in r.json()["detail"]
    assert "desde la mesa" in r.json()["detail"], "el mensaje tiene que decir desde dónde"
    # Y no ha quedado media comanda por ahí: se valida ANTES de escribir, no a mitad.
    comanda = cliente.get("/api/publico/visita/comanda", headers=mesa_con_visita["cab"])
    assert comanda.status_code == 404 or not comanda.json()["lineas"], comanda.text


def test_aceptar_una_peticion_de_la_sala_tampoco(cliente, camarero, encargado, mesa_con_visita,
                                                 agua_con_obligatorio):
    """El que señaló el revisor: un camarero aceptando una petición desde el TPV se saltaba el
    mínimo, y la petición viene de una pantalla que tampoco pregunta.

    La petición se provoca bajando el tope de importe del cliente, que es como se retienen de
    verdad en el local: así la línea llega a `solicitud_lineas` sin pasar por cocina, y el camarero
    la acepta desde el TPV.
    """
    # El valor de antes se LEE, no se supone: devolver un ajuste compartido a un valor inventado es
    # cómo se rompen pruebas de otros ficheros doscientas pruebas más tarde.
    de_antes = cliente.get("/api/ajustes", headers=encargado).json()["cliente_max_importe_cent"]
    cliente.put("/api/ajustes/cliente_max_importe_cent", headers=encargado, json={"valor": "100"})
    try:
        d = cliente.post("/api/publico/visita/pedido", headers=mesa_con_visita["cab"],
                         json={"lineas": [{"producto_id": AGUA, "cantidad": 1}]}).json()
        assert d.get("solicitud_id"), d
        r = cliente.post(f"/api/solicitudes/{d['solicitud_id']}/aceptar", headers=camarero, json={})
        assert r.status_code == 422, r.text
        assert "Temperatura" in r.json()["detail"] and "petición de la sala" in r.json()["detail"]
        cliente.post(f"/api/solicitudes/{d['solicitud_id']}/rechazar", headers=camarero,
                     json={"motivo": "fin de la prueba"})
    finally:
        cliente.put("/api/ajustes/cliente_max_importe_cent", headers=encargado,
                    json={"valor": str(de_antes)})


def test_soltar_una_reserva_no_manda_el_plato_y_avisa(cliente, camarero, encargado,
                                                      agua_con_obligatorio):
    """La comanda anticipada de una reserva **no rechaza: se salta la línea y avisa**.

    Y la diferencia no es de estilo. Este camino lo recorre `_vigilar_reservas()`, un bucle del
    servidor que envuelve su barrido en un `except Exception: pass`: una excepción aquí no rechaza
    nada, se come el resto del barrido de ese minuto —las demás reservas pendientes y el cierre
    automático de las visitas QR— y, como la reserva sigue pendiente, vuelve a reventar en el mismo
    sitio al minuto siguiente, para siempre y sin dejar rastro. Así que se hace lo mismo que con un
    plato agotado: esa línea no entra en cocina y los encargados reciben un aviso.

    La prueba **no tiene camino de respaldo**. El que tenía abandonaba el endpoint fuera del
    horario de servicio y llamaba la guarda a pelo: no se saltaba, contaba como aprobada mientras
    había dejado de probar lo que decía probar, que es peor que un salto porque es invisible. El
    horario se abre aquí y se deja como estaba.
    """
    db = _db()
    de_antes = cliente.get("/api/ajustes", headers=encargado).json()["reserva_horario"]
    cliente.put("/api/ajustes/reserva_horario", headers=encargado, json={"valor": "00:00-23:59"})
    reserva = None
    try:
        from test_reservas import _reservar
        r = _reservar(cliente, nombre="Mínimo", lineas=[{"producto_id": AGUA, "cantidad": 1}])
        assert r.status_code == 201, r.text
        reserva = r.json()
        tope_avisos = db.q1("SELECT COALESCE(MAX(id),0) AS n FROM avisos_empleado")["n"]

        suelta = cliente.post(f"/api/reservas/{reserva['id']}/soltar", headers=camarero)
        assert suelta.status_code == 200, suelta.text

        # El plato que exige elegir NO ha entrado en cocina…
        pid = suelta.json()["id"]
        lineas = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["lineas"]
        assert not [l for l in lineas if l["producto_id"] == AGUA], \
            "el plato que exige elegir no puede entrar en cocina sin elegir"
        # …y la sala se ha enterado, que es la otra mitad del arreglo.
        avisos = db.q("SELECT * FROM avisos_empleado WHERE id > %s", (tope_avisos,))
        assert avisos, "nadie se ha enterado de que esa línea se ha quedado fuera"
        assert any("elegir" in a["texto"] for a in avisos), [a["texto"] for a in avisos]
    finally:
        cliente.put("/api/ajustes/reserva_horario", headers=encargado, json={"valor": de_antes})
        if reserva:
            db.q("DELETE FROM reserva_lineas WHERE reserva_id=%s", (reserva["id"],))
            db.q("DELETE FROM reservas WHERE id=%s", (reserva["id"],))


def test_la_guarda_calla_cuando_no_hay_nada_obligatorio(cliente, camarero):
    """Con la siembra de fábrica no hay ningún `minimo >= 1`, así que esto no estorba a nadie hoy:
    los cuatro caminos siguen funcionando igual."""
    from app import modificadores as m
    m.exigir_que_no_haga_falta_elegir([CHEESEBURGER, AGUA, 7], "Lo que sea")   # no levanta nada
    m.exigir_que_no_haga_falta_elegir([], "Lo que sea")
