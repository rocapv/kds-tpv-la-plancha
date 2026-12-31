"""Rutas: cocina.

Esto salió de `main.py` al trocearlo (mejora 20). **No se cambió una línea de código: se movió.**
Lo que decidió el corte fueron las cabeceras de sección que ya tenía el fichero.
"""
import asyncio
import json
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import (APIRouter, Depends, FastAPI, Header, HTTPException, Request,
                     WebSocket, WebSocketDisconnect)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .red import es_de_la_lan
from .auth import (abrir_sesion, cerrar_sesion, cifrar_clave, exige, exige_nivel,
                   usuario, usuario_de_token)
from . import almacen, clientes, comensales, cuenta, facturacion, mesaqr, pedido_cliente, reservas
from . import alertas as alertas_op   # `alertas` a secas choca con una variable de `sala()`
from . import auditoria, comanda, gestoria, intentos, modificadores, pantallas_kds, parque
from . import pasarela
from . import rutas_seguridad
from .db import conn, q, q1
from .simulacion import simulacion

from .modelos import *         # noqa: F401,F403
from .nucleo import ANTERIOR, SIGUIENTE, SIGUIENTE_COCINA, TOPE_KDS, _mover_lineas, ajustes_dict, claves_de_pantalla, filtro_estaciones, hub, mesas

router = APIRouter()


TOPE_RECOGIDA = 24    # números que caben en el tablón de la sala sin encoger la letra




@router.get("/api/kds")
def kds(estacion: str | None = None, pantalla: str | None = None, limite: int = TOPE_KDS,
        quien: dict = Depends(pantallas_kds.pantalla_o_sesion)):
    """Comandas activas agrupadas por pedido. Sin secciones = vista de pase (todas).

    Devuelve como mucho `limite` comandas, las más antiguas primero, y en `esperando` cuántas
    se han quedado fuera.

    **Quién puede verlas** (mejora 17): un dispositivo emparejado con su testigo, o una persona con
    sesión. Antes bastaba con cualquier sesión abierta, lo que significaba dos cosas malas a la vez:
    quien consiguiera un PIN veía las comandas desde cualquier sitio de la red, y la pantalla de la
    plancha necesitaba que alguien tecleara un PIN en ella cada vez que se reiniciaba —así que
    acababa con una sesión eterna o con el PIN en un papel pegado al marco—.

    Si el dispositivo trae perfil y no se ha pedido uno por la dirección, manda el suyo: la pantalla
    de la plancha enseña la plancha sin que haya que decírselo en cada recarga.
    """
    if quien.get("pantalla") and quien["pantalla"]["perfil"] and not (estacion or pantalla):
        pantalla = quien["pantalla"]["perfil"]
    claves = claves_de_pantalla(estacion, pantalla)
    filtro, args = filtro_estaciones(claves, "l.estacion")
    tope = max(1, min(limite, 500))

    # Primero QUÉ comandas entran (las más viejas), y luego sus líneas: así la consulta gorda
    # no tiene que traerse la cocina entera para tirar casi todo.
    cabeceras = q(f"""SELECT l.pedido_id, MIN(l.enviada_en) AS desde
                      FROM lineas_pedido l JOIN pedidos p ON p.id=l.pedido_id
                      WHERE l.estado IN ('enviada','preparando','lista') {filtro}
                        AND p.estado <> 'anulado'
                      GROUP BY l.pedido_id ORDER BY desde, l.pedido_id
                      LIMIT %s""", (*args, tope + 1))
    esperando = max(0, len(cabeceras) - tope)
    cabeceras = cabeceras[:tope]
    if esperando:
        total = q1(f"""SELECT COUNT(DISTINCT l.pedido_id) AS n
                       FROM lineas_pedido l JOIN pedidos p ON p.id=l.pedido_id
                       WHERE l.estado IN ('enviada','preparando','lista') {filtro}
                         AND p.estado <> 'anulado'""", tuple(args))["n"]
        esperando = total - len(cabeceras)

    comandas = {}
    if cabeceras:
        ids = [c["pedido_id"] for c in cabeceras]
        marcas = ",".join(["%s"] * len(ids))
        # Sin `pr.alergenos` a propósito: la cocina no pinta lo que LLEVA el plato (eso es para
        # el cliente), sino la NOTA, que es lo que hay que hacer distinto. Lo que no se usa, no
        # se manda: menos datos por el cable y menos que repintar en la tableta.
        filas = q(f"""SELECT l.id, l.pedido_id, l.cantidad, l.notas, l.estacion, l.estado,
                             l.enviada_en, l.lista_en, pr.nombre AS producto,
                             p.tipo, p.cliente, m.nombre AS mesa, e.nombre AS camarero
                      FROM lineas_pedido l
                      JOIN pedidos p   ON p.id=l.pedido_id
                      JOIN productos pr ON pr.id=l.producto_id
                      JOIN empleados e ON e.id=p.empleado_id
                      LEFT JOIN mesas m ON m.id=p.mesa_id
                      WHERE l.estado IN ('enviada','preparando','lista') {filtro}
                        AND l.pedido_id IN ({marcas})
                      ORDER BY l.enviada_en, l.pedido_id, l.id""", (*args, *ids))
        # «Sin cebolla» va EN LA TARJETA de cocina, no en una nota aparte: es lo que hay que hacer
        # distinto, y si no llega aquí el plato vuelve de la mesa (mejora 5).
        filas = modificadores.de_lineas(filas)
        for f in filas:
            c = comandas.setdefault(f["pedido_id"], {
                "pedido_id": f["pedido_id"], "mesa": f["mesa"], "tipo": f["tipo"],
                "cliente": f["cliente"], "camarero": f["camarero"],
                "desde": f["enviada_en"], "lineas": []})
            c["desde"] = min(c["desde"], f["enviada_en"])
            c["lineas"].append(f)
    # El pase ve las mismas alertas operativas que la sala (mejora 9) y de la misma función: dos
    # pantallas que avisan de lo mismo con distintos números serían peor que una sola. Lo único que
    # no viaja a cocina es el IMPORTE de la mesa, que es de sala y no se envía, no «se envía pero no
    # se pinta», que es lo que pasaba antes y no es lo mismo.
    operativas = alertas_op.operativas(con_importes=False)
    return {"ahora": datetime.now(), "comandas": list(comandas.values()), "esperando": esperando,
            "operativas": operativas["alertas"], "umbrales": operativas["umbrales"]}




