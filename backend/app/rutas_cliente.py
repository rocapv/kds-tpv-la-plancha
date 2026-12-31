"""Rutas: cliente.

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
from .nucleo import _a_cocina, _ajuste_local, _cliente_puede_pedir, _empleado_de_guardia, _qr_svg, _registrar_pago, _secreto_de_pantalla, ajustes_dict, empleado, hub, pedido_completo, yo

router = APIRouter()




@router.get("/api/publico/local")
def publico_local():
    a = ajustes_dict()
    return {"nombre": a.get("local_nombre"), "mensaje": a.get("cliente_mensaje", ""),
            "pedidos": _cliente_puede_pedir()}




@router.get("/api/publico/alergenos")
def publico_alergenos():
    """Leyenda de alérgenos: icono, nombre y gravedad. El protocolo de actuación NO sale aquí:
    eso es para el personal, no para la carta del cliente."""
    return q("SELECT clave, nombre, icono, gravedad FROM alergenos ORDER BY orden, clave")




@router.get("/api/publico/carta")
def publico_carta():
    """La carta tal y como la ve un cliente: sin estación, sin bajas y sin nada interno."""
    cats = q("SELECT id, nombre, color FROM categorias WHERE activa ORDER BY orden, id")
    prods = q("""SELECT id, categoria_id, nombre, precio_cent, alergenos, disponible, foto
                 FROM productos WHERE activo ORDER BY categoria_id, orden, id""")
    marcas = {}
    for r in q("""SELECT pa.producto_id, pa.alergeno FROM producto_alergenos pa"""):
        marcas.setdefault(r["producto_id"], []).append(r["alergeno"])
    for p in prods:
        p["alergeno_claves"] = marcas.get(p["id"], [])
        # El mismo `foto_url` que ya recibe el personal en /api/catalogo. Faltaba aquí, y por eso
        # el cliente —el único que de verdad mira fotos— era justo quien no las veía: hoy ningún
        # producto del local tiene foto subida, así que la carta del móvil salía entera sin
        # imágenes mientras el TPV sí dibujaba cada plato. La ilustración la genera el servidor
        # (`/api/productos/{id}/foto.svg`, público y estable por nombre) y una foto de verdad la
        # sustituye en cuanto alguien la suba.
        p["foto_url"] = p.get("foto") or f"/api/productos/{p['id']}/foto.svg"
    for c in cats:
        c["productos"] = [p for p in prods if p["categoria_id"] == c["id"]]
    return [c for c in cats if c["productos"]]




@router.get("/api/publico/destacados")
def publico_destacados():
    """Lo que el local quiere enseñar primero: los más vendidos de los últimos días que
    además estén disponibles hoy. Sin nada que configurar a mano."""
    filas = q("""SELECT pr.id, pr.nombre, pr.precio_cent, pr.foto, c.nombre AS categoria, c.color,
                        SUM(l.cantidad) AS unidades
                 FROM lineas_pedido l
                 JOIN productos pr ON pr.id=l.producto_id
                 JOIN categorias c ON c.id=pr.categoria_id
                 JOIN pedidos p ON p.id=l.pedido_id
                 WHERE p.estado='cobrado' AND p.cerrado_en >= NOW() - INTERVAL 7 DAY
                   AND pr.activo AND pr.disponible AND c.activa
                 GROUP BY pr.id ORDER BY unidades DESC LIMIT 6""")
    if not filas:
        filas = q("""SELECT pr.id, pr.nombre, pr.precio_cent, pr.foto, c.nombre AS categoria, c.color,
                            0 AS unidades
                     FROM productos pr JOIN categorias c ON c.id=pr.categoria_id
                     WHERE pr.activo AND pr.disponible AND c.activa ORDER BY pr.orden, pr.id LIMIT 6""")
    for p in filas:
        p["foto_url"] = p.get("foto") or f"/api/productos/{p['id']}/foto.svg"
    return filas




@router.get("/api/publico/mesas")
def publico_mesas():
    """Solo nombres, para que el cliente diga dónde está sentado si el QR no lo trae."""
    return q("SELECT id, nombre, zona FROM mesas ORDER BY zona, id")




@router.get("/api/publico/mostrador/{mesa_id}")
def publico_mostrador(mesa_id: int):
    """La cuenta en curso de una mesa, para el monitor de la barra (mejora 8).

    Es de **solo lectura y sin sesión**, como la pantalla de recogida: el monitor cuelga de la
    pared y nadie va a teclear un PIN en él cada mañana. Lo que lo protege es lo mismo que a
    aquella, la guarda de red: el servicio solo atiende a la red del local (`app/red.py`).

    Y, como la factura del cliente, **no lleva nada de dentro**: ni camarero, ni estación de
    cocina, ni identificadores de línea. Quien está delante de este monitor ya ve lo que ha pedido;
    lo que no tiene por qué ver es el parte de trabajo del local.
    """
    mesa = q1("SELECT id, nombre FROM mesas WHERE id=%s", (mesa_id,))
    if not mesa:
        raise HTTPException(404, "Esa mesa no existe")
    abierto = q1("SELECT id FROM pedidos WHERE mesa_id=%s AND estado='abierto'", (mesa_id,))
    if not abierto:
        return {"mesa": mesa["nombre"], "abierta": False, "lineas": [],
                "total_cent": 0, "pagado_cent": 0, "pendiente_cent": 0,
                "local": _ajuste_local()}
    p = pedido_completo(abierto["id"])
    lineas = [{"cantidad": l["cantidad"], "producto": l["producto"],
               "precio_cent": l["precio_cent"],
               "importe_cent": l["cantidad"] * l["precio_cent"],
               "modificadores": [m["nombre"] for m in l.get("modificadores") or []]}
              for l in p["lineas"] if l["estado"] != "anulada"]
    return {"mesa": mesa["nombre"], "abierta": True, "lineas": lineas,
            "total_cent": p["total_cent"], "pagado_cent": p["pagado_cent"],
            "pendiente_cent": p["pendiente_cent"], "local": _ajuste_local()}




@router.post("/api/publico/solicitudes", status_code=201)
async def publico_solicitar(d: Solicitud, request: Request):
    if not _cliente_puede_pedir():
        raise HTTPException(409, "Ahora mismo no se admiten pedidos desde la mesa")
    if d.mesa_id and not q1("SELECT id FROM mesas WHERE id=%s", (d.mesa_id,)):
        raise HTTPException(404, "Esa mesa no existe")
    # Freno sencillo contra el niño que se aburre pulsando: 3 solicitudes por mesa sin resolver.
    if d.mesa_id:
        abiertas = q1("""SELECT COUNT(*) n FROM solicitudes
                         WHERE mesa_id=%s AND estado='pendiente'""", (d.mesa_id,))["n"]
        if abiertas >= 3:
            raise HTTPException(429, "Ya hay pedidos de esta mesa esperando confirmación")

    lineas = []
    for l in d.lineas:
        pr = q1("""SELECT id, nombre, precio_cent, disponible FROM productos
                   WHERE id=%s AND activo""", (l.producto_id,))
        if not pr:
            raise HTTPException(404, "Ese producto ya no está en la carta")
        if not pr["disponible"]:
            raise HTTPException(409, f"{pr['nombre']} está agotado")
        lineas.append((l, pr))

    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO solicitudes (mesa_id, cliente, nota, origen_ip)
                       VALUES (%s,%s,%s,%s)""",
                    (d.mesa_id, (d.cliente or "").strip() or None, d.nota,
                     request.client.host if request.client else None))
        sid = cur.lastrowid
        for l, _ in lineas:
            cur.execute("""INSERT INTO solicitud_lineas (solicitud_id, producto_id, cantidad, notas)
                           VALUES (%s,%s,%s,%s)""", (sid, l.producto_id, l.cantidad, l.notas))
    await hub.emitir("solicitudes", solicitud_id=sid)          # suena en el TPV
    total = sum(l.cantidad * pr["precio_cent"] for l, pr in lineas)
    return {"id": sid, "estado": "pendiente", "total_cent": total,
            "lineas": [{"nombre": pr["nombre"], "cantidad": l.cantidad,
                        "precio_cent": pr["precio_cent"]} for l, pr in lineas]}




