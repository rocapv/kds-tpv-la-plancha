"""KDS + TPV · API REST + WebSocket.

TPV (sala)  ──POST──►  API  ──WS evento──►  KDS (cocina, por estación)
                        │
                     MariaDB
"""
import asyncio
import json
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .red import es_de_la_lan
from .auth import (abrir_sesion, cerrar_sesion, cifrar_clave, exige, exige_nivel,
                   usuario, usuario_de_token)
from . import almacen, clientes, comensales, cuenta, facturacion, mesaqr, pedido_cliente, reservas
from . import alertas as alertas_op   # `alertas` a secas choca con una variable de `sala()`
from . import auditoria, comanda, gestoria, intentos, migraciones, modificadores, pantallas_kds
from . import parque
from . import pasarela
from . import nucleo, rutas_caja, rutas_catalogo, rutas_cliente, rutas_cocina
from . import rutas_gestion, rutas_pedidos, rutas_sala, rutas_seguridad
from .db import conn, q, q1
from .modelos import *                   # noqa: F401,F403 - los modelos de entrada
from .nucleo import hub, ajustes_dict, pedido_completo
from .rutas_sala import _vigilar_reservas
from .simulacion import simulacion

app = FastAPI(title="KDS + TPV · Cantina Vesta-9", version="1.0")
# Los grupos de rutas, troceados de este mismo fichero (mejora 20). Esto es casi todo lo que queda
# aquí: el fichero pasó de 4.083 líneas a 223, y lo que se quedó es lo que de verdad es «la
# aplicación» —crearla, los middlewares, los WebSockets, el arranque y los estáticos—.
#
# EL ORDEN IMPORTA EN DOS SITIOS, y conviene saber cuáles son los dos porque son de clase distinta:
#
#   1. **Entre ficheros, aquí.** `rutas_seguridad` VA PRIMERO, y no es estilo: lleva
#      `/api/facturas/cadena`, que tiene que registrarse antes que el `/api/facturas/{fid}` de
#      `rutas_caja`. Si no, FastAPI prueba las rutas en orden, el parámetro casa primero y «cadena»
#      llega como número de factura: 422 y ocho pruebas rojas. Pasó exactamente eso al trocear, por
#      poner este `include_router` al final de la lista.
#   2. **DENTRO de un fichero**, y este es el que no estaba escrito: en `rutas_sala.py`,
#      `/api/publico/reservas/huecos` tiene que quedar antes que `/api/publico/reservas/{token}`, o
#      «huecos» llega como testigo de reserva. Hoy aguanta porque el troceo respetó el orden
#      relativo de las definiciones, pero es una restricción que vive en ese fichero y no aquí, y
#      `docs/PENDIENTES.md` propone justo partir `rutas_sala.py` en dos —el plano del local y las
#      reservas—: **ese corte es el movimiento que la rompe**, así que quien lo haga tiene que
#      mirar en qué router acaba cada una de las dos. `test_rutas.py` lo cazaría, que es para lo
#      que está, pero mejor saberlo antes de romperlo que después.
#
# Lo demás da igual, y va en el orden en que se lee la aplicación: lo compartido, la carta, los
# pedidos, la cocina, la gestión, la caja, la sala y el cliente.
app.include_router(rutas_seguridad.router)
app.include_router(nucleo.router)               # /api/mesas y /api/yo, que llama media aplicación
app.include_router(rutas_catalogo.router)
app.include_router(rutas_pedidos.router)
app.include_router(rutas_cocina.router)
app.include_router(rutas_gestion.router)
app.include_router(rutas_caja.router)
app.include_router(rutas_sala.router)
app.include_router(rutas_cliente.router)
app.include_router(parque.router)              # /api/parque: estado de la instalación (mejora 13)
app.include_router(gestoria.router)             # /api/gestoria: libro de facturas (mejora 11)
app.include_router(pasarela.router)             # /api/pasarela: cobro con tarjeta (mejora 12)
app.include_router(modificadores.router)        # modificadores de la carta (mejora 5)
app.include_router(comanda.router)              # /api/impresion: comanda en papel (mejora 6)
app.include_router(comanda.router_caja)         # /api/caja: cajón portamonedas (mejora 7)
app.include_router(pantallas_kds.router)        # pantallas de cocina emparejadas (mejora 17)
FRONT = Path(__file__).resolve().parents[2] / "frontend"

