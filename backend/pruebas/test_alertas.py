"""Alertas operativas (39_alertas.sql, mejora 9).

Las tres avisan de cosas que hay que ver MIENTRAS pasan, no al abrir un informe: un plato que
lleva demasiado en el fuego, una mesa que no se cierra y anulaciones de más en el turno.

Dos cosas que estas pruebas vigilan con cuidado:

  · que **la sala y el pase vean exactamente lo mismo**, porque dos pantallas avisando de lo mismo
    con números distintos son peor que una sola;
  · y que los umbrales manden de verdad, incluidos los casos feos: un ajuste con basura dentro no
    puede apagar la alerta en silencio, que es lo peor de los dos mundos.

Para probar tiempos hace falta mover el reloj, y aquí no se puede mover el del sistema: lo que se
mueve son las marcas de la base (`enviada_en`, `abierto_en`), que es lo que leen las consultas.
"""
import pytest

from conftest import mesa_libre

CHEESEBURGER = 2


def _db():
    from app import db
    return db


def _alertas():
    from app import alertas
    return alertas


@pytest.fixture
def ajustes(cliente, encargado):
    previos = {}

    def poner(**kv):
        de_antes = cliente.get("/api/ajustes", headers=encargado).json()
        for clave, valor in kv.items():
            previos.setdefault(clave, de_antes.get(clave, ""))
            assert cliente.put(f"/api/ajustes/{clave}", headers=encargado,
                               json={"valor": str(valor)}).status_code == 200
    yield poner
    for clave, valor in previos.items():
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})