@router.get("/api/publico/solicitudes/{sid}")
def publico_estado_solicitud(sid: int):
    """Lo que el cliente puede seguir desde su teléfono: su propia comanda y nada más."""
    s = q1("""SELECT s.id, s.estado, s.pedido_id, s.creada_en, m.nombre AS mesa
              FROM solicitudes s LEFT JOIN mesas m ON m.id=s.mesa_id WHERE s.id=%s""", (sid,))
    if not s:
        raise HTTPException(404, "No encuentro ese pedido")
    s["lineas"] = q("""SELECT sl.cantidad, sl.notas, p.nombre, p.precio_cent
                       FROM solicitud_lineas sl JOIN productos p ON p.id=sl.producto_id
                       WHERE sl.solicitud_id=%s""", (sid,))
    s["total_cent"] = sum(l["cantidad"] * l["precio_cent"] for l in s["lineas"])
    if s["pedido_id"]:
        cocina = q("""SELECT estado, COUNT(*) n FROM lineas_pedido
                      WHERE pedido_id=%s AND estado<>'anulada' GROUP BY estado""", (s["pedido_id"],))
        s["cocina"] = {c["estado"]: c["n"] for c in cocina}
    return s




def _guardar_solicitud(visita: dict | None, mesa_id: int | None, cliente: str | None,
                       nota: str | None, lineas: list[dict], ip: str | None,
                       motivo: str | None, automatica: bool) -> int:
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO solicitudes (mesa_id, visita_id, cliente, nota, origen_ip,
                                                motivo_retencion, automatica, estado)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (mesa_id, (visita or {}).get("visita_id"), cliente, nota, ip, motivo,
                     automatica, "aceptada" if automatica else "pendiente"))
        sid = cur.lastrowid
        for l in lineas:
            cur.execute("""INSERT INTO solicitud_lineas (solicitud_id, producto_id, cantidad, notas)
                           VALUES (%s,%s,%s,%s)""", (sid, l["id"], l["cantidad"], l["notas"]))
    return sid




