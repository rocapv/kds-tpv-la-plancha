"""Registro de auditoría (30_auditoria.sql).

Lo que se vigila: que cada operación que quita dinero de la cuenta o reparte permisos deje un
apunte con **quién, cuándo, qué valor tenía antes y desde qué dirección**; que la consulta filtre
por día y por empleado; y que el registro **no se pueda borrar ni cambiar**, que es lo que
distingue una auditoría de un cuaderno.
"""
import pytest

from conftest import mesa_libre

HAMBURGUESA = 2


def _db():
    """`app.db` importado dentro de la función: ver la nota de `test_factura.py`."""
    from app import db
    return db


def _ultimo(accion: str | None = None) -> dict | None:
    if accion:
        return _db().q1("SELECT * FROM auditoria WHERE accion=%s ORDER BY id DESC LIMIT 1",
                        (accion,))
    return _db().q1("SELECT * FROM auditoria ORDER BY id DESC LIMIT 1")


def _cuantos(accion: str) -> int:
    return _db().q1("SELECT COUNT(*) AS n FROM auditoria WHERE accion=%s", (accion,))["n"]


def _pedido_en_cocina(cliente, camarero) -> int:
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": HAMBURGUESA, "cantidad": 2})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    return pid


# ─────────────── Lo que se apunta ───────────────
def test_anular_una_linea_que_ya_estaba_en_cocina_queda_apuntado(cliente, camarero):
    """El agujero clásico del bar: se sirve, se cobra en mano y se anula la línea."""
    pid = _pedido_en_cocina(cliente, camarero)
    yo = cliente.get("/api/yo", headers=camarero).json()
    lid = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["lineas"][0]["id"]
    antes = _cuantos("linea_anulada")

    r = cliente.delete(f"/api/pedidos/{pid}/lineas/{lid}", headers=camarero)
    assert r.status_code == 200, r.text

    assert _cuantos("linea_anulada") == antes + 1
    f = _ultimo("linea_anulada")
    assert f["empleado_id"] == yo["id"]              # quién sale de la sesión, no del cuerpo
    assert f["ip"] == "testclient"                   # y desde dónde, de la conexión
    assert f["objeto"] == "lineas_pedido" and f["objeto_id"] == lid
    assert f["antes"] == "enviada" and f["despues"] == "anulada"
    assert "21,00 €" in f["detalle"]                 # 2 × 10,50: el importe que se va
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_quitar_una_linea_sin_enviar_tambien_deja_rastro(cliente, camarero):
    """Desde fuera no se distingue la que nunca salió de la pantalla de la que sí."""
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    lid = cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                       json={"producto_id": HAMBURGUESA, "cantidad": 1}).json()["lineas"][0]["id"]
    cliente.delete(f"/api/pedidos/{pid}/lineas/{lid}", headers=camarero)
    f = _ultimo("linea_anulada")
    assert f["antes"] == "pendiente" and f["despues"] == "borrada"
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_anular_un_pedido_entero_queda_apuntado_con_su_total(cliente, camarero):
    pid = _pedido_en_cocina(cliente, camarero)
    total = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["total_cent"]
    assert cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero).status_code == 200
    f = _ultimo("pedido_anulado")
    assert f["objeto"] == "pedidos" and f["objeto_id"] == pid
    assert f["despues"] == "anulado"
    assert f["antes"] == f"{total // 100},{total % 100:02d} €"


def test_deshacer_un_cobro_queda_apuntado(cliente, camarero):
    pid = _pedido_en_cocina(cliente, camarero)
    pago = cliente.post(f"/api/pedidos/{pid}/pagos", headers=camarero,
                        json={"metodo": "tarjeta", "importe_cent": 500})
    assert pago.status_code == 201, pago.text
    pago_id = pago.json()["pagos"][-1]["id"]
    assert cliente.delete(f"/api/pedidos/{pid}/pagos/{pago_id}",
                          headers=camarero).status_code == 200
    f = _ultimo("pago_anulado")
    assert f["objeto_id"] == pago_id
    assert f["antes"] == "5,00 €" and f["despues"] == "deshecho"
    assert "tarjeta" in f["detalle"]
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def test_cambiar_un_precio_queda_apuntado_con_el_antes_y_el_despues(cliente, encargado):
    antes = cliente.get("/api/catalogo?todo=true", headers=encargado).json()
    producto = next(p for c in antes for p in c["productos"] if p["id"] == HAMBURGUESA)
    viejo = producto["precio_cent"]
    try:
        r = cliente.patch(f"/api/productos/{HAMBURGUESA}", headers=encargado,
                          json={"precio_cent": viejo + 100})
        assert r.status_code == 200, r.text
        f = _ultimo("precio_cambiado")
        assert f["objeto"] == "productos" and f["objeto_id"] == HAMBURGUESA
        assert f["antes"] == f"{viejo // 100},{viejo % 100:02d} €"
        assert f["despues"] == f"{(viejo + 100) // 100},{(viejo + 100) % 100:02d} €"
        assert f["detalle"] == producto["nombre"]
    finally:
        cliente.patch(f"/api/productos/{HAMBURGUESA}", headers=encargado,
                      json={"precio_cent": viejo})


