"""Rutas: pedidos.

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
from .nucleo import _cajon_del_cobro, _registrar_pago, ajustes_dict, exigir_abierto, hub, imprimir_por_estacion, pedido_completo

router = APIRouter()


@router.get("/api/pedidos")
def pedidos_abiertos(u: dict = Depends(exige("camarero", "encargado"))):
    return q("""SELECT p.id, p.tipo, p.cliente, p.abierto_en, m.nombre AS mesa, v.total_cent
                FROM pedidos p LEFT JOIN mesas m ON m.id=p.mesa_id
                JOIN v_totales_pedido v ON v.pedido_id=p.id
                WHERE p.estado='abierto' ORDER BY p.id""")




@router.post("/api/pedidos")
async def crear_pedido(d: NuevoPedido, u: dict = Depends(exige("camarero", "encargado"))):
    if d.tipo == "sala":
        if not d.mesa_id:
            raise HTTPException(422, "Falta la mesa")
        ya = q1("SELECT id FROM pedidos WHERE mesa_id=%s AND estado='abierto'", (d.mesa_id,))
        if ya:
            return pedido_completo(ya["id"])
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO pedidos (tipo, mesa_id, comensales, empleado_id, cliente)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (d.tipo, d.mesa_id if d.tipo == "sala" else None, d.comensales,
                     u["id"], d.cliente))
        pid = cur.lastrowid
    await hub.emitir("mesas")
    return pedido_completo(pid)




@router.get("/api/pedidos/{pid}")
def ver_pedido(pid: int, u: dict = Depends(usuario)):
    return pedido_completo(pid)




@router.post("/api/pedidos/{pid}/lineas")
async def anadir_linea(pid: int, d: NuevaLinea, u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    pr = q1("SELECT nombre, precio_cent, estacion, disponible FROM productos WHERE id=%s AND activo",
            (d.producto_id,))
    if not pr:
        raise HTTPException(404, "Producto no disponible")
    if not pr["disponible"]:
        raise HTTPException(409, f"{pr['nombre']} está agotado")
    # Los modificadores se comprueban ANTES de escribir nada (mínimos, máximos, que sean de este
    # producto) y su precio entra en el unitario congelado de la línea, no se suma aparte: ver la
    # cabecera de `modificadores.py` para por qué.
    extra, elegidos = modificadores.validar(d.producto_id, d.modificadores)
    precio = pr["precio_cent"] + extra
    if precio < 0:
        raise HTTPException(422, "Con esos modificadores la línea saldría a precio negativo: "
                                 "revisa los descuentos de la carta")
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO lineas_pedido (pedido_id, producto_id, cantidad, precio_cent,
                                                  notas, estacion)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (pid, d.producto_id, d.cantidad, precio, d.notas or None, pr["estacion"]))
        modificadores.guardar(cur, cur.lastrowid, elegidos)
    await hub.emitir("mesas")
    # El monitor de la barra (mejora 8) no tiene sesión, así que escucha el WebSocket público.
    # Añadir una línea es el único cambio de la cuenta que no mandaba ya un aviso por ahí.
    await hub.emitir_publico("mostrador", mesa_id=q1("SELECT mesa_id FROM pedidos WHERE id=%s",
                                                     (pid,))["mesa_id"])
    return pedido_completo(pid)




@router.delete("/api/pedidos/{pid}/lineas/{lid}")
async def quitar_linea(pid: int, lid: int, u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    l = q1("""SELECT l.estado, l.cantidad, l.precio_cent, pr.nombre AS producto
              FROM lineas_pedido l JOIN productos pr ON pr.id=l.producto_id
              WHERE l.id=%s AND l.pedido_id=%s""", (lid, pid))
    if not l:
        raise HTTPException(404, "Línea no encontrada")
    if l["estado"] == "pendiente":
        q("DELETE FROM lineas_pedido WHERE id=%s", (lid,))
    else:  # ya está en cocina: se anula y cocina lo ve
        q("UPDATE lineas_pedido SET estado='anulada' WHERE id=%s", (lid,))
        await hub.emitir("kds")
        await hub.emitir_publico("recogida")
    # Quitar una línea que YA estaba en cocina es el agujero clásico de un bar —se sirve, se cobra
    # en mano y se anula—, así que queda apuntado con su importe. La que nunca salió de la pantalla
    # también, porque desde fuera no se distingue si llegó a servirse.
    auditoria.apuntar(u, auditoria.LINEA_ANULADA, "lineas_pedido", lid,
                      antes=l["estado"],
                      despues="borrada" if l["estado"] == "pendiente" else "anulada",
                      detalle=f"pedido {pid}: {l['cantidad']}× {l['producto']} "
                              f"({auditoria.euros(l['cantidad'] * l['precio_cent'])})")
    await hub.emitir("mesas")
    return pedido_completo(pid)




@router.post("/api/pedidos/{pid}/enviar")
async def enviar_a_cocina(pid: int, u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    # Qué líneas se van AHORA, antes de moverlas: es lo que se imprime. Sin esta lista, un segundo
    # «enviar» volvería a sacar por papel lo que ya está en la plancha.
    van_ahora = [f["id"] for f in q("""SELECT id FROM lineas_pedido
                                       WHERE pedido_id=%s AND estado='pendiente'""", (pid,))]
    with conn() as c, c.cursor() as cur:
        n = cur.execute("""UPDATE lineas_pedido SET estado='enviada', enviada_en=NOW()
                           WHERE pedido_id=%s AND estado='pendiente'""", (pid,))
    if n:
        # El género se descuenta AQUÍ, al entrar en cocina, que es cuando el plato se elabora:
        # no al apuntarlo (todavía se puede quitar) ni al cobrarlo (para entonces ya se ha
        # comido). Si el almacén deja algún producto a cero, la carta se entera sola.
        almacen.consumir_pedido(pid, u["id"])
        await hub.emitir("kds", pedido_id=pid, nuevas=n)
        await hub.emitir("carta")
        await hub.emitir_publico("recogida")
        # A UN HILO, y es importante: `imprimir_por_estacion` abre un socket con hasta tres
        # segundos de espera por estación, y antes resuelve el nombre de la máquina, que no tiene
        # reloj ninguno. Corriendo sobre el bucle de eventos, una impresora que traga paquetes sin
        # contestar no bloquea solo esta petición: bloquea el SERVICIO ENTERO —el KDS, los demás
        # camareros, el monitor de la barra— hasta que se cansa. `db.conn()` abre una conexión
        # nueva por llamada y no guarda nada en el hilo, así que desde aquí es seguro.
        impresion = await asyncio.to_thread(imprimir_por_estacion, pid, van_ahora)
    else:
        impresion = []
    # El resultado de la impresión viaja con la respuesta, no se queda en un registro que nadie
    # mira: si la impresora de la plancha no contesta, quien acaba de mandar la comanda es el único
    # que puede ir a mirarla. Y si falla, la comanda está igualmente en pantalla y en la base.
    return {**pedido_completo(pid), "impresion": impresion}




@router.post("/api/pedidos/{pid}/cobrar")
async def cobrar(pid: int, d: Cobro, u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    if d.metodo not in ("efectivo", "tarjeta", "bizum"):
        raise HTTPException(422, "Método de pago no válido")
    p = pedido_completo(pid)
    total = p["total_cent"]
    if total == 0:
        raise HTTPException(409, "El pedido está vacío")
    if any(l["estado"] == "pendiente" for l in p["lineas"]):
        raise HTTPException(409, "Hay líneas sin enviar a cocina")
    if p["pagado_cent"]:
        raise HTTPException(409, "El pedido tiene pagos parciales: usa /pagos")
    cambio = None
    if d.metodo == "efectivo":
        if d.entregado_cent is None or d.entregado_cent < total:
            raise HTTPException(422, "Importe entregado insuficiente")
        cambio = d.entregado_cent - total
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO pagos (pedido_id, metodo, importe_cent, entregado_cent, cambio_cent)
                       VALUES (%s,%s,%s,%s,%s)""", (pid, d.metodo, total, d.entregado_cent, cambio))
        cur.execute("UPDATE pedidos SET estado='cobrado', cerrado_en=NOW() WHERE id=%s", (pid,))
    # El cajón se abre con el cobro en efectivo y SOLO con el efectivo: con tarjeta no hay dinero
    # que meter, y un cajón que se abre en cada cobro acaba quedándose abierto toda la tarde.
    cajon = await _cajon_del_cobro(u, pid, d.metodo)
    await hub.emitir("mesas")
    await hub.emitir("kds")
    await hub.emitir_publico("recogida")
    return {**pedido_completo(pid), "cajon": cajon}