@router.post("/api/publico/visita/pedido", status_code=201)
async def publico_pedir_desde_la_mesa(d: PedidoDeMesa, request: Request,
                                      v: dict = Depends(mesaqr.actual),
                                      yo: dict | None = Depends(clientes.cliente_opcional)):
    visita = mesaqr.estado(v["visita_id"])
    cfg = pedido_cliente.config()
    lineas = pedido_cliente.lineas_validadas(d.lineas)
    motivo = pedido_cliente.revisar(lineas, visita["mesa_id"], cfg)
    quien = v.get("alias") or (yo or {}).get("nombre")
    ip = request.client.host if request.client else None

    if motivo:
        sid = _guardar_solicitud(v, visita["mesa_id"], quien, d.nota, lineas, ip, motivo, False)
        await hub.emitir("solicitudes", solicitud_id=sid)     # suena en el TPV
        return {"estado": "esperando", "motivo": motivo, "solicitud_id": sid,
                "total_cent": sum(l["cantidad"] * l["precio_cent"] for l in lineas)}

    empleado = _empleado_de_guardia()
    if not empleado:
        raise HTTPException(503, "No hay nadie de guardia en el sistema; avisa a un camarero")
    pid = await _a_cocina(visita["mesa_id"], lineas, empleado, quien, visita["id"],
                          dispositivo=v["token"], alias=quien)
    sid = _guardar_solicitud(v, visita["mesa_id"], quien, d.nota, lineas, ip, None, True)
    q("UPDATE solicitudes SET pedido_id=%s, resuelta_en=NOW() WHERE id=%s", (pid, sid))
    await hub.emitir_publico("solicitud")
    return {"estado": "en cocina", "solicitud_id": sid, "pedido_id": pid,
            "total_cent": sum(l["cantidad"] * l["precio_cent"] for l in lineas)}




@router.get("/api/publico/visita/comanda")
def publico_comanda_de_la_mesa(v: dict = Depends(mesaqr.actual)):
    """Lo que lleva pedido esta mesa y cómo va, para el teléfono del cliente.

    Solo su mesa, y sin nada interno: ni estación de cocina, ni quién la atiende.
    """
    visita = mesaqr.estado(v["visita_id"])
    esperando = q("""SELECT s.id, s.motivo_retencion, s.creada_en
                     FROM solicitudes s
                     WHERE s.visita_id=%s AND s.estado='pendiente' ORDER BY s.creada_en""",
                  (visita["id"],))
    for s in esperando:
        s["lineas"] = q("""SELECT sl.cantidad, p.nombre, p.precio_cent
                           FROM solicitud_lineas sl JOIN productos p ON p.id=sl.producto_id
                           WHERE sl.solicitud_id=%s""", (s["id"],))
    rechazadas = q("""SELECT id, motivo_rechazo, resuelta_en FROM solicitudes
                      WHERE visita_id=%s AND estado='rechazada'
                        AND resuelta_en >= NOW() - INTERVAL 30 MINUTE""", (visita["id"],))
    lineas = []
    total = pagado = 0
    mio = None
    if visita["pedido_id"]:
        p = pedido_completo(visita["pedido_id"])
        total, pagado = p["total_cent"], p.get("pagado_cent", 0)
        for l in p["lineas"]:
            if l["estado"] == "anulada":
                continue
            lineas.append({"nombre": l["producto"], "cantidad": l["cantidad"],
                           "precio_cent": l["precio_cent"],
                           "estado": PARA_EL_CLIENTE.get(l["estado"], l["estado"])})
        # Lo que le toca a ESTE teléfono, para que la pantalla pueda ofrecerle pagar lo suyo con
        # una cifra y no con una promesa. Sale del mismo `resumen()` que usa el TPV, así que el
        # número que ve el cliente en el móvil y el que ve la camarera en la barra son el mismo.
        # Si este móvil no tiene comensal, aquí va `null` **a propósito**: sin platos a su nombre
        # no hay forma honrada de decirle cuánto es «lo suyo», y una pantalla que se lo inventa es
        # peor que una que reconoce que no lo sabe.
        yo = comensales.de_dispositivo(visita["pedido_id"], v["token"])
        if yo:
            r = cuenta.resumen(visita["pedido_id"])
            f = next((c for c in r["cuentas"] if c["comensal_id"] == yo["id"]), None)
            if f:
                mio = {"comensal_id": yo["id"], "nombre": f["nombre"] or v.get("alias"),
                       "suyo_cent": f["suyo_cent"], "compartido_cent": f["compartido_cent"],
                       "a_pagar_cent": f["a_pagar_cent"], "pagado": f["pagado"]}
    return {"mesa": visita["mesa"], "lineas": lineas, "total_cent": total,
            "pagado_cent": pagado, "saldo_cent": total - pagado, "mio": mio,
            "esperando": esperando, "rechazadas": rechazadas}




