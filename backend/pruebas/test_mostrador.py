"""Pantalla de cliente: la cuenta en curso de una mesa en el monitor de la barra (mejora 8).

Lo que se vigila:

  · que **enseñe la cuenta y el total** de la mesa, con los modificadores, y que cuadre con lo que
    dice el TPV;
  · que sea de **solo lectura y sin sesión**, como la pantalla de recogida, porque cuelga de la
    pared y nadie va a teclear un PIN en ella;
  · y, sobre todo, que **no lleve nada de dentro**: ni camarero, ni estación de cocina, ni
    identificadores. Quien está delante ya ve lo que ha pedido; lo que no tiene por qué ver es el
    parte de trabajo del local.
"""
import pytest

from conftest import mesa_libre

CHEESEBURGER = 2


def _db():
    from app import db
    return db


@pytest.fixture
def mesa_con_cuenta(cliente, camarero):
    """Una mesa con pedido abierto y dos líneas, que se deja como estaba."""
    m = mesa_libre(cliente, camarero)
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala", "mesa_id": m["id"]}).json()["id"]
    yield {"mesa": m, "pedido": pid}
    if cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "abierto":
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)
    else:
        _db().q("UPDATE lineas_pedido SET estado='servida' WHERE pedido_id=%s AND estado<>'anulada'",
                (pid,))


def test_la_pantalla_enseña_la_cuenta_y_el_total(cliente, camarero, encargado, mesa_con_cuenta):
    mesa, pid = mesa_con_cuenta["mesa"], mesa_con_cuenta["pedido"]
    extras = cliente.get("/api/catalogo", headers=camarero).json()
    grupo = next(g for c in extras for p in c["productos"] if p["id"] == CHEESEBURGER
                 for g in p["modificadores"] if g["nombre"] == "Extras")
    queso = next(o for o in grupo["opciones"] if o["nombre"] == "Extra de queso")
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 2,
                       "modificadores": [queso["id"]]})

    r = cliente.get(f"/api/publico/mostrador/{mesa['id']}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["abierta"] is True and d["mesa"] == mesa["nombre"]
    assert len(d["lineas"]) == 1
    linea = d["lineas"][0]
    assert linea["cantidad"] == 2 and linea["modificadores"] == ["Extra de queso"]
    assert linea["importe_cent"] == 2 * (1050 + 100)
    # Y el total es el mismo que el del TPV: dos cuentas distintas en la misma mesa no.
    en_el_tpv = cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()
    assert d["total_cent"] == en_el_tpv["total_cent"] == 2300


def test_no_lleva_nada_de_dentro(cliente, camarero, mesa_con_cuenta):
    """La misma disciplina que la factura del cliente: el documento, y nada del parte de trabajo."""
    mesa, pid = mesa_con_cuenta["mesa"], mesa_con_cuenta["pedido"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1, "notas": "sin pan"})
    d = cliente.get(f"/api/publico/mostrador/{mesa['id']}").json()
    crudo = str(d)
    for dentro in ("camarero", "estacion", "plancha", "empleado", "notas", "sin pan"):
        assert dentro not in crudo, f"el monitor del cliente no tiene por qué enseñar «{dentro}»"
    assert set(d["lineas"][0]) == {"cantidad", "producto", "precio_cent", "importe_cent",
                                   "modificadores"}


def test_lo_pagado_y_lo_pendiente_se_ven(cliente, camarero, mesa_con_cuenta):
    mesa, pid = mesa_con_cuenta["mesa"], mesa_con_cuenta["pedido"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 2})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    cliente.post(f"/api/pedidos/{pid}/pagos", headers=camarero,
                 json={"metodo": "tarjeta", "importe_cent": 1000})
    d = cliente.get(f"/api/publico/mostrador/{mesa['id']}").json()
    assert d["pagado_cent"] == 1000
    assert d["pendiente_cent"] == d["total_cent"] - 1000 == 1100


def test_una_mesa_libre_lo_dice_sin_inventarse_una_cuenta(cliente, camarero):
    libre = mesa_libre(cliente, camarero)
    d = cliente.get(f"/api/publico/mostrador/{libre['id']}").json()
    assert d["abierta"] is False and d["lineas"] == [] and d["total_cent"] == 0


def test_las_lineas_anuladas_no_salen(cliente, camarero, mesa_con_cuenta):
    """Lo anulado no se cobra, así que en la cuenta del cliente no pinta nada."""
    mesa, pid = mesa_con_cuenta["mesa"], mesa_con_cuenta["pedido"]
    r = cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                     json={"producto_id": CHEESEBURGER, "cantidad": 1})
    lid = r.json()["lineas"][-1]["id"]
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    cliente.delete(f"/api/pedidos/{pid}/lineas/{lid}", headers=camarero)
    d = cliente.get(f"/api/publico/mostrador/{mesa['id']}").json()
    assert d["lineas"] == [] and d["total_cent"] == 0


def test_se_ve_sin_sesion_y_solo_se_puede_mirar(cliente, mesa_con_cuenta):
    """Sin PIN, como la pantalla de recogida; y sin un solo verbo que escriba."""
    mesa = mesa_con_cuenta["mesa"]
    assert cliente.get(f"/api/publico/mostrador/{mesa['id']}").status_code == 200
    # No hay manera de tocar nada desde esta ruta: los demás verbos no existen.
    for verbo in ("post", "put", "patch", "delete"):
        r = getattr(cliente, verbo)(f"/api/publico/mostrador/{mesa['id']}")
        assert r.status_code == 405, f"{verbo.upper()} no debería existir aquí"


def test_una_mesa_que_no_existe_da_404(cliente):
    assert cliente.get("/api/publico/mostrador/99999").status_code == 404


def test_la_pagina_se_sirve(cliente):
    """El monitor la abre sin sesión: tiene que estar ahí y traer su JavaScript."""
    r = cliente.get("/mostrador.html")
    assert r.status_code == 200
    assert "mostrador.js" in r.text and "ws/publico" not in r.text