@pytest.fixture
def comanda_en_cocina(cliente, camarero):
    """Un pedido con una línea ya enviada a cocina, que se deja limpio."""
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    cliente.post(f"/api/pedidos/{pid}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    cliente.post(f"/api/pedidos/{pid}/enviar", headers=camarero)
    yield pid
    cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


def _atrasar_envio(pid: int, minutos: int) -> None:
    """Mueve `enviada_en` hacia atrás: es lo que miran las consultas, y es la única forma de
    probar un retraso sin tocar el reloj de la máquina."""
    _db().q("""UPDATE lineas_pedido SET enviada_en = DATE_SUB(NOW(), INTERVAL %s MINUTE)
               WHERE pedido_id=%s AND estado IN ('enviada','preparando')""", (minutos, pid))


def _atrasar_apertura(pid: int, minutos: int) -> None:
    _db().q("UPDATE pedidos SET abierto_en = DATE_SUB(NOW(), INTERVAL %s MINUTE) WHERE id=%s",
            (minutos, pid))


def _de_tipo(lista, tipo):
    return [a for a in lista if a["tipo"] == tipo]


# ─────────────── Comanda retrasada ───────────────
def test_una_comanda_que_lleva_rato_en_el_fuego_avisa(cliente, cocina, comanda_en_cocina, ajustes):
    ajustes(alerta_comanda_min=10)
    assert _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada") == [], \
        "recién enviada no avisa"

    _atrasar_envio(comanda_en_cocina, 25)
    avisos = _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada")
    mio = next(a for a in avisos if a["pedido_id"] == comanda_en_cocina)
    assert mio["minutos"] >= 25 and mio["cuantos"] == 1
    assert mio["estacion"] == "plancha" and "plancha" in mio["texto"]


def test_un_plato_ya_listo_deja_de_contar_como_retraso(cliente, cocina, comanda_en_cocina,
                                                        ajustes):
    """La alerta es de lo que está EN EL FUEGO. Lo que ya está hecho y nadie recoge tiene su propia
    alerta en la sala desde antes de esta mejora (`pase`), y mezclarlas sería contar dos veces."""
    ajustes(alerta_comanda_min=10)
    _atrasar_envio(comanda_en_cocina, 30)
    assert _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada")
    _db().q("UPDATE lineas_pedido SET estado='lista', lista_en=NOW() WHERE pedido_id=%s",
            (comanda_en_cocina,))
    avisos = _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada")
    assert not [a for a in avisos if a["pedido_id"] == comanda_en_cocina]


def test_el_umbral_de_la_comanda_manda(cliente, cocina, comanda_en_cocina, ajustes):
    _atrasar_envio(comanda_en_cocina, 15)
    ajustes(alerta_comanda_min=30)
    assert not [a for a in _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada")
                if a["pedido_id"] == comanda_en_cocina]
    ajustes(alerta_comanda_min=5)
    assert [a for a in _de_tipo(_alertas().operativas()["alertas"], "comanda_retrasada")
            if a["pedido_id"] == comanda_en_cocina]


# ─────────────── Mesa abierta demasiado tiempo ───────────────
def test_una_mesa_que_no_se_cierra_avisa(cliente, camarero, comanda_en_cocina, ajustes):
    """El total, no un tramo: una mesa puede ir pasando por todos los estados sin disparar ninguna
    de las alertas de espera y llevar dos horas abierta, que casi siempre es una cuenta olvidada."""
    ajustes(alerta_mesa_min=90)
    assert not [a for a in _de_tipo(_alertas().operativas()["alertas"], "mesa_eterna")
                if a["pedido_id"] == comanda_en_cocina]
    _atrasar_apertura(comanda_en_cocina, 150)
    mio = next(a for a in _de_tipo(_alertas().operativas()["alertas"], "mesa_eterna")
               if a["pedido_id"] == comanda_en_cocina)
    assert mio["minutos"] >= 150
    assert "2 h 30 min" in mio["texto"], mio["texto"]
    assert mio["importe_cent"] > 0


def test_una_mesa_cobrada_deja_de_avisar(cliente, camarero, comanda_en_cocina, ajustes):
    ajustes(alerta_mesa_min=30)
    _atrasar_apertura(comanda_en_cocina, 200)
    assert [a for a in _de_tipo(_alertas().operativas()["alertas"], "mesa_eterna")
            if a["pedido_id"] == comanda_en_cocina]
    _db().q("UPDATE pedidos SET estado='cobrado', cerrado_en=NOW() WHERE id=%s",
            (comanda_en_cocina,))
    assert not [a for a in _de_tipo(_alertas().operativas()["alertas"], "mesa_eterna")
                if a["pedido_id"] == comanda_en_cocina]
    _db().q("UPDATE pedidos SET estado='abierto', cerrado_en=NULL WHERE id=%s",
            (comanda_en_cocina,))


# ─────────────── Exceso de anulaciones ───────────────
def test_el_exceso_de_anulaciones_avisa_y_se_cuenta_de_la_auditoria(ajustes):
    """Se cuenta de `auditoria` y no de `lineas_pedido`, que no guarda cuándo se anuló una línea.

    Y tiene una ventaja que no es menor: **la auditoría no se puede borrar** —dos disparadores
    rechazan el DELETE y el UPDATE—, así que esta cuenta no la puede maquillar nadie, que para una
    alerta de «algo va mal» es justo lo que hace falta.
    """
    a = _alertas()
    cuantas = a._exceso_de_anulaciones(1)
    # En la suite ya se han anulado líneas de sobra, así que con tope 1 tiene que haber aviso.
    assert cuantas and cuantas[0]["cuantas"] >= 1
    assert "anulaciones en el turno" in cuantas[0]["texto"]
    # Y con un tope altísimo, nada.
    assert a._exceso_de_anulaciones(1_000_000) == []


def test_el_umbral_de_anulaciones_manda(ajustes):
    a = _alertas()
    ajustes(alerta_anulaciones=1)
    assert _de_tipo(a.operativas()["alertas"], "anulaciones")
    ajustes(alerta_anulaciones=999999)
    assert not _de_tipo(a.operativas()["alertas"], "anulaciones")


# ─────────────── Los umbrales ───────────────
def test_los_umbrales_salen_de_ajustes(cliente, encargado, ajustes):
    ajustes(alerta_comanda_min=7, alerta_mesa_min=45, alerta_anulaciones=3)
    u = _alertas().umbrales()
    assert u == {"alerta_comanda_min": 7, "alerta_mesa_min": 45, "alerta_anulaciones": 3}


def test_un_ajuste_con_basura_no_apaga_la_alerta(ajustes):
    """Lo peor de los dos mundos sería que un valor ilegible dejara la alerta muda: nadie se entera
    de que no avisa. Cae en el de fábrica."""
    a = _alertas()
    ajustes(alerta_comanda_min="a ojo")
    assert a.umbrales()["alerta_comanda_min"] == a.POR_DEFECTO["alerta_comanda_min"]
    ajustes(alerta_mesa_min="-30")
    assert a.umbrales()["alerta_mesa_min"] >= 1, "un umbral negativo haría saltar todo siempre"


def test_vienen_con_valores_de_fabrica(cliente, encargado):
    puestos = cliente.get("/api/ajustes", headers=encargado).json()
    assert puestos["alerta_comanda_min"] == "12"
    assert puestos["alerta_mesa_min"] == "120"
    assert puestos["alerta_anulaciones"] == "6"


# ─────────────── Las dos pantallas ───────────────
def test_la_sala_y_el_pase_ven_lo_mismo(cliente, camarero, cocina, comanda_en_cocina, ajustes):
    """Lo que pide el encargo: visibles en sala y en el pase. Y con los mismos números, que es lo
    que de verdad importa: dos pantallas que avisan de lo mismo con cifras distintas son peor que
    una sola."""
    ajustes(alerta_comanda_min=5, alerta_mesa_min=30)
    _atrasar_envio(comanda_en_cocina, 40)
    _atrasar_apertura(comanda_en_cocina, 60)

    en_sala = cliente.get("/api/sala", headers=camarero).json()
    en_pase = cliente.get("/api/kds", headers=cocina).json()
    assert "operativas" in en_sala and "operativas" in en_pase
    mias_sala = sorted(a["texto"] for a in en_sala["operativas"]
                       if a.get("pedido_id") == comanda_en_cocina)
    mias_pase = sorted(a["texto"] for a in en_pase["operativas"]
                       if a.get("pedido_id") == comanda_en_cocina)
    assert mias_sala == mias_pase != []   # los textos, idénticos; los campos no (ver más abajo)
    assert len(mias_sala) == 2, "la comanda retrasada y la mesa eterna, las dos"
    # Y los umbrales viajan con las dos, para que la pantalla pueda decir a partir de cuándo avisa.
    for d in (en_sala, en_pase):
        assert d["umbrales"]["alerta_comanda_min"] == 5


def test_las_de_espera_del_cliente_siguen_en_su_sitio(cliente, camarero):
    """Las tres de `/api/sala` que ya existían no se tocan: miran el reloj del cliente en la sala y
    son otra cosa. Esta prueba está para que un día no se fundan las dos listas sin querer."""
    d = cliente.get("/api/sala", headers=camarero).json()
    assert "alertas" in d and "operativas" in d
    tipos_viejos = {"sin_nota", "cuenta", "pase"}
    tipos_nuevos = {"comanda_retrasada", "mesa_eterna", "anulaciones"}
    assert not {a["tipo"] for a in d["alertas"]} & tipos_nuevos
    assert not {a["tipo"] for a in d["operativas"]} & tipos_viejos
    assert {"nota", "cuenta", "pase"} <= set(d["umbrales"])


def test_el_pase_no_recibe_el_importe_de_la_mesa(cliente, cocina, camarero, comanda_en_cocina,
                                                 ajustes):
    """No «no lo pinta»: **no lo recibe**.

    La versión anterior de esta prueba solo miraba que no apareciera el símbolo del euro en el
    texto, y el `importe_cent` viajaba igualmente en el JSON de `/api/kds` hacia el rol cocina:
    bastaba pedir la ruta para verlo. Una prueba que comprueba el pintado y llama a eso «no filtra»
    dice algo que no es.
    """
    ajustes(alerta_mesa_min=30)
    _atrasar_apertura(comanda_en_cocina, 120)

    en_pase = next(a for a in cliente.get("/api/kds", headers=cocina).json()["operativas"]
                   if a.get("pedido_id") == comanda_en_cocina and a["tipo"] == "mesa_eterna")
    assert "importe_cent" not in en_pase, "el importe de la mesa no se le manda a cocina"
    assert "€" not in en_pase["texto"]
    assert en_pase["minutos"] >= 120, "lo que sí necesita cocina sigue estando"

    # Y en la sala sí, que es de quien es.
    en_sala = next(a for a in cliente.get("/api/sala", headers=camarero).json()["operativas"]
                   if a.get("pedido_id") == comanda_en_cocina and a["tipo"] == "mesa_eterna")
    assert en_sala["importe_cent"] > 0