# Cómo se le cuenta a un cliente en qué va lo suyo. «Enviada» no significa nada para quien
# espera un plato; «en cola» sí.
PARA_EL_CLIENTE = {"pendiente": "apuntado", "enviada": "en cola", "preparando": "haciéndose",
                   "lista": "listo", "servida": "servido"}




@router.post("/api/publico/visita/pagar", status_code=201)
async def publico_pagar_lo_mio(d: PagoDesdeLaApp, v: dict = Depends(mesaqr.actual)):
    """El cliente salda su parte —o la mesa entera— desde su propio teléfono."""
    visita = mesaqr.estado(v["visita_id"])
    pid = visita["pedido_id"]
    if not pid:
        raise HTTPException(409, "Todavía no hay nada que pagar en esta mesa")

    p = pedido_completo(pid)
    # Aquí NO se llama a `exigir_abierto()` aunque haga esta misma comprobación: lo que dice es
    # «El pedido está cobrado», que es la jerga del TPV. Quien lee esto es un cliente con el
    # teléfono en la mano, y lo que necesita saber es que su cuenta ya está saldada.
    if p["estado"] != "abierto":
        raise HTTPException(409, "Esta cuenta ya está pagada" if p["estado"] == "cobrado"
                            else "Esta cuenta ya no está abierta; avisa a un camarero")
    # Una línea «pendiente» es algo que el camarero ha apuntado en el TPV y aún no ha mandado a
    # cocina. Cobrar con eso a medias deja la cuenta corta y al cliente convencido de que ya pagó.
    # El mensaje va en palabras de cliente: él no sabe qué es una línea pendiente.
    if any(l["estado"] == "pendiente" for l in p["lineas"]):
        raise HTTPException(409, "Hay algo sin confirmar todavía en tu mesa; avisa a un camarero")
    # Mesa abierta y sin nada apuntado: pasa cuando el camarero abre la mesa antes de tomar nota y
    # alguien toca «Pagar» mientras espera. El saldo es cero, pero decirle «ya está pagada» sería
    # mentirle —no ha pagado nada—, así que se le dice lo mismo que si no hubiera pedido.
    if p["total_cent"] <= 0:
        raise HTTPException(409, "Todavía no hay nada que pagar en esta mesa")
    if p["pendiente_cent"] <= 0:
        raise HTTPException(409, "Esta cuenta ya está pagada")

    if d.todo:
        # Paga la mesa entera: el importe es lo que falte y se marcan todas las líneas que
        # quedaran sueltas, igual que el «cobrar todo» del TPV.
        importe = p["pendiente_cent"]
        lineas = [l["id"] for l in p["lineas"] if l["estado"] != "anulada" and not l["pago_id"]]
        concepto, cid = "Pagado desde la app", None
    else:
        # Que este teléfono no tenga comensal significa que nunca pidió desde aquí: o se lo apuntó
        # el camarero, o solo ha picado de lo del centro. En ambos casos es una persona sentada de
        # verdad en esa mesa, así que se le da sitio y `cuenta.py` le asigna su parte de lo
        # compartido —su propio `resumen()` lo dice: cuentan también «los que no pidieron nada
        # propio pero están sentados». Se crea DESPUÉS de comprobar que hay algo pendiente, para
        # no dejarle al camarero una silla fantasma en la rejilla si no había nada que cobrar.
        mio = comensales.asegurar_para_dispositivo(pid, v["token"], v.get("alias"))
        cid = mio["id"]
        plan = cuenta.cobro_de(pid, cid, d.con_compartido)
        importe, lineas, concepto = plan["importe_cent"], plan["lineas"], plan["concepto"]

    pago_id = _registrar_pago(pid, "app", importe, lineas, concepto, None, comensal_id=cid)
    await hub.emitir("mesas")                  # la sala lo ve en el momento
    await hub.emitir_publico("cuenta")         # y los demás móviles de la mesa también
    saldo = cuenta.resumen(pid)
    return {"pago_id": pago_id, "importe_cent": importe, "concepto": concepto,
            "mesa": visita["mesa"], "saldo_cent": saldo["pendiente_cent"],
            "cuenta_saldada": saldo["pendiente_cent"] <= 0,
            "factura": _factura_automatica(pago_id, pid, v)}