@router.patch("/api/lineas/{lid}")
async def cambiar_estado_linea(lid: int, d: CambioEstado, u: dict = Depends(exige("cocina", "encargado"))):
    l = q1("""SELECT l.estado, l.pedido_id, p.estado AS estado_pedido
              FROM lineas_pedido l JOIN pedidos p ON p.id=l.pedido_id WHERE l.id=%s""", (lid,))
    if not l:
        raise HTTPException(404, "Línea no encontrada")
    if d.estado == "siguiente":
        nuevo = SIGUIENTE_COCINA.get(l["estado"])
        if not nuevo and l["estado"] == "lista":
            raise HTTPException(409, "Ese plato ya está listo; lo da por servido quien lo lleva "
                                     "a la mesa")
    elif d.estado == "anterior":
        nuevo = ANTERIOR.get(l["estado"])
        if not nuevo:
            raise HTTPException(409, f"«{l['estado']}» ya es el primer paso: no hay nada que deshacer")
        if l["estado_pedido"] != "abierto":
            raise HTTPException(409, "El pedido ya está cerrado: no se puede deshacer")
    else:
        nuevo = d.estado
    if nuevo not in ("enviada", "preparando", "lista", "servida"):
        raise HTTPException(409, f"No se puede pasar de {l['estado']} a {d.estado}")
    if nuevo == "servida" and u["rol_operativo"] == "cocina" and u["rol"] != "encargado":
        raise HTTPException(403, "Marcar un plato como servido es de sala: lo confirma quien lo "
                                 "lleva a la mesa")
    _mover_lineas([lid], nuevo)
    await hub.emitir("kds", pedido_id=l["pedido_id"])
    await hub.emitir_publico("recogida")
    if nuevo == "lista":
        await hub.emitir("listo", pedido_id=l["pedido_id"], linea_id=lid)
    return {"id": lid, "estado": nuevo}