def test_retocar_la_ficha_sin_tocar_el_precio_no_ensucia_el_registro(cliente, encargado):
    """Una auditoría llena de ruido es una auditoría que nadie mira."""
    db = _db()
    orden = db.q1("SELECT orden FROM productos WHERE id=%s", (HAMBURGUESA,))["orden"]
    antes = _cuantos("precio_cambiado")
    try:
        r = cliente.patch(f"/api/productos/{HAMBURGUESA}", headers=encargado,
                          json={"orden": orden + 1})
        assert r.status_code == 200 and r.json()["orden"] == orden + 1
        assert _cuantos("precio_cambiado") == antes
    finally:
        cliente.patch(f"/api/productos/{HAMBURGUESA}", headers=encargado, json={"orden": orden})


def test_cambiar_el_rol_de_alguien_queda_apuntado(cliente, encargado):
    nuevo = cliente.post("/api/empleados", headers=encargado,
                         json={"nombre": "Auditada", "rol": "camarero"})
    assert nuevo.status_code == 201, nuevo.text
    eid = nuevo.json()["id"]
    try:
        r = cliente.patch(f"/api/empleados/{eid}", headers=encargado, json={"rol": "cocina"})
        assert r.status_code == 200, r.text
        f = _ultimo("rol_cambiado")
        assert f["objeto"] == "empleados" and f["objeto_id"] == eid
        assert f["antes"] == "rol=camarero" and f["despues"] == "rol=cocina"
        assert f["detalle"] == "Auditada"
        # Cambiarle el nombre no reparte permisos: no se apunta.
        veces = _cuantos("rol_cambiado")
        cliente.patch(f"/api/empleados/{eid}", headers=encargado, json={"nombre": "Auditada II"})
        assert _cuantos("rol_cambiado") == veces
    finally:
        cliente.delete(f"/api/empleados/{eid}", headers=encargado)


def test_las_bajas_quedan_apuntadas(cliente, encargado):
    """Empleados y productos no se borran, se dan de baja; y la baja se apunta igual."""
    eid = cliente.post("/api/empleados", headers=encargado,
                       json={"nombre": "Pasajero", "rol": "camarero"}).json()["id"]
    assert cliente.delete(f"/api/empleados/{eid}", headers=encargado).status_code == 200
    f = _ultimo("empleado_baja")
    assert f["objeto_id"] == eid and f["antes"] == "activo" and f["despues"] == "baja"
    assert "Pasajero" in f["detalle"]

    try:
        assert cliente.delete(f"/api/productos/{HAMBURGUESA}", headers=encargado).status_code == 200
        g = _ultimo("producto_baja")
        assert g["objeto_id"] == HAMBURGUESA and g["despues"] == "baja"
    finally:
        cliente.patch(f"/api/productos/{HAMBURGUESA}", headers=encargado, json={"activo": True})


# ─────────────── Que no se pueda tocar ───────────────
def test_el_registro_no_se_puede_borrar_ni_cambiar(cliente, camarero):
    """«Nadie puede borrar sus propias entradas» se cumple para todos y desde cualquier sitio.

    No hay ruta en la aplicación que borre de `auditoria`, pero con eso no basta: quien tenga el
    usuario de la base de datos podría hacerlo a mano. Lo impiden los dos disparadores, y eso es lo
    que se prueba aquí: por debajo de la API, con el mismo usuario con el que trabaja el servicio.
    """
    db = _db()
    pid = _pedido_en_cocina(cliente, camarero)
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    f = _ultimo("pedido_anulado")

    with pytest.raises(Exception) as borrado:
        db.q("DELETE FROM auditoria WHERE id=%s", (f["id"],))
    assert "no se borra" in str(borrado.value)

    with pytest.raises(Exception) as cambio:
        db.q("UPDATE auditoria SET despues='nada' WHERE id=%s", (f["id"],))
    assert "no se modifica" in str(cambio.value)

    sigue = db.q1("SELECT despues FROM auditoria WHERE id=%s", (f["id"],))
    assert sigue and sigue["despues"] == "anulado"


# ─────────────── La consulta ───────────────
def test_la_consulta_filtra_por_dia_empleado_y_accion(cliente, camarero, encargado):
    pid = _pedido_en_cocina(cliente, camarero)
    yo = cliente.get("/api/yo", headers=camarero).json()
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)

    d = cliente.get("/api/seguridad/auditoria", headers=encargado).json()
    assert d["total"] >= 1 and d["entradas"]
    assert any(e["objeto_id"] == pid for e in d["entradas"])
    assert d["entradas"][0]["accion_nombre"], "la pantalla necesita el nombre en castellano"
    assert "pedido_anulado" in d["acciones"]

    porel = cliente.get(f"/api/seguridad/auditoria?empleado_id={yo['id']}"
                        "&accion=pedido_anulado", headers=encargado).json()
    assert porel["entradas"] and all(e["empleado_id"] == yo["id"] and
                                     e["accion"] == "pedido_anulado" for e in porel["entradas"])

    # Un día en el que no se tocó nada: la consulta contesta vacío, no falla.
    vacio = cliente.get("/api/seguridad/auditoria?fecha=2020-01-01", headers=encargado).json()
    assert vacio["total"] == 0 and vacio["entradas"] == []


def test_el_tope_de_la_consulta_no_se_puede_reventar(cliente, encargado):
    for limite in (0, -5, 99999):
        r = cliente.get(f"/api/seguridad/auditoria?limite={limite}", headers=encargado)
        assert r.status_code == 200, r.text
        assert 1 <= r.json()["limite"] <= 1000


def test_solo_gestion_ve_la_auditoria(cliente, camarero, cocina):
    assert cliente.get("/api/seguridad/auditoria", headers=camarero).status_code == 403
    assert cliente.get("/api/seguridad/auditoria", headers=cocina).status_code == 403
    assert cliente.get("/api/seguridad/auditoria").status_code == 401
