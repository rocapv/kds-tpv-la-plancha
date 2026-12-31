"""Rutas: caja.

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
from .nucleo import _hoy, ajustes_dict, arqueo_dia, estado_caja, hub, pedido_completo

router = APIRouter()


# La numeración, el plazo y la regla de «una por cabeza o una de todos» viven en `facturacion.py`,
# porque las comparten el TPV y el teléfono del cliente. Dos implementaciones de una serie fiscal
# es como se acaba teniendo dos facturas con el mismo número.
def factura_completa(fid: int):
    """La factura como la ve la sala: el documento y el pedido entero detrás."""
    f = facturacion.fila(fid)
    f["local"] = ajustes_dict()
    f["pedido"] = pedido_completo(f["pedido_id"])
    return f




@router.post("/api/pedidos/{pid}/factura", status_code=201)
def emitir_factura(pid: int, d: DatosFactura, u: dict = Depends(exige("camarero", "encargado"))):
    """La factura de la cuenta entera. La de siempre, con una puerta nueva al final.

    Si la operación es de un día ya cerrado, sigue emitiéndose —el reglamento obliga a expedirla
    cuando el cliente la pide— pero deja de ser un botón de camarero: cambia un arqueo que alguien
    dio por bueno, así que lo firma el encargado y el documento lleva las dos fechas.
    """
    p = pedido_completo(pid)
    if p["estado"] != "cobrado":
        raise HTTPException(409, "Solo se factura un pedido cobrado")
    plazo = facturacion.plazo(p["cerrado_en"])
    if not plazo["abierto"] and not q1("SELECT id FROM facturas WHERE pedido_id=%s", (pid,)):
        if not u["gestion"]:
            raise HTTPException(403, f"{plazo['motivo']}: una factura de un día cerrado la emite "
                                     "el encargado, porque mueve el arqueo de aquel día")
    f = facturacion.emitir(pedido_id=pid, total_cent=p["total_cent"],
                           operacion_en=p["cerrado_en"], tipo=d.tipo,
                           nif=d.cliente_nif, nombre=d.cliente_nombre,
                           direccion=d.cliente_direccion, pedida_por="local")
    return factura_completa(f["id"])




@router.post("/api/pagos/{pago_id}/factura", status_code=201)
def emitir_factura_de_pago(pago_id: int, d: DatosFactura,
                           u: dict = Depends(exige("camarero", "encargado"))):
    """La factura de **un cobro suelto**: lo que puso esa persona, no lo que cenó la mesa.

    Es el hermano fiscal del ticket individual que ya existía. Se puede emitir con la mesa todavía
    abierta, porque para quien ya ha pagado la operación está terminada.
    """
    g = q1("""SELECT p.id, p.pedido_id, p.importe_cent, p.pagado_en, p.concepto
              FROM pagos p WHERE p.id=%s""", (pago_id,))
    if not g:
        raise HTTPException(404, "Ese pago no existe")
    plazo = facturacion.plazo(g["pagado_en"])
    if not plazo["abierto"] and not facturacion.de_pago(pago_id) and not u["gestion"]:
        raise HTTPException(403, f"{plazo['motivo']}: una factura de un día cerrado la emite "
                                 "el encargado, porque mueve el arqueo de aquel día")
    f = facturacion.emitir(pedido_id=g["pedido_id"], pago_id=pago_id,
                           total_cent=g["importe_cent"], operacion_en=g["pagado_en"],
                           tipo=d.tipo, nif=d.cliente_nif, nombre=d.cliente_nombre,
                           direccion=d.cliente_direccion, pedida_por="local")
    # `pedido` (que viene en `factura_completa`) lleva TODAS las líneas de la mesa; esta factura es
    # de un cobro. Para imprimirla hace falta el detalle de ese cobro y cuadrado con su importe,
    # que es justo lo que devuelve `publica()`.
    return {**factura_completa(f["id"]), "documento": facturacion.publica(f)}




@router.get("/api/cobros")
def cobros(fecha: str | None = None, u: dict = Depends(exige("camarero", "encargado"))):
    """Pedidos cobrados de un día, con su factura si ya se emitió.

    El `pago_id=0` del JOIN no es un detalle: desde que hay factura por cabeza, un pedido puede
    tener cuatro, y sin esa condición la lista de cobros mostraría el mismo ticket cuatro veces.
    Las de cabeza se cuentan aparte, para que el camarero vea por qué no puede hacer una de todos.
    """
    dia = fecha or datetime.now().strftime("%Y-%m-%d")
    return q("""SELECT p.id, p.tipo, p.cliente, p.cerrado_en, m.nombre AS mesa, e.nombre AS camarero,
                       v.total_cent, f.id AS factura_id,
                       CONCAT(f.serie, f.ejercicio, '/', LPAD(f.numero, 5, '0')) AS numero_completo,
                       (SELECT COUNT(*) FROM facturas x
                         WHERE x.pedido_id=p.id AND x.pago_id<>0) AS facturas_por_cabeza
                FROM pedidos p
                JOIN v_totales_pedido v ON v.pedido_id=p.id
                JOIN empleados e ON e.id=p.empleado_id
                LEFT JOIN mesas m ON m.id=p.mesa_id
                LEFT JOIN facturas f ON f.pedido_id=p.id AND f.pago_id=0
                WHERE p.estado='cobrado' AND DATE(p.cerrado_en)=%s
                ORDER BY p.cerrado_en DESC""", (dia,))




@router.get("/api/facturas")
def listar_facturas(fecha: str | None = None, buscar: str | None = None, u: dict = Depends(exige("camarero", "encargado"))):
    donde, args = [], []
    if fecha:
        donde.append("DATE(f.emitida_en)=%s"); args.append(fecha)
    if buscar:
        donde.append("(f.cliente_nombre LIKE %s OR f.cliente_nif LIKE %s OR f.numero=%s)")
        args += [f"%{buscar}%", f"%{buscar}%", buscar if buscar.isdigit() else 0]
    sql = """SELECT f.*, CONCAT(f.serie, f.ejercicio, '/', LPAD(f.numero, 5, '0')) AS numero_completo,
                    m.nombre AS mesa, e.nombre AS camarero
             FROM facturas f JOIN pedidos p ON p.id=f.pedido_id
             LEFT JOIN mesas m ON m.id=p.mesa_id JOIN empleados e ON e.id=p.empleado_id"""
    if donde:
        sql += " WHERE " + " AND ".join(donde)
    return q(sql + " ORDER BY f.id DESC LIMIT 200", args)




@router.get("/api/facturas/{fid}")
def ver_factura(fid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """La factura para reimprimirla, sea de la cuenta entera o de un cobro suelto.

    `documento` es lo que se imprime: el detalle que corresponde a ESTA factura y cuadrado con su
    importe. Sin él, reimprimir la factura de un cobro sacaba las líneas de toda la mesa, que es
    un documento distinto del que se emitió.
    """
    return {**factura_completa(fid), "documento": facturacion.publica(fid)}




@router.get("/api/pedidos/{pid}/documento")
def documento_pedido(pid: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Datos que necesita la pantalla para pintar el ticket o la factura del pedido."""
    p = pedido_completo(pid)
    f = facturacion.de_pedido(pid)
    iva_pct = int(ajustes_dict().get("iva_pct", 10))
    base = round(p["total_cent"] / (1 + iva_pct / 100))
    return {"pedido": p, "local": ajustes_dict(), "iva_pct": iva_pct,
            "base_cent": base, "iva_cent": p["total_cent"] - base,
            "factura": factura_completa(f["id"]) if f else None,
            # Las de cabeza no se pintan aquí (cada una es su propio documento), pero la pantalla
            # tiene que saber que existen para no ofrecer una factura de la cuenta entera.
            "facturas_por_cabeza": facturacion.del_pedido_por_cabezas(pid)}