@router.post("/api/kds/pedido/{pid}/retroceder")
async def retroceder_pedido(pid: int, estacion: str | None = None, pantalla: str | None = None,
                            u: dict = Depends(exige("cocina", "encargado"))):
    """Deshace el último «bump» de la comanda: el grupo más adelantado vuelve un paso atrás."""
    p = q1("SELECT estado FROM pedidos WHERE id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Pedido no encontrado")
    if p["estado"] != "abierto":
        raise HTTPException(409, "El pedido ya está cerrado: no se puede deshacer")
    claves = claves_de_pantalla(estacion, pantalla)
    filtro, extra = filtro_estaciones(claves)
    args = (pid, *extra)
    lineas = q(f"""SELECT id, estado FROM lineas_pedido WHERE pedido_id=%s
                   AND estado IN ('preparando','lista','servida') {filtro}""", args)
    if not lineas:
        raise HTTPException(409, "No hay nada que deshacer en esta comanda")
    orden = ["enviada", "preparando", "lista", "servida"]
    maximo = max(lineas, key=lambda x: orden.index(x["estado"]))["estado"]
    ids = [x["id"] for x in lineas if x["estado"] == maximo]
    _mover_lineas(ids, ANTERIOR[maximo])
    await hub.emitir("kds", pedido_id=pid)
    await hub.emitir_publico("recogida")
    return {"pedido_id": pid, "estado": ANTERIOR[maximo], "lineas": len(ids), "deshecho": maximo}




@router.post("/api/kds/pedido/{pid}/avanzar")
async def avanzar_pedido(pid: int, estacion: str | None = None, pantalla: str | None = None, u: dict = Depends(exige("cocina", "encargado"))):
    """Botón 'bump': avanza todas las líneas del pedido (de esa estación) un paso."""
    claves = claves_de_pantalla(estacion, pantalla)
    filtro, extra = filtro_estaciones(claves)
    args = (pid, *extra)
    lineas = q(f"""SELECT id, estado FROM lineas_pedido WHERE pedido_id=%s
                   AND estado IN ('enviada','preparando') {filtro}""", args)
    if not lineas:
        # Puede que no quede nada, o que lo que queda ya esté listo esperando a que lo lleven.
        listas = q(f"""SELECT COUNT(*) n FROM lineas_pedido WHERE pedido_id=%s
                       AND estado='lista' {filtro}""", args)[0]["n"]
        if listas:
            raise HTTPException(409, "Todo lo de esta comanda está listo en el pase; "
                                     "lo recoge sala")
        raise HTTPException(404, "Nada que avanzar")
    minimo = min(lineas, key=lambda x: list(SIGUIENTE).index(x["estado"]))["estado"]
    nuevo = SIGUIENTE[minimo]
    ids = [x["id"] for x in lineas if x["estado"] == minimo]
    _mover_lineas(ids, nuevo)
    await hub.emitir("kds", pedido_id=pid)
    await hub.emitir_publico("recogida")
    if nuevo == "lista":
        await hub.emitir("listo", pedido_id=pid)
    return {"pedido_id": pid, "estado": nuevo, "lineas": len(ids)}


@router.get("/api/recogida")
def recogida():
    """Números de los pedidos «para llevar», sin sesión: cuelga en la sala a la vista.

    No devuelve nombres ni importes; solo el número del pedido y cuánto lleva esperando.
    Un pedido desaparece de la pantalla cuando cocina lo marca «servido» (entregado).
    """
    filas = q("""SELECT l.pedido_id, l.estado, l.enviada_en, l.lista_en
                 FROM lineas_pedido l JOIN pedidos p ON p.id=l.pedido_id
                 WHERE p.tipo='llevar' AND p.estado <> 'anulado'
                   AND l.estado IN ('enviada','preparando','lista')
                 ORDER BY l.pedido_id""")
    # El tablón de la sala se lee de lejos: caben unos cuantos números, no doscientos.
    pedidos = {}
    for f in filas:
        d = pedidos.setdefault(f["pedido_id"], {"numero": f["pedido_id"], "estados": set(),
                                                "desde": f["enviada_en"], "lista_en": f["lista_en"]})
        d["estados"].add(f["estado"])
        d["desde"] = min(d["desde"], f["enviada_en"])
        d["lista_en"] = max(filter(None, (d["lista_en"], f["lista_en"])), default=None)
    listos, preparando = [], []
    for d in pedidos.values():
        destino = listos if d.pop("estados") == {"lista"} else preparando
        destino.append(d)
    listos.sort(key=lambda d: d["lista_en"] or d["desde"], reverse=True)
    preparando.sort(key=lambda d: d["desde"])
    aj = ajustes_dict()
    return {"ahora": datetime.now(), "local": aj.get("local_nombre", "Cantina Vesta-9"),
            "listos": listos[:TOPE_RECOGIDA], "preparando": preparando[:TOPE_RECOGIDA],
            "mas_listos": max(0, len(listos) - TOPE_RECOGIDA),
            "mas_preparando": max(0, len(preparando) - TOPE_RECOGIDA)}