def _factura_automatica(pago_id: int, pid: int, v: dict) -> dict | None:
    """«Factúrame siempre»: quien lo dejó puesto en su perfil no tiene que pedirla cada vez.

    Se factura **el cobro que acaba de hacer**, nunca la cuenta de la mesa. Aunque haya pagado él
    todo, lo que consta es lo que puso: así el automático no puede pisar la factura que pida otro
    comensal, y la regla de «una por cabeza o una de todos» no se rompe sin que nadie lo pida.

    Si algo falla, se calla y no se rompe el pago: el dinero ya está apuntado y una factura que no
    salió se puede pedir después. Devolver un 500 aquí le diría al cliente que su pago no ha ido.
    """
    if not v.get("cliente_id") or not facturacion.app_activa():
        return None
    try:
        perfil = clientes.perfil(v["cliente_id"])
        if not perfil.get("factura_auto") or not perfil.get("nif"):
            return None
        g = q1("SELECT importe_cent, pagado_en FROM pagos WHERE id=%s", (pago_id,))
        if not facturacion.plazo(g["pagado_en"])["abierto"]:
            return None
        f = facturacion.emitir(pedido_id=pid, pago_id=pago_id, total_cent=g["importe_cent"],
                               operacion_en=g["pagado_en"], tipo="completa", nif=perfil["nif"],
                               nombre=perfil.get("razon_social") or perfil.get("nombre"),
                               direccion=perfil.get("direccion"), pedida_por="app",
                               cliente_id=v["cliente_id"])
        return facturacion.publica(f)
    except HTTPException:
        return None




def _cobro_de_este_telefono(pid: int, token: str) -> dict:
    """El cobro que hizo este teléfono, buscado por su comensal.

    Dos pagos del mismo comensal es raro (pagar en dos veces) y no se resuelve a la ligera: la
    factura es de un cobro, así que si hay dos, decide un camarero.
    """
    yo = comensales.de_dispositivo(pid, token)
    if not yo:
        raise HTTPException(409, "Desde este teléfono no se ha pagado nada de esta mesa")
    pagos = q("""SELECT id, importe_cent, pagado_en FROM pagos
                 WHERE pedido_id=%s AND comensal_id=%s ORDER BY id""", (pid, yo["id"]))
    if not pagos:
        raise HTTPException(409, "Todavía no has pagado tu parte de esta mesa")
    if len(pagos) > 1:
        raise HTTPException(409, "Has pagado en dos veces; pídele la factura a un camarero")
    return pagos[0]




def _datos_fiscales(d: FacturaDesdeLaApp, v: dict) -> tuple[str, dict]:
    """Los datos que van en la factura, y si con ellos sale completa o simplificada.

    Sin NIF no hay factura completa, pero tampoco hay error: sale la simplificada, que es el ticket
    de siempre y es lo que necesita la mayoría. Pedirlo a gritos en un formulario de móvil, cuando
    casi nadie lo quiere, es la manera de que nadie lo use.
    """
    nif, nombre, direccion = d.nif, d.nombre, d.direccion
    if d.usar_mi_cuenta:
        if not v.get("cliente_id"):
            raise HTTPException(409, "Para usar tus datos hay que entrar con tu cuenta")
        p = clientes.perfil(v["cliente_id"])
        nif = nif or p.get("nif")
        nombre = nombre or p.get("razon_social") or p.get("nombre")
        direccion = direccion or p.get("direccion")
    datos = {"nif": (nif or "").strip() or None, "nombre": (nombre or "").strip() or None,
             "direccion": (direccion or "").strip() or None}
    tipo = "completa" if datos["nif"] and datos["nombre"] else "simplificada"
    return tipo, datos




