"""Núcleo: lo que usan varios grupos de rutas.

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

router = APIRouter()


def estaciones_validas() -> tuple[str, ...]:
    """Las secciones de cocina viven en la tabla `estaciones` (ver 09_estaciones.sql): abrir un
    broiler nuevo es dar de alta una fila, no tocar el código ni el esquema."""
    return tuple(e["clave"] for e in q("SELECT clave FROM estaciones WHERE activa ORDER BY orden, clave"))




def claves_de_pantalla(estacion: str | None, pantalla: str | None) -> list[str] | None:
    """Qué secciones mira una pantalla de cocina. None = todas (vista de pase).
    `estacion` admite varias separadas por comas; `pantalla` es una fila de `kds_pantallas`."""
    crudo = estacion
    if pantalla:
        fila = q1("SELECT estaciones FROM kds_pantallas WHERE clave=%s AND activa", (pantalla,))
        if not fila:
            raise HTTPException(422, "Esa pantalla de cocina no existe")
        crudo = fila["estaciones"]
    claves = [c.strip() for c in (crudo or "").split(",") if c.strip()]
    if not claves:
        return None
    validas = estaciones_validas()
    desconocidas = [c for c in claves if c not in validas]
    if desconocidas:
        raise HTTPException(422, f"Sección de cocina desconocida: {', '.join(desconocidas)}")
    return claves




def filtro_estaciones(claves: list[str] | None, columna: str = "estacion") -> tuple[str, list]:
    if not claves:
        return "", []
    return f"AND {columna} IN ({','.join(['%s'] * len(claves))})", list(claves)


class Hub:
    def __init__(self):
        self.clientes: set[WebSocket] = set()
        self.publicos: set[WebSocket] = set()   # pantallas de sala, sin sesión

    async def entrar(self, ws: WebSocket, publico: bool = False):
        await ws.accept()
        (self.publicos if publico else self.clientes).add(ws)

    def salir(self, ws: WebSocket):
        self.clientes.discard(ws)
        self.publicos.discard(ws)

    async def _enviar(self, destinos: set[WebSocket], tipo: str, datos: dict):
        msg = json.dumps({"tipo": tipo, **datos}, default=str)
        for ws in list(destinos):
            try:
                await ws.send_text(msg)
            except Exception:
                self.salir(ws)

    async def emitir(self, tipo: str, **datos):
        await self._enviar(self.clientes, tipo, datos)

    async def emitir_publico(self, tipo: str, **datos):
        """Aviso a las pantallas sin sesión: nunca lleva datos, solo 'vuelve a mirar'."""
        await self._enviar(self.publicos, tipo, datos)




hub = Hub()


def pedido_completo(pid: int):
    p = q1("""SELECT p.*, m.nombre AS mesa, e.nombre AS camarero
              FROM pedidos p LEFT JOIN mesas m ON m.id=p.mesa_id
              JOIN empleados e ON e.id=p.empleado_id WHERE p.id=%s""", (pid,))
    if not p:
        raise HTTPException(404, "Pedido no encontrado")
    p["lineas"] = modificadores.de_lineas(
        q("""SELECT l.*, pr.nombre AS producto, pr.alergenos FROM lineas_pedido l
             JOIN productos pr ON pr.id=l.producto_id
             WHERE l.pedido_id=%s ORDER BY l.id""", (pid,)))
    p["total_cent"] = sum(l["cantidad"] * l["precio_cent"] for l in p["lineas"] if l["estado"] != "anulada")
    p["pagos"] = q("SELECT * FROM pagos WHERE pedido_id=%s ORDER BY id", (pid,))
    p["pagado_cent"] = sum(g["importe_cent"] for g in p["pagos"])
    p["pendiente_cent"] = p["total_cent"] - p["pagado_cent"]
    return p




def exigir_abierto(pid: int):
    p = q1("SELECT estado FROM pedidos WHERE id=%s", (pid,))
    if not p:
        raise HTTPException(404, "Pedido no encontrado")
    if p["estado"] != "abierto":
        raise HTTPException(409, f"El pedido está {p['estado']}")




@router.get("/api/yo")
def yo(u: dict = Depends(usuario)):
    return {"id": u["id"], "nombre": u["nombre"], "rol": u["rol"], "caduca_en": u["caduca_en"],
            "apellidos": u.get("apellidos"),
            "escalafon": u.get("escalafon"), "escalafon_nombre": u.get("escalafon_nombre"),
            "nivel": u.get("nivel"), "gestion": u.get("gestion"),
            "puesto": u.get("puesto"), "puesto_nombre": u.get("puesto_nombre"),
            "rol_operativo": u.get("rol_operativo"), "gui": u.get("gui"), "guis": u.get("guis", [])}




@router.get("/api/mesas")
def mesas(u: dict = Depends(exige("camarero", "encargado"))):
    return q("""SELECT m.*, p.id AS pedido_id, p.abierto_en, p.comensales AS sentados, v.total_cent
                FROM mesas m
                LEFT JOIN pedidos p ON p.mesa_id=m.id AND p.estado='abierto'
                LEFT JOIN v_totales_pedido v ON v.pedido_id=p.id
                ORDER BY m.zona, m.id""")




def imprimir_por_estacion(pid: int, ids: list[int]) -> list[dict]:
    """Saca una comanda de papel por cada estación que tenga trabajo en este envío.

    Una por estación y no una por pedido: ese es el sentido de la mejora. La plancha no tiene por
    qué leer lo que hace la freidora, y en una cocina con dos impresoras el papel entero en las dos
    es ruido que se acaba ignorando.
    """
    if not ids or not comanda.activa():
        return []
    p = pedido_completo(pid)
    enviadas = [l for l in p["lineas"] if l["id"] in set(ids)]
    salidas = []
    for estacion in sorted({l["estacion"] for l in enviadas}):
        trozo = {"pedido_id": pid, "mesa": p["mesa"], "tipo": p["tipo"], "cliente": p["cliente"],
                 "camarero": p["camarero"], "desde": datetime.now(),
                 "lineas": [l for l in enviadas if l["estacion"] == estacion]}
        salidas.append({"estacion": estacion, **comanda.imprimir_comanda(trozo, estacion)})
    return salidas




async def _cajon_del_cobro(u: dict, pid: int, metodo: str) -> dict | None:
    """Abre el cajón tras un cobro en efectivo, FUERA de la transacción, y deja constancia si falla.

    Dos cosas que se arreglan aquí y conviene no deshacer:

    **Fuera de la transacción.** En el cobro por partes esta llamada estaba entre el `INSERT INTO
    pagos` y los SELECT del cuadre, así que un cajón que no contesta retenía la transacción abierta
    —y sus bloqueos de fila— tres segundos en cada cobro por comensal. En el cobro simple ya estaba
    fuera; ahora los dos caminos hacen lo mismo y por el mismo sitio.

    **Con constancia.** El resultado se devolvía al vacío: un cobro en efectivo con el cajón muerto
    no dejaba rastro en la respuesta, ni en la auditoría, ni en ningún sitio, y quien cobraba no se
    enteraba hasta ir a meter el dinero. El cobro sigue sin fallar por eso —el dinero ya está
    cobrado y la venta apuntada—, pero ahora vuelve en la respuesta y, si HAY cajón configurado y
    aun así no responde, queda apuntado como avería. Si no hay cajón no se apunta nada: en un local
    sin cajón serían dos apuntes por cada café.
    """
    if metodo != "efectivo":
        return None
    # A UN HILO, por lo mismo que la impresión: el cajón usa el MISMO socket, con resolución de
    # nombre sin reloj y hasta tres segundos de espera. Y esto es peor que lo del papel, porque
    # cobrar en efectivo pasa muchísimo más que imprimir una comanda: con `impresora_caja`
    # apuntando a una máquina que traga paquetes sin contestar, cada cobro paraba el servicio
    # entero —el KDS, los demás camareros, el monitor de la barra— tres segundos.
    resultado = await asyncio.to_thread(comanda.abrir_cajon)
    if not resultado["ok"] and comanda.destino_caja():
        auditoria.apuntar(u, auditoria.CAJON_FALLIDO, "pedidos", pid,
                          antes="cerrado", despues="no responde",
                          detalle=resultado["motivo"][:200])
    return resultado


# Cuántas comandas se mandan a una pantalla de cocina como mucho. No es una limitación de la
# base de datos, es de la pantalla: nadie cocina mirando doscientas tarjetas, y el navegador de
# una tableta (o de una Raspberry Pi) tiene que repintarlas TODAS en cada aviso. Con la cocina
# atascada, pintarlo todo es justo lo que impide despacharlo. Se mandan las más viejas —que es
# el orden en el que se cocina— y se dice cuántas quedan detrás.
TOPE_KDS = 60




SIGUIENTE = {"enviada": "preparando", "preparando": "lista", "lista": "servida"}


# Pero cocina **no llega hasta el final**: su trabajo termina cuando el plato está listo en el
# pase. Quien lo da por servido es quien lo lleva a la mesa, que es el único que sabe que ha
# llegado. Si cocina pudiera marcarlo, un plato podría constar como servido mientras se enfría
# bajo la lámpara, y los tiempos de sala dejarían de significar nada.
SIGUIENTE_COCINA = {"enviada": "preparando", "preparando": "lista"}


# En cocina se toca la pantalla con las manos ocupadas: hay que poder volver atrás.
ANTERIOR = {v: k for k, v in SIGUIENTE.items()}




def _mover_lineas(ids: list[int], nuevo: str) -> None:
    """Cambia el estado y ajusta `lista_en`: al retroceder por debajo de «lista» se borra,
    para que el tiempo de cocina del informe no cuente un plato que volvió al fuego."""
    marcas = ",".join(["%s"] * len(ids))
    q(f"""UPDATE lineas_pedido
          SET estado=%s,
              lista_en = CASE WHEN %s='lista' THEN NOW()
                              WHEN %s IN ('enviada','preparando') THEN NULL
                              ELSE lista_en END
          WHERE id IN ({marcas})""", (nuevo, nuevo, nuevo, *ids))




def _registrar_pago(pid: int, metodo: str, importe: int, lineas_ids: list[int],
                    concepto: str | None, entregado_cent: int | None,
                    comensal_id: int | None = None) -> int:
    """Apunta el pago, engancha sus líneas y cierra el pedido si con esto queda saldado.

    Es la misma caja de siempre: el cambio se calcula aquí y el pedido se cierra solo cuando lo
    cobrado alcanza el total. Lo usan el cobro por comensal y el de importe libre.
    """
    cambio = None
    if metodo == "efectivo" and entregado_cent is not None:
        if entregado_cent < importe:
            raise HTTPException(422, "Importe entregado insuficiente")
        cambio = entregado_cent - importe
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO pagos (pedido_id, metodo, concepto, comensal_id,
                                          importe_cent, entregado_cent, cambio_cent)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (pid, metodo, concepto, comensal_id, importe, entregado_cent, cambio))
        pago_id = cur.lastrowid
        if lineas_ids:
            marcas = ",".join(["%s"] * len(lineas_ids))
            cur.execute(f"UPDATE lineas_pedido SET pago_id=%s WHERE id IN ({marcas})",
                        (pago_id, *lineas_ids))
        cur.execute("""SELECT COALESCE(SUM(importe_cent),0) AS pagado FROM pagos
                       WHERE pedido_id=%s""", (pid,))
        pagado = cur.fetchone()["pagado"]
        cur.execute("""SELECT COALESCE(SUM(CASE WHEN estado<>'anulada'
                                           THEN cantidad*precio_cent END),0) AS total
                       FROM lineas_pedido WHERE pedido_id=%s""", (pid,))
        if pagado >= cur.fetchone()["total"]:
            cur.execute("UPDATE pedidos SET estado='cobrado', cerrado_en=NOW() WHERE id=%s", (pid,))
    return pago_id



CAMPOS_EMPLEADO = """e.id, e.nombre, e.apellidos, e.rol, e.escalafon, e.pin, e.activo, e.alta_en,
                     e.puesto, (e.contrasena IS NOT NULL) AS tiene_contrasena,
                     es.nombre AS escalafon_nombre, es.nivel, es.plus_pct, es.gestion"""




def empleado(eid: int) -> dict | None:
    return q1(f"""SELECT {CAMPOS_EMPLEADO} FROM empleados e
                  LEFT JOIN escalafones es ON es.clave = e.escalafon WHERE e.id=%s""", (eid,))


def ajustes_dict():
    return {r["clave"]: r["valor"] for r in q("SELECT clave, valor FROM ajustes")}


# El informe dice lo que se ha vendido; el arqueo dice si el dinero está.
#   esperado   = fondo + ventas en efectivo + entradas - salidas
#   diferencia = contado - esperado   (negativo = falta dinero en el cajón)
DENOMINACIONES = (50000, 20000, 10000, 5000, 2000, 1000, 500, 200, 100, 50, 20, 10, 5, 2, 1)




def _hoy() -> str:
    return datetime.now().strftime("%Y-%m-%d")




def ventas_del_dia(dia: str) -> dict:
    """Lo que dicen los cobros de ese día, repartidos por método de pago."""
    por_metodo = q("""SELECT metodo, COUNT(*) AS pagos, SUM(importe_cent) AS total_cent
                      FROM pagos WHERE DATE(pagado_en)=%s GROUP BY metodo ORDER BY metodo""", (dia,))
    efectivo = sum(int(m["total_cent"]) for m in por_metodo if m["metodo"] == "efectivo")
    total = sum(int(m["total_cent"]) for m in por_metodo)
    tickets = q1("SELECT COUNT(*) AS n FROM pedidos WHERE estado='cobrado' AND DATE(cerrado_en)=%s",
                 (dia,))["n"]
    facturas = q1("""SELECT COUNT(*) AS emitidas,
                            MIN(CONCAT(serie, ejercicio, '/', LPAD(numero,5,'0'))) AS primera,
                            MAX(CONCAT(serie, ejercicio, '/', LPAD(numero,5,'0'))) AS ultima
                     FROM facturas WHERE DATE(emitida_en)=%s""", (dia,))
    anulados = q1("SELECT COUNT(*) AS n FROM pedidos WHERE estado='anulado' AND DATE(cerrado_en)=%s",
                  (dia,))["n"]
    iva_pct = int(ajustes_dict().get("iva_pct", 10))
    base = round(total / (1 + iva_pct / 100))
    return {"por_metodo": por_metodo, "ventas_efectivo_cent": efectivo, "ventas_total_cent": total,
            "tickets": tickets, "facturas": facturas, "anulados": anulados, "iva_pct": iva_pct,
            "base_cent": base, "iva_cent": total - base}




def arqueo_dia(dia: str):
    a = q1("""SELECT a.*, ea.nombre AS abierto_por_nombre, ec.nombre AS cerrado_por_nombre
              FROM arqueos a JOIN empleados ea ON ea.id=a.abierto_por
              LEFT JOIN empleados ec ON ec.id=a.cerrado_por WHERE a.fecha=%s""", (dia,))
    if a and a["estado"] == "cerrado":
        a["numero_z"] = f"Z{a['z_ejercicio']}/{a['z_numero']:05d}"
        a["recuento"] = json.loads(a["recuento"]) if a["recuento"] else None
        a["fondo_siguiente_cent"] = int(a["contado_cent"]) - int(a["retirada_cent"] or 0)
    return a




def estado_caja(dia: str) -> dict:
    """Foto de la caja de un día: lo vendido, lo movido a mano y lo que debería haber."""
    a = arqueo_dia(dia)
    v = ventas_del_dia(dia)
    movimientos, entradas, salidas = [], 0, 0
    if a:
        movimientos = q("""SELECT mc.*, e.nombre AS empleado FROM movimientos_caja mc
                           JOIN empleados e ON e.id=mc.empleado_id
                           WHERE mc.arqueo_id=%s ORDER BY mc.id""", (a["id"],))
        entradas = sum(int(m["importe_cent"]) for m in movimientos if m["tipo"] == "entrada")
        salidas = sum(int(m["importe_cent"]) for m in movimientos if m["tipo"] == "salida")
    fondo = int(a["fondo_cent"]) if a else 0
    esperado = fondo + v["ventas_efectivo_cent"] + entradas - salidas
    if a and a["estado"] == "cerrado":
        esperado = int(a["esperado_cent"])          # el cierre Z congela las cifras
    abiertos = q("""SELECT p.id, p.tipo, p.cliente, m.nombre AS mesa, v.total_cent
                    FROM pedidos p JOIN v_totales_pedido v ON v.pedido_id=p.id
                    LEFT JOIN mesas m ON m.id=p.mesa_id
                    WHERE p.estado='abierto' ORDER BY p.id""") if dia == _hoy() else []
    return {"fecha": dia, "arqueo": a, "movimientos": movimientos,
            "entradas_cent": entradas, "salidas_cent": salidas,
            "fondo_cent": fondo, "esperado_cent": esperado,
            "fondo_sugerido_cent": int(ajustes_dict().get("fondo_caja_cent", 15000)),
            "pedidos_abiertos": abiertos, "denominaciones": list(DENOMINACIONES),
            "local": ajustes_dict(), **v}




def sincronizar_alergenos(pid: int, claves: list[str] | None) -> None:
    """La tabla N:M manda; el campo de texto del producto se regenera a partir de ella para que
    el TPV y la cocina, que leen texto, no se enteren del cambio."""
    if claves is None:
        return
    validas = {a["clave"]: a["nombre"] for a in q("SELECT clave, nombre FROM alergenos")}
    malas = [c for c in claves if c not in validas]
    if malas:
        raise HTTPException(422, f"Alérgeno desconocido: {', '.join(malas)}")
    q("DELETE FROM producto_alergenos WHERE producto_id=%s", (pid,))
    for c in claves:
        q("INSERT INTO producto_alergenos (producto_id, alergeno) VALUES (%s,%s)", (pid, c))
    texto = ", ".join(validas[c] for c in claves) or None
    q("UPDATE productos SET alergenos=%s WHERE id=%s", (texto[:120] if texto else None, pid))




def alergenos_de(pid: int) -> list[str]:
    return [f["alergeno"] for f in
            q("SELECT alergeno FROM producto_alergenos WHERE producto_id=%s", (pid,))]




def _minutos(clave: str, por_defecto: int) -> int:
    try:
        return int(ajustes_dict().get(clave, por_defecto))
    except ValueError:
        return por_defecto


# Todo lo de aquí lo abre el cliente con su teléfono tras leer el QR de la mesa. No hay PIN,
# así que no se expone ni un dato interno: ni estación de cocina, ni empleados, ni importes
# ajenos. Y nada de lo que se pulse llega a cocina por sí solo: primero lo acepta un camarero.
def _cliente_puede_pedir() -> bool:
    return ajustes_dict().get("cliente_pedidos", "si") == "si"




def _ajuste_local() -> str:
    fila = q1("SELECT valor FROM ajustes WHERE clave='local_nombre'")
    return str(fila["valor"]) if fila else ""




async def _a_cocina(mesa_id: int, lineas: list[dict], empleado_id: int, cliente: str | None,
                    visita_id: int | None, dispositivo: str | None = None,
                    alias: str | None = None) -> int:
    """Mete las líneas en el pedido de la mesa y las manda a cocina. Devuelve el pedido."""
    # La comprobación del mínimo, UNA sola vez y antes de abrir la transacción: dentro del bucle
    # era una tanda de consultas por línea con los bloqueos de `pedidos` ya tomados.
    modificadores.exigir_que_no_haga_falta_elegir([l["id"] for l in lineas],
                                                 "El pedido desde la mesa")
    nuevas: list[int] = []
    with conn() as c, c.cursor() as cur:
        abierto = q1("SELECT id FROM pedidos WHERE mesa_id=%s AND estado='abierto'", (mesa_id,))
        if abierto:
            pid = abierto["id"]
        else:
            cur.execute("""INSERT INTO pedidos (tipo, mesa_id, empleado_id, cliente)
                           VALUES ('sala',%s,%s,%s)""", (mesa_id, empleado_id, cliente))
            pid = cur.lastrowid
        for l in lineas:
            cur.execute("""INSERT INTO lineas_pedido
                           (pedido_id, producto_id, cantidad, precio_cent, notas, estacion,
                            estado, enviada_en)
                           VALUES (%s,%s,%s,%s,%s,%s,'enviada',NOW())""",
                        (pid, l["id"], l["cantidad"], l["precio_cent"], l["notas"], l["estacion"]))
            nuevas.append(cur.lastrowid)
        if visita_id:
            cur.execute("UPDATE visitas SET pedido_id=%s WHERE id=%s AND pedido_id IS NULL",
                        (pid, visita_id))
    almacen.consumir_pedido(pid, empleado_id)
    # Lo que pide un móvil es de quien lo pide: así el reparto de la cuenta sale solo, sin que
    # nadie tenga que acordarse después de quién pidió qué.
    if dispositivo and nuevas:
        mio = comensales.asegurar_para_dispositivo(pid, dispositivo, alias)
        marcas = ",".join(["%s"] * len(nuevas))
        q(f"UPDATE lineas_pedido SET comensal_id=%s WHERE id IN ({marcas})",
          (mio["id"], *nuevas))
    await hub.emitir("kds", pedido_id=pid)
    await hub.emitir("mesas")
    await hub.emitir("carta")
    await hub.emitir_publico("recogida")
    return pid




def _secreto_de_pantalla(authorization: str | None = Header(None),
                         x_pantalla: str | None = Header(None)) -> dict:
    """La pantalla se identifica con su secreto, y solo se le hace caso desde la red del local.

    Una pantalla está atornillada a una mesa: si sus peticiones llegan de fuera, o alguien ha
    copiado el secreto o alguien se ha llevado la pantalla. En los dos casos, no.
    """
    secreto = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") \
        else x_pantalla
    p = mesaqr.pantalla_de_secreto(secreto)
    if not p:
        raise HTTPException(401, "Pantalla desconocida")
    return p




def _qr_svg(texto: str, escala: int = 8) -> str:
    """El QR como SVG, generado aquí: la pantalla solo pinta lo que le den, y así vale igual una
    tableta con navegador que un aparato que no sepa dibujar códigos."""
    import segno
    return segno.make(texto, error="m").svg_inline(scale=escala, dark="#101010", light=None)




def _empleado_de_guardia() -> int | None:
    """A nombre de quién entra una comanda que suelta el reloj, no una persona.

    Se elige al encargado activo de menor número; si no hay ninguno, cualquier empleado activo.
    Un pedido sin empleado no se puede guardar, y mentir con un id inventado sería peor.
    """
    e = q1("SELECT id FROM empleados WHERE activo AND rol='encargado' ORDER BY id LIMIT 1") \
        or q1("SELECT id FROM empleados WHERE activo ORDER BY id LIMIT 1")
    return e["id"] if e else None