# Entre «el plato está hecho» y «el cliente lo tiene delante» hay un viaje, y ese viaje lo hace
# una persona. Confirmarlo es lo que convierte el tiempo de cocina en tiempo de servicio real:
# sin esta confirmación, un plato listo y olvidado bajo la lámpara sigue contando como servido.
@router.get("/api/pase")
def pase(u: dict = Depends(exige("camarero", "encargado"))):
    """Lo que está listo esperando a que alguien lo lleve, agrupado por mesa."""
    filas = q("""SELECT l.id, l.pedido_id, l.cantidad, l.notas, l.lista_en,
                        pr.nombre AS producto, p.tipo, p.cliente, m.nombre AS mesa,
                        TIMESTAMPDIFF(SECOND, l.lista_en, NOW()) AS esperando_seg
                 FROM lineas_pedido l
                 JOIN pedidos p    ON p.id=l.pedido_id
                 JOIN productos pr ON pr.id=l.producto_id
                 LEFT JOIN mesas m ON m.id=p.mesa_id
                 WHERE l.estado='lista' AND p.estado='abierto'
                 ORDER BY l.lista_en""")
    mesas: dict[int, dict] = {}
    for f in filas:
        d = mesas.setdefault(f["pedido_id"], {
            "pedido_id": f["pedido_id"], "mesa": f["mesa"], "tipo": f["tipo"],
            "cliente": f["cliente"], "desde": f["lista_en"], "lineas": []})
        d["desde"] = min(d["desde"], f["lista_en"]) if d["desde"] else f["lista_en"]
        d["lineas"].append(f)
    return {"ahora": datetime.now(), "comandas": list(mesas.values())}




async def _entregar(ids: list[int], u: dict) -> int:
    if not ids:
        raise HTTPException(404, "Ahí no hay nada listo que llevar")
    _mover_lineas(ids, "servida")
    pedidos = {f["pedido_id"] for f in
               q(f"SELECT pedido_id FROM lineas_pedido WHERE id IN ({','.join(['%s'] * len(ids))})",
                 tuple(ids))}
    for pid in pedidos:
        await hub.emitir("kds", pedido_id=pid)
    await hub.emitir("mesas")
    await hub.emitir_publico("recogida")
    return len(ids)