@router.post("/api/publico/visita/factura", status_code=201)
def publico_pedir_factura(d: FacturaDesdeLaApp, v: dict = Depends(mesaqr.actual)):
    """«Quiero factura», desde la mesa.

    Mientras la caja del día siga abierta sale sola. Después no la emite la app —cambiaría un
    arqueo ya cerrado— pero la respuesta no es «no se puede»: es a qué teléfono o correo pedirla,
    porque el reglamento obliga al local a expedirla cuando el cliente la pide.
    """
    visita = mesaqr.estado(v["visita_id"])
    pid = visita["pedido_id"]
    if not pid:
        raise HTTPException(409, "En esta mesa todavía no hay nada que facturar")
    if d.alcance not in ("mio", "mesa"):
        raise HTTPException(422, "La factura es de tu cobro o de la cuenta entera")

    if d.alcance == "mesa":
        p = pedido_completo(pid)
        if p["estado"] != "cobrado":
            raise HTTPException(409, "La cuenta de la mesa todavía no está saldada")
        pago_id, total, cuando = facturacion.CUENTA_ENTERA, p["total_cent"], p["cerrado_en"]
    else:
        g = _cobro_de_este_telefono(pid, v["token"])
        pago_id, total, cuando = g["id"], g["importe_cent"], g["pagado_en"]

    ya = (facturacion.de_pedido(pid) if pago_id == facturacion.CUENTA_ENTERA
          else facturacion.de_pago(pago_id))
    if ya:
        return facturacion.publica(ya)          # pulsar dos veces no emite dos facturas

    plazo = facturacion.plazo(cuando)
    if not facturacion.app_activa() or not plazo["abierto"]:
        raise HTTPException(409, f"{plazo['motivo'] or 'Desde la app no se puede emitir ahora'}. "
                                 f"{plazo['como_pedirla']} y te la mandan: están obligados a "
                                 "hacerla si la pides.")
    tipo, datos = _datos_fiscales(d, v)
    f = facturacion.emitir(pedido_id=pid, pago_id=pago_id, total_cent=total, operacion_en=cuando,
                           tipo=tipo, pedida_por="app", cliente_id=v.get("cliente_id"), **datos)
    return facturacion.publica(f)




@router.get("/api/publico/visita/factura")
def publico_ver_factura(v: dict = Depends(mesaqr.actual)):
    """Qué factura hay de esta mesa, y si la app puede emitirla ahora.

    Lo consulta la pantalla antes de pintar el botón. `puedo_pedirla` no dice «la caja está
    abierta»: dice **que si pulsa, sale factura**. Un botón que contesta 409 es peor que no tener
    botón, así que aquí se comprueba también que haya algo que facturar (su cobro, o la cuenta
    saldada) y que la regla de «una por cabeza o una de todos» lo permita. `alcance_sugerido` es
    lo que tiene que mandar la pantalla, para que no tenga que repetir ese razonamiento en JS.
    """
    visita = mesaqr.estado(v["visita_id"])
    pid = visita["pedido_id"]
    if not pid:
        return {"mia": None, "de_la_mesa": None, "puedo_pedirla": False,
                "alcance_sugerido": None, "cuenta_saldada": False, "por_cabeza": 0,
                "motivo": "En esta mesa todavía no hay nada que facturar", "al_local": False,
                "plazo": facturacion.plazo(None)}
    mia, pague = None, False
    yo = comensales.de_dispositivo(pid, v["token"])
    if yo:
        for g in q("SELECT id FROM pagos WHERE pedido_id=%s AND comensal_id=%s", (pid, yo["id"])):
            pague = True
            f = facturacion.de_pago(g["id"])
            if f:
                mia = facturacion.publica(f)
    de_la_mesa = facturacion.de_pedido(pid)
    por_cabeza = facturacion.del_pedido_por_cabezas(pid)
    p = pedido_completo(pid)
    cobrado = p["estado"] == "cobrado"
    plazo = facturacion.plazo(p["cerrado_en"] if cobrado else datetime.now())
    # Con facturas por cabeza emitidas, la de la cuenta entera cobraría dos veces lo mismo; y al
    # revés. Es la misma regla que aplica `facturacion.emitir()`, dicha antes de pulsar.
    puedo_mio = pague and not mia and not de_la_mesa
    puedo_mesa = cobrado and not de_la_mesa and not por_cabeza
    en_plazo = bool(facturacion.app_activa() and plazo["abierto"])
    alcance = "mio" if puedo_mio else ("mesa" if puedo_mesa else None)
    # Y **por qué** no se puede, dicho por quien lo sabe. `al_local` separa dos «noes» que no se
    # parecen en nada: el del plazo -la app no, el local sí, y ahí va su teléfono- y el de la regla
    # de «una por cabeza o una de todos», donde enseñar el teléfono sería mandar a alguien a
    # reclamar algo que tampoco le van a hacer.
    al_local, motivo = False, None
    if alcance and not en_plazo:
        al_local, motivo = True, plazo["motivo"] or "Desde la app no se puede emitir ahora"
    elif not alcance and not (mia or de_la_mesa):
        if not pague and not cobrado:
            motivo = ("Todavía no has pagado nada. La factura se hace de lo que pagues tú, o de "
                      "la cuenta entera cuando esté saldada")
        elif por_cabeza:
            motivo = (f"En esta mesa ya hay {len(por_cabeza)} factura(s) de quien pagó su parte, "
                      "así que no puede hacerse además una de la cuenta entera")
        else:
            motivo = "Ahora mismo no hay nada que facturar en esta mesa"
    return {"mia": mia, "de_la_mesa": facturacion.publica(de_la_mesa) if de_la_mesa else None,
            "cuenta_saldada": cobrado, "plazo": plazo,
            "puedo_pedirla": bool(en_plazo and alcance),
            "alcance_sugerido": alcance if en_plazo else None,
            "motivo": motivo, "al_local": al_local,
            "por_cabeza": len(por_cabeza)}