# La pasarela avisa por el WebSocket cuando un cobro queda autorizado, para que las mesas se
# refresquen solas. El aviso se conecta desde aquí porque el hub vive en este fichero y
# `pasarela.py` no puede importarlo sin dar la vuelta entera (ver `pasarela.conectar_aviso`).
pasarela.conectar_aviso(hub.emitir)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str | None = None):
    if not es_de_la_lan(ws.client.host if ws.client else None):
        await ws.close(code=4403)      # 4403: fuera de la red local
        return
    if not usuario_de_token(token):
        await ws.close(code=4401)      # 4401: sesión no válida
        return
    await hub.entrar(ws)
    try:
        while True:
            # Por aquí no se dan órdenes: lo único que llega es el latido de la pantalla. Se le
            # contesta, porque es así como sabe que la línea sigue viva. Si no se contestara, una
            # tableta con el wifi caído seguiría enseñando el punto verde —el TCP se queda colgado
            # sin cerrarse— y la camarera creería que lo que apunta llega a cocina.
            if await ws.receive_text() == "ping":
                await ws.send_text('{"tipo":"pong"}')
    except WebSocketDisconnect:
        hub.salir(ws)


@app.websocket("/ws/publico")
async def ws_publico(ws: WebSocket):
    """Pantalla de recogida: cuelga en la sala, sin PIN. Solo recibe el aviso 'recogida'."""
    await hub.entrar(ws, publico=True)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.salir(ws)


@app.on_event("shutdown")
async def parar_simulacion():
    if simulacion.tarea:
        simulacion.tarea.cancel()


@app.on_event("startup")
async def arrancar_vigilante_reservas():
    app.state.tarea_reservas = asyncio.create_task(_vigilar_reservas())


@app.on_event("startup")
async def comprobar_esquema():
    """La comprobación al arrancar de la mejora 19: ¿la base es de la misma versión que este código?

    Va aquí y no dentro del aplicador porque es la pregunta que hay que hacerse al levantar el
    servicio, no al migrar. Deja una línea en el journal y **no tumba el arranque**: el porqué está
    en `migraciones.avisar_al_arrancar`. Si la base no contesta, tampoco impide arrancar: de eso ya
    avisa `/api/salud` y el servicio tiene que poder levantarse para poder decirlo.
    """
    try:
        app.state.esquema = migraciones.avisar_al_arrancar()
    except Exception as e:                       # noqa: BLE001 — informar nunca puede tumbar esto
        app.state.esquema = {"ok": False, "tabla": False, "error": str(e)[:200]}
        print(f"⚠ esquema: no se ha podido comprobar al arrancar ({e})")


@app.on_event("shutdown")
async def parar_vigilante_reservas():
    tarea = getattr(app.state, "tarea_reservas", None)
    if tarea:
        tarea.cancel()


# ─────────────── Frontend estático ───────────────
# ─────────────── Idempotencia: el mismo acto, una sola vez ───────────────
# Este middleware se declara ANTES que el de la LAN a propósito: en FastAPI el último que se
# añade envuelve a los anteriores, así que declarándolo aquí queda por DENTRO de la guarda de
# red y nunca contesta a nadie de fuera con una respuesta guardada.
def _dias_idempotencia() -> int:
    fila = q1("SELECT valor FROM ajustes WHERE clave='idempotencia_dias'")
    try:
        return max(1, int(fila["valor"])) if fila else 3
    except ValueError:
        return 3