@router.post("/api/lineas/{lid}/entregar")
async def entregar_linea(lid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """«Ya está en la mesa». Solo vale sobre un plato que cocina ha dado por listo."""
    l = q1("SELECT estado FROM lineas_pedido WHERE id=%s", (lid,))
    if not l:
        raise HTTPException(404, "Línea no encontrada")
    if l["estado"] != "lista":
        raise HTTPException(409, f"Ese plato está «{l['estado']}»: solo se entrega lo que está listo")
    await _entregar([lid], u)
    return {"id": lid, "estado": "servida"}




@router.post("/api/pedidos/{pid}/entregar")
async def entregar_pedido(pid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Lo normal: se coge la bandeja entera de una mesa y se lleva de una vez."""
    ids = [f["id"] for f in q("SELECT id FROM lineas_pedido WHERE pedido_id=%s AND estado='lista'",
                              (pid,))]
    n = await _entregar(ids, u)
    return {"pedido_id": pid, "entregadas": n}




@router.get("/api/estaciones")
def listar_estaciones(todas: bool = False, u: dict = Depends(usuario)):
    return q("SELECT * FROM estaciones" + ("" if todas else " WHERE activa") + " ORDER BY orden, clave")




@router.post("/api/estaciones", status_code=201)
async def crear_estacion(d: NuevaEstacion, u: dict = Depends(exige("encargado"))):
    if q1("SELECT clave FROM estaciones WHERE clave=%s", (d.clave,)):
        raise HTTPException(409, "Ya existe una sección con esa clave")
    q("INSERT INTO estaciones (clave, nombre, icono, orden) VALUES (%s,%s,%s,%s)",
      (d.clave, d.nombre.strip(), d.icono, d.orden))
    # Y su ajuste de impresora, vacío (mejora 6). Sin esta línea, una sección creada después de
    # instalar NO PODÍA TENER IMPRESORA NUNCA: la migración solo sembró `impresora_<clave>` para
    # las que existían entonces, y `PUT /api/ajustes/{clave}` contesta 404 si la clave no existe,
    # así que no había manera de configurarla sin meter la fila a mano en la base.
    q("INSERT IGNORE INTO ajustes (clave, valor) VALUES (%s, '')", (f"impresora_{d.clave}",))
    await hub.emitir("cocina_config")
    return q1("SELECT * FROM estaciones WHERE clave=%s", (d.clave,))




@router.patch("/api/estaciones/{clave}")
async def editar_estacion(clave: str, d: CambioEstacion, u: dict = Depends(exige("encargado"))):
    if not q1("SELECT clave FROM estaciones WHERE clave=%s", (clave,)):
        raise HTTPException(404, "Sección no encontrada")
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    if campos:
        q(f"UPDATE estaciones SET {', '.join(f'{k}=%s' for k in campos)} WHERE clave=%s",
          (*campos.values(), clave))
    await hub.emitir("cocina_config")
    return q1("SELECT * FROM estaciones WHERE clave=%s", (clave,))




@router.delete("/api/estaciones/{clave}")
async def quitar_estacion(clave: str, u: dict = Depends(exige("encargado"))):
    """No se borra si hay carta colgando de ella: se desactiva, que es lo honrado."""
    n = q1("SELECT COUNT(*) n FROM productos WHERE estacion=%s AND activo", (clave,))["n"]
    if n:
        q("UPDATE estaciones SET activa=0 WHERE clave=%s", (clave,))
        await hub.emitir("cocina_config")
        return {"desactivada": True, "productos": n}
    q("DELETE FROM estaciones WHERE clave=%s", (clave,))
    await hub.emitir("cocina_config")
    return {"borrada": True}




@router.get("/api/kds-pantallas")
def listar_pantallas(todas: bool = False, u: dict = Depends(usuario)):
    filas = q("SELECT * FROM kds_pantallas" + ("" if todas else " WHERE activa") + " ORDER BY orden, clave")
    nombres = {e["clave"]: e["nombre"] for e in q("SELECT clave, nombre FROM estaciones")}
    for f in filas:
        claves = [c for c in f["estaciones"].split(",") if c]
        f["secciones"] = claves
        f["detalle"] = " + ".join(nombres.get(c, c) for c in claves) or "todas las secciones"
    return filas




@router.post("/api/kds-pantallas", status_code=201)
async def crear_pantalla(d: NuevaPantallaKds, u: dict = Depends(exige("encargado"))):
    if q1("SELECT clave FROM kds_pantallas WHERE clave=%s", (d.clave,)):
        raise HTTPException(409, "Ya existe una pantalla con esa clave")
    claves_de_pantalla(d.estaciones, None)               # valida las secciones antes de guardar
    q("INSERT INTO kds_pantallas (clave, nombre, icono, estaciones, orden) VALUES (%s,%s,%s,%s,%s)",
      (d.clave, d.nombre.strip(), d.icono, d.estaciones, d.orden))
    await hub.emitir("cocina_config")
    return q1("SELECT * FROM kds_pantallas WHERE clave=%s", (d.clave,))




@router.patch("/api/kds-pantallas/{clave}")
async def editar_pantalla(clave: str, d: CambioPantalla, u: dict = Depends(exige("encargado"))):
    if not q1("SELECT clave FROM kds_pantallas WHERE clave=%s", (clave,)):
        raise HTTPException(404, "Pantalla no encontrada")
    campos = {k: v for k, v in d.model_dump(exclude_unset=True).items() if v is not None}
    if "estaciones" in campos:
        claves_de_pantalla(campos["estaciones"], None)
    if campos:
        q(f"UPDATE kds_pantallas SET {', '.join(f'{k}=%s' for k in campos)} WHERE clave=%s",
          (*campos.values(), clave))
    await hub.emitir("cocina_config")
    return q1("SELECT * FROM kds_pantallas WHERE clave=%s", (clave,))




@router.delete("/api/kds-pantallas/{clave}")
async def quitar_pantalla(clave: str, u: dict = Depends(exige("encargado"))):
    q("DELETE FROM kds_pantallas WHERE clave=%s", (clave,))
    await hub.emitir("cocina_config")
    return {"borrada": True}