@router.get("/api/publico/clientes/facturas")
def cliente_mis_facturas(yo: dict = Depends(clientes.cliente)):
    """Las facturas de esta cuenta de cliente, las suyas y nada más.

    Se filtra por `cliente_id`, no por NIF: dos personas de la misma empresa comparten el NIF y no
    tienen por qué ver la cena de la otra.
    """
    filas = q("""SELECT id FROM facturas WHERE cliente_id=%s
                 ORDER BY id DESC LIMIT 50""", (yo["id"],))
    return [facturacion.publica(f["id"]) for f in filas]




@router.get("/api/publico/clientes/facturas/{fid}")
def cliente_mi_factura(fid: int, yo: dict = Depends(clientes.cliente)):
    f = q1("SELECT id FROM facturas WHERE id=%s AND cliente_id=%s", (fid, yo["id"]))
    if not f:
        # 404 y no 403 a propósito: un 403 confirmaría que esa factura existe y es de otro.
        raise HTTPException(404, "Esa factura no es de esta cuenta")
    return facturacion.publica(f["id"])




def _url_de_mesa(request: Request, codigo: str) -> str:
    base = str(ajustes_dict().get("url_publica", "")).strip().rstrip("/")
    if not base:
        base = str(request.base_url).rstrip("/")
    return f"{base}/m/{codigo}"




@router.post("/api/pantalla/codigo")
def pantalla_codigo(request: Request, p: dict = Depends(_secreto_de_pantalla)):
    if not es_de_la_lan(request.client.host if request.client else None):
        raise HTTPException(403, "Las pantallas de mesa solo hablan desde la red del local")
    cfg = mesaqr.config()
    if not cfg["activo"]:
        raise HTTPException(409, "El pedido desde la mesa está desactivado")
    d = mesaqr.emitir(p, cfg)
    d["url"] = _url_de_mesa(request, d["codigo"])
    d["svg"] = _qr_svg(d["url"])
    return d




@router.get("/m/{codigo}")
def abrir_desde_la_mesa(codigo: str):
    """Lo que hay dentro del QR. Redirige a la carta con el código puesto, para que el cliente no
    tenga que teclear nada."""
    return RedirectResponse(f"/cliente.html?m={codigo}")




@router.post("/api/publico/mesa/canjear")
async def publico_canjear(d: Canje, yo: dict | None = Depends(clientes.cliente_opcional)):
    r = mesaqr.canjear(d.codigo, d.alias or (yo or {}).get("nombre"), (yo or {}).get("id"))
    await hub.emitir("visitas", visita_id=r["id"])
    return r




@router.post("/api/publico/mesa/unirse")
async def publico_unirse(d: Canje, yo: dict | None = Depends(clientes.cliente_opcional)):
    r = mesaqr.unirse(d.codigo, d.alias or (yo or {}).get("nombre"), (yo or {}).get("id"))
    await hub.emitir("visitas", visita_id=r["id"])
    return r