@app.middleware("http")
async def idempotencia(request: Request, call_next):
    """Repetir una petición con la misma clave devuelve la respuesta de la primera vez.

    Lo necesita el TPV sin red: al reconectar reenvía lo que apuntó el camarero, y no puede
    saber si la petición de antes llegó a ejecutarse o se perdió con la respuesta. La clave la
    inventa el cliente UNA vez por acción (no por intento), así que reenviar es gratis.

    Solo se guardan las respuestas buenas (2xx). Un 409 «esa mesa ya está cobrada» no se guarda:
    si la situación cambia, la segunda vez merece respuesta nueva.
    """
    clave = request.headers.get("Idempotency-Key")
    if not clave or request.method not in ("POST", "PATCH", "PUT", "DELETE"):
        return await call_next(request)
    if len(clave) > 64:
        return JSONResponse({"detail": "Clave de idempotencia demasiado larga"}, status_code=422)

    previa = q1("SELECT estado, respuesta FROM idempotencia WHERE clave=%s", (clave,))
    if previa:
        return Response(previa["respuesta"], status_code=previa["estado"],
                        media_type="application/json", headers={"X-Idempotencia": "repetida"})

    resp = await call_next(request)
    cuerpo = b"".join([trozo async for trozo in resp.body_iterator])
    if 200 <= resp.status_code < 300 and len(cuerpo) <= 1_000_000:
        cabecera = request.headers.get("authorization", "")
        quien = usuario_de_token(cabecera[7:]) if cabecera.lower().startswith("bearer ") else None
        try:
            q("""INSERT IGNORE INTO idempotencia (clave, ruta, empleado_id, estado, respuesta)
                 VALUES (%s,%s,%s,%s,%s)""",
              (clave, f"{request.method} {request.url.path}"[:160],
               quien["id"] if quien else None, resp.status_code, cuerpo.decode("utf-8", "replace")))
            q("DELETE FROM idempotencia WHERE creada_en < NOW() - INTERVAL %s DAY", (_dias_idempotencia(),))
        except Exception:
            # Que no se pueda anotar la clave no es motivo para negarle la comanda al camarero:
            # el trabajo ya está hecho y la respuesta es buena. Lo que se pierde es la red de
            # seguridad contra un reenvío, y eso es preferible a un 500 con la cocina esperando.
            pass
    return Response(cuerpo, status_code=resp.status_code, headers=dict(resp.headers),
                    media_type=resp.media_type)


# ─────────────── Solo LAN ───────────────
# El sistema es de un local: no tiene por qué contestar a nadie de fuera. Dos capas:
#   1) el servicio escucha solo en la IP de la red local (ver kds-tpv.service);
#   2) esta guarda rechaza cualquier cliente fuera de las redes permitidas.
# La segunda existe porque la primera se la salta un reenvío de puertos del router.
@app.middleware("http")
async def solo_lan(request: Request, call_next):
    """Puerta de la casa. Se mira la IP real del cliente, NUNCA una cabecera:
    `X-Forwarded-For` la escribe quien llama y se falsifica en un segundo."""
    cliente = request.client.host if request.client else None
    if not es_de_la_lan(cliente):
        return JSONResponse({"detail": "Este servicio solo atiende a la red local"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def sin_cache(request, call_next):
    """El navegador debe revalidar siempre: en clase se edita el front y se recarga."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    return resp


def version_estaticos() -> str:
    """Sello de version = fecha del fichero mas reciente de css/ y js/.

    Las paginas piden los recursos como /css/estilo.css?v=<sello>: al cambiar un fichero
    cambia la URL y el navegador no puede servir una copia vieja de su cache.
    """
    ficheros = list((FRONT / "css").glob("*.css")) + list((FRONT / "js").glob("*.js"))
    return str(int(max(f.stat().st_mtime for f in ficheros))) if ficheros else "0"


@app.get("/")
def raiz():
    return RedirectResponse("/index.html")


@app.get("/{pagina}.html", response_class=HTMLResponse)
def pagina_html(pagina: str):
    f = (FRONT / f"{pagina}.html").resolve()
    if not f.is_file() or FRONT.resolve() not in f.parents:
        raise HTTPException(404, "Página no encontrada")
    return f.read_text(encoding="utf-8").replace("__V__", version_estaticos())


app.mount("/", StaticFiles(directory=FRONT), name="front")