@router.get("/api/arqueo")
def ver_caja(fecha: str | None = None, u: dict = Depends(exige("camarero", "encargado"))):
    return estado_caja(fecha or _hoy())




@router.post("/api/arqueo/apertura", status_code=201)
async def abrir_caja(d: AperturaCaja, u: dict = Depends(exige("encargado"))):
    """Declara el fondo de cambio con el que empieza el servicio."""
    dia = _hoy()
    if arqueo_dia(dia):
        raise HTTPException(409, "La caja de hoy ya está abierta")
    q("INSERT INTO arqueos (fecha, fondo_cent, abierto_por) VALUES (%s,%s,%s)",
      (dia, d.fondo_cent, u["id"]))
    # Al declarar el fondo hay que meterlo en el cajón, así que el cajón se abre, y queda apuntado
    # CONTESTE O NO el hardware: lo auditable es que se pidió abrirlo (`comanda.abrir_y_apuntar`).
    await asyncio.to_thread(comanda.abrir_y_apuntar, u, "apertura de caja")
    await hub.emitir("caja")
    return estado_caja(dia)




@router.post("/api/arqueo/movimientos", status_code=201)
async def anotar_movimiento(d: MovimientoCaja, u: dict = Depends(exige("camarero", "encargado"))):
    """Efectivo que entra o sale del cajón sin ser una venta (proveedor, cambio, banco)."""
    if d.tipo not in ("entrada", "salida"):
        raise HTTPException(422, "El movimiento es 'entrada' o 'salida'")
    a = arqueo_dia(_hoy())
    if not a:
        raise HTTPException(409, "No hay caja abierta: ábrela declarando el fondo")
    if a["estado"] == "cerrado":
        raise HTTPException(409, "La caja del día ya está cerrada")
    q("""INSERT INTO movimientos_caja (arqueo_id, tipo, importe_cent, motivo, empleado_id)
         VALUES (%s,%s,%s,%s,%s)""", (a["id"], d.tipo, d.importe_cent, d.motivo.strip(), u["id"]))
    # Esto es, literalmente, el caso de uso del botón de abrir el cajón: dinero que entra o sale sin
    # ser una venta. Así que lo abre y lo apunta igual que los demás. Antes no hacía ni lo uno ni lo
    # otro, y el camarero anotaba el movimiento con el cajón cerrado para luego pulsar otro botón y
    # teclear el mismo motivo por segunda vez.
    cajon = await asyncio.to_thread(comanda.abrir_y_apuntar, u,
                                    f"{d.tipo} de caja: {d.motivo.strip()}")
    await hub.emitir("caja")
    return {**estado_caja(_hoy()), "cajon": cajon}