@router.post("/api/pedidos/{pid}/anular")
async def anular(pid: int, u: dict = Depends(exige("camarero", "cocina", "encargado"))):
    """Un pedido se puede tirar desde cualquier pantalla: la cocina es la primera que ve que
    esa comanda no tenia que haber entrado."""
    exigir_abierto(pid)
    previo = pedido_completo(pid)          # para la auditoría: lo que había antes de tirarlo
    q("UPDATE lineas_pedido SET estado='anulada' WHERE pedido_id=%s AND estado NOT IN ('servida')", (pid,))
    q("UPDATE pedidos SET estado='anulado', cerrado_en=NOW() WHERE id=%s", (pid,))
    auditoria.apuntar(u, auditoria.PEDIDO_ANULADO, "pedidos", pid,
                      antes=auditoria.euros(previo["total_cent"]), despues="anulado",
                      detalle=f"{previo['mesa'] or previo['tipo']}: "
                              f"{len(previo['lineas'])} línea(s)")
    # Lo que llegó a pasar por cocina vuelve al almacén; lo que se quitó antes de enviarlo nunca
    # gastó nada, así que devolverlo inventaría género que no existe.
    almacen.devolver_pedido(pid, u["id"])
    await hub.emitir("carta")
    await hub.emitir("mesas")
    await hub.emitir("kds")
    await hub.emitir_publico("recogida")
    return {"ok": True}