@router.get("/api/publico/visita")
def publico_visita(d: dict = Depends(mesaqr.actual)):
    return {**mesaqr.estado(d["visita_id"]), "alias": d["alias"]}




@router.post("/api/publico/visita/salir")
def publico_visita_salir(d: dict = Depends(mesaqr.actual)):
    """El teléfono se desengancha. La visita sigue: los demás siguen sentados."""
    q("DELETE FROM visita_dispositivos WHERE token=%s", (d["token"],))
    return {"hecho": True}




# ── La sala ──
@router.get("/api/visitas")
def listar_visitas(u: dict = Depends(exige("camarero", "encargado"))):
    return mesaqr.listar_activas()




@router.post("/api/visitas/{vid}/cerrar")
async def cerrar_visita(vid: int, u: dict = Depends(exige("camarero", "encargado"))):
    mesaqr.cerrar(vid)
    await hub.emitir("visitas", visita_id=vid)
    return {"id": vid, "estado": "cerrada"}




@router.post("/api/mesas/{mesa_id}/visita", status_code=201)
async def abrir_visita_a_mano(mesa_id: int, u: dict = Depends(exige("camarero", "encargado"))):
    """Para cuando el móvil del cliente no lee el QR, que también pasa: el camarero abre la mesa
    y le da el código de unirse de viva voz."""
    if not q1("SELECT id FROM mesas WHERE id=%s", (mesa_id,)):
        raise HTTPException(404, "Esa mesa no existe")
    v = mesaqr.visita_activa(mesa_id) or mesaqr.abrir_visita(mesa_id)
    await hub.emitir("visitas", visita_id=v["id"])
    return mesaqr.estado(v["id"])




@router.get("/api/pantallas")
def listar_pantallas_mesa(u: dict = Depends(exige("encargado"))):
    return mesaqr.listar_pantallas()




@router.post("/api/pantallas", status_code=201)
def alta_pantalla_mesa(d: NuevaPantalla, u: dict = Depends(exige("encargado"))):
    """Devuelve el secreto **una sola vez**: es lo que hay que grabar en la pantalla. Después ya
    no se puede volver a ver, solo dar de baja esta y crear otra."""
    return mesaqr.alta_pantalla(d.mesa_id, d.nombre)




@router.delete("/api/pantallas/{pid}")
def baja_pantalla_mesa(pid: int, u: dict = Depends(exige("encargado"))):
    q("UPDATE mesa_pantallas SET activa=FALSE WHERE id=%s", (pid,))
    return {"id": pid, "activa": False}




@router.post("/api/publico/clientes/registro", status_code=201)
def cliente_registro(d: AltaCliente, request: Request):
    if not clientes.registro_abierto():
        raise HTTPException(409, "Ahora mismo no se admiten cuentas nuevas")
    agente = request.headers.get("user-agent")
    return clientes.crear(d.email, d.contrasena, d.nombre, agente)




@router.post("/api/publico/clientes/entrar")
def cliente_entrar(d: EntrarCliente, request: Request):
    return clientes.entrar(d.email, d.contrasena, request.headers.get("user-agent"),
                           request.client.host if request.client else None)




@router.get("/api/publico/clientes/yo")
def cliente_yo(yo: dict = Depends(clientes.cliente)):
    perfil = dict(yo)
    perfil.pop("token", None)
    return perfil




@router.patch("/api/publico/clientes/yo")
def cliente_guardar(d: PerfilCliente, yo: dict = Depends(clientes.cliente)):
    return clientes.guardar_perfil(yo["id"], d.model_dump(exclude_unset=True))




@router.post("/api/publico/clientes/contrasena")
def cliente_cambiar_clave(d: CambioClave, yo: dict = Depends(clientes.cliente)):
    clientes.cambiar_contrasena(yo["id"], d.actual, d.nueva)
    # Cambiar la contraseña echa a los demás aparatos, menos a este: es lo que se espera cuando
    # se cambia porque alguien ha entrado donde no debía.
    q("DELETE FROM cliente_sesiones WHERE cliente_id=%s AND token<>%s", (yo["id"], yo["token"]))
    return {"hecho": True}




@router.post("/api/publico/clientes/salir")
def cliente_salir(todos: bool = False, yo: dict = Depends(clientes.cliente)):
    if todos:
        return {"cerradas": clientes.salir_de_todos(yo["id"])}
    clientes.salir(yo["token"])
    return {"cerradas": 1}