@router.delete("/api/arqueo/movimientos/{mid}")
async def borrar_movimiento(mid: int, u: dict = Depends(exige("encargado"))):
    m = q1("""SELECT mc.id, mc.tipo, mc.importe_cent, mc.motivo, a.estado
              FROM movimientos_caja mc JOIN arqueos a ON a.id=mc.arqueo_id
              WHERE mc.id=%s""", (mid,))
    if not m:
        raise HTTPException(404, "Movimiento no encontrado")
    if m["estado"] == "cerrado":
        raise HTTPException(409, "La caja de ese día ya está cerrada")
    q("DELETE FROM movimientos_caja WHERE id=%s", (mid,))
    auditoria.apuntar(u, auditoria.MOVIMIENTO_BORRADO, "movimientos_caja", mid,
                      antes=f"{m['tipo']} {auditoria.euros(m['importe_cent'])}", despues="borrado",
                      detalle=m["motivo"])
    await hub.emitir("caja")
    return estado_caja(_hoy())




@router.post("/api/arqueo/cierre")
async def cerrar_caja(d: CierreCaja, forzar: bool = False, u: dict = Depends(exige("encargado"))):
    """Cierre Z: cuenta el cajón, calcula el descuadre y firma el día. No tiene vuelta atrás."""
    dia = _hoy()
    est = estado_caja(dia)
    a = est["arqueo"]
    if not a:
        raise HTTPException(409, "No hay caja abierta hoy")
    if a["estado"] == "cerrado":
        raise HTTPException(409, f"La caja de hoy ya se cerró ({a['numero_z']})")
    if est["pedidos_abiertos"] and not forzar:
        ids = ", ".join("#" + str(p["id"]) for p in est["pedidos_abiertos"])
        raise HTTPException(409, f"Hay pedidos sin cobrar ({ids}): cóbralos o anúlalos antes de cerrar")
    if d.recuento:
        suma = sum(int(valor) * int(n) for valor, n in d.recuento.items())
        if suma != d.contado_cent:
            raise HTTPException(422, f"El recuento suma {suma / 100:.2f} € y el efectivo contado es "
                                     f"{d.contado_cent / 100:.2f} €")
    if d.retirada_cent > d.contado_cent:
        raise HTTPException(422, "No se puede retirar más efectivo del que hay en el cajón")
    ejercicio = datetime.now().year
    with conn() as c, c.cursor() as cur:
        cur.execute("SELECT COALESCE(MAX(z_numero), 0) + 1 AS n FROM arqueos WHERE z_ejercicio=%s FOR UPDATE",
                    (ejercicio,))
        numero = cur.fetchone()["n"]
        cur.execute("""UPDATE arqueos SET estado='cerrado', z_ejercicio=%s, z_numero=%s,
                         contado_cent=%s, esperado_cent=%s, diferencia_cent=%s,
                         ventas_efectivo_cent=%s, ventas_total_cent=%s, tickets=%s,
                         retirada_cent=%s, recuento=%s, notas=%s, cerrado_por=%s, cerrado_en=NOW()
                       WHERE id=%s AND estado='abierto'""",
                    (ejercicio, numero, d.contado_cent, est["esperado_cent"],
                     d.contado_cent - est["esperado_cent"], est["ventas_efectivo_cent"],
                     est["ventas_total_cent"], est["tickets"], d.retirada_cent,
                     json.dumps(d.recuento) if d.recuento else None,
                     (d.notas or "").strip() or None, u["id"], a["id"]))
        if cur.rowcount != 1:
            raise HTTPException(409, "La caja se ha cerrado desde otra pantalla")
    # Para contar el cajón hay que abrirlo, y tampoco hay cobro detrás. Va DESPUÉS del cierre y no
    # antes: si el cierre falla, el cajón no se ha abierto.
    await asyncio.to_thread(comanda.abrir_y_apuntar, u, f"cierre Z {ejercicio}/{numero}")
    await hub.emitir("caja")
    return estado_caja(dia)