@router.get("/api/pedidos/{pid}/grupo")
def ver_grupo(pid: int, u: dict = Depends(exige("camarero", "encargado"))):
    return comensales.listar(pid)




@router.post("/api/pedidos/{pid}/grupo", status_code=201)
async def sentar_comensal(pid: int, d: NuevoComensal,
                          u: dict = Depends(exige("camarero", "encargado"))):
    exigir_abierto(pid)
    c = comensales.sentar(pid, d.sitio, d.nombre)
    await hub.emitir("mesas")
    return c




@router.patch("/api/grupo/{cid}")
async def renombrar_comensal(cid: int, d: NombreComensal,
                             u: dict = Depends(exige("camarero", "encargado"))):
    c = comensales.renombrar(cid, d.nombre)
    await hub.emitir("mesas")
    return c




@router.delete("/api/grupo/{cid}")
async def levantar_comensal(cid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Se levanta de la mesa. Lo que pidió pasa a ser «de la mesa»: alguien se lo ha comido."""
    comensales.levantar(cid)
    await hub.emitir("mesas")
    return {"id": cid, "levantado": True}




@router.patch("/api/lineas/{lid}/comensal")
async def cambiar_dueno_de_linea(lid: int, d: DuenoDeLinea,
                                 u: dict = Depends(exige("camarero", "encargado"))):
    """«Eso es mío»: mover un plato de una cuenta a otra, o dejarlo de la mesa."""
    r = comensales.mover_linea(lid, d.comensal_id)
    await hub.emitir("mesas")
    return r


@router.post("/api/pedidos/{pid}/pagos", status_code=201)
async def anadir_pago(pid: int, d: NuevoPago, u: dict = Depends(exige("camarero", "encargado"))):
    """Un pedido admite varios pagos: por líneas, por partes iguales o a importe libre.

    El pedido se cierra solo cuando lo pagado alcanza el total.
    """
    exigir_abierto(pid)
    if d.metodo not in ("efectivo", "tarjeta", "bizum"):
        raise HTTPException(422, "Método de pago no válido")
    p = pedido_completo(pid)
    if any(l["estado"] == "pendiente" for l in p["lineas"]):
        raise HTTPException(409, "Hay líneas sin enviar a cocina")
    if p["pendiente_cent"] <= 0:
        raise HTTPException(409, "El pedido ya está pagado")

    lineas = []
    if d.lineas:
        por_id = {l["id"]: l for l in p["lineas"]}
        for lid in d.lineas:
            l = por_id.get(lid)
            if not l:
                raise HTTPException(404, f"La línea {lid} no es de este pedido")
            if l["estado"] == "anulada":
                raise HTTPException(409, "Hay líneas anuladas en la selección")
            if l["pago_id"]:
                raise HTTPException(409, f"La línea {lid} ya estaba pagada")
            lineas.append(l)
        importe = sum(l["cantidad"] * l["precio_cent"] for l in lineas)
    elif d.importe_cent is not None:
        importe = d.importe_cent
    else:
        importe = p["pendiente_cent"]
    if importe <= 0:
        raise HTTPException(422, "El importe debe ser mayor que cero")
    if importe > p["pendiente_cent"]:
        raise HTTPException(422, "El importe supera lo que queda por pagar")

    _registrar_pago(pid, d.metodo, importe, [l["id"] for l in lineas], d.concepto,
                    d.entregado_cent)
    cajon = await _cajon_del_cobro(u, pid, d.metodo)
    await hub.emitir("mesas")
    await hub.emitir_publico("mostrador")      # lo que queda por pagar cambia en la barra
    return {**pedido_completo(pid), "cajon": cajon}




@router.get("/api/pedidos/{pid}/cuenta")
def ver_cuenta(pid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Cómo queda la cuenta si cada uno paga lo suyo: qué debe cada comensal ahora mismo."""
    return cuenta.resumen(pid)




@router.get("/api/pedidos/{pid}/reparto")
def ver_reparto(pid: int, partes: int = 2, u: dict = Depends(exige("camarero", "encargado"))):
    """Lo que sale a cada uno si se divide a partes iguales lo que queda por pagar."""
    return cuenta.partes_iguales(pid, partes)




@router.post("/api/pedidos/{pid}/grupo/{cid}/cobrar", status_code=201)
async def cobrar_a_comensal(pid: int, cid: int, d: CobroDeComensal,
                            u: dict = Depends(exige("camarero", "encargado"))):
    """Le cobra a uno lo suyo (y su parte de lo compartido, si se quiere).

    Al último que queda se le cobra el pendiente exacto, para que lo cobrado sume la cuenta.
    """
    exigir_abierto(pid)
    if d.metodo not in ("efectivo", "tarjeta", "bizum"):
        raise HTTPException(422, "Método de pago no válido")
    p = pedido_completo(pid)
    if any(l["estado"] == "pendiente" for l in p["lineas"]):
        raise HTTPException(409, "Hay líneas sin enviar a cocina")
    plan = cuenta.cobro_de(pid, cid, d.con_compartido)
    pago_id = _registrar_pago(pid, d.metodo, plan["importe_cent"], plan["lineas"],
                              plan["concepto"], d.entregado_cent, comensal_id=cid)
    cajon = await _cajon_del_cobro(u, pid, d.metodo)
    await hub.emitir("mesas")
    return {"pago_id": pago_id, "importe_cent": plan["importe_cent"],
            "concepto": plan["concepto"], "cuenta": cuenta.resumen(pid), "cajon": cajon}




@router.get("/api/pagos/{pago_id}/documento")
def documento_de_pago(pago_id: int, u: dict = Depends(exige("camarero", "encargado"))):
    """El ticket de un pago suelto: lo que se llevó esa persona y lo que puso."""
    d = cuenta.documento_de_pago(pago_id)
    iva_pct = int(ajustes_dict().get("iva_pct", 10))
    importe = d["pago"]["importe_cent"]
    base = round(importe / (1 + iva_pct / 100))
    return {**d, "local": ajustes_dict(), "iva_pct": iva_pct,
            "base_cent": base, "iva_cent": importe - base}




@router.delete("/api/pedidos/{pid}/pagos/{pago_id}")
async def anular_pago(pid: int, pago_id: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Solo se deshace mientras el pedido siga abierto (error de caja reciente)."""
    exigir_abierto(pid)
    g = q1("""SELECT id, metodo, importe_cent, concepto FROM pagos
              WHERE id=%s AND pedido_id=%s""", (pago_id, pid))
    if not g:
        raise HTTPException(404, "Pago no encontrado")
    ya = facturacion.de_pago(pago_id)
    if ya:
        # Un cobro con factura emitida ya no es un error de caja: es un documento en la serie
        # fiscal. Borrarlo dejaría un número sin operación detrás, que es justo lo que no se puede
        # hacer. Se rectifica la factura, no se borra el cobro.
        raise HTTPException(409, f"Ese cobro ya tiene la factura {ya['numero_completo']}: "
                                 "hay que rectificarla, no borrar el pago")
    q("UPDATE lineas_pedido SET pago_id=NULL WHERE pago_id=%s", (pago_id,))
    q("DELETE FROM pagos WHERE id=%s", (pago_id,))
    auditoria.apuntar(u, auditoria.PAGO_ANULADO, "pagos", pago_id,
                      antes=auditoria.euros(g["importe_cent"]), despues="deshecho",
                      detalle=f"pedido {pid}, {g['metodo']}"
                              + (f": {g['concepto']}" if g["concepto"] else ""))
    await hub.emitir("mesas")
    return pedido_completo(pid)