@router.get("/api/arqueos")
def listar_arqueos(desde: str | None = None, hasta: str | None = None,
                   u: dict = Depends(exige("encargado"))):
    """Histórico de cierres: para ver si el descuadre es un día suelto o una costumbre."""
    donde, args = [], []
    if desde:
        donde.append("a.fecha >= %s")
        args.append(desde)
    if hasta:
        donde.append("a.fecha <= %s")
        args.append(hasta)
    filtro = ("WHERE " + " AND ".join(donde)) if donde else ""
    return q(f"""SELECT a.id, a.fecha, a.estado, a.fondo_cent, a.contado_cent, a.esperado_cent,
                        a.diferencia_cent, a.ventas_total_cent, a.tickets, a.retirada_cent,
                        a.cerrado_en, ec.nombre AS cerrado_por_nombre,
                        CASE WHEN a.z_numero IS NULL THEN NULL
                             ELSE CONCAT('Z', a.z_ejercicio, '/', LPAD(a.z_numero, 5, '0')) END AS numero_z
                 FROM arqueos a LEFT JOIN empleados ec ON ec.id=a.cerrado_por
                 {filtro} ORDER BY a.fecha DESC LIMIT 60""", args)




@router.get("/api/arqueo/{aid}")
def ver_arqueo(aid: int, u: dict = Depends(exige("encargado"))):
    a = q1("SELECT fecha FROM arqueos WHERE id=%s", (aid,))
    if not a:
        raise HTTPException(404, "Arqueo no encontrado")
    return estado_caja(a["fecha"].strftime("%Y-%m-%d"))
