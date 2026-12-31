"""Comanda impresa por estación, en ESC/POS (37_impresion.sql).

Hasta aquí «todo en pantalla, sin impresora» era una decisión consciente y sigue siéndolo: esto
**viene apagado de fábrica**. Lo que cambia es que ya se puede encender en el local que lo pida,
que es la mitad de los bares: la plancha quiere su papel aunque tenga pantalla, porque el papel se
clava en la barra de pinchos y no se apaga cuando se va la luz.

── Tres decisiones que conviene leer antes de tocar esto ───────────────────────────────────────

**1 · Los códigos de control no se escriben a mano.** Los genera `python-escpos` (MIT, comprobado
en su LICENSE el 31/12/2026: «MIT License · Copyright (c) 2012-2017 python-escpos and Manuel F
Martinez»). Escribir `\\x1b@` y `\\x1dV` a mano parece fácil hasta que hay que centrar, poner negrita
y cortar, y cada fabricante interpreta un par de secuencias a su manera.

**2 · La biblioteca NO es obligatoria para arrancar.** Si no está instalada, el TPV funciona igual
y sin impresora: el import va en un `try`, y pedir una impresión sin biblioteca contesta 503 con lo
que hay que instalar. Un local sin impresora no tiene por qué cargar con la dependencia, y el día
que `pip` falle en una Raspberry el servicio tiene que levantar igual.

**3 · La impresión nunca tumba el servicio.** Una impresora de cocina se queda sin papel, se
desenchufa o deja de responder, y eso no puede hacer que falle el `POST /api/pedidos/{id}/enviar`:
la comanda ya está en la pantalla y en la base de datos. Por eso `imprimir()` devuelve lo que ha
pasado en vez de reventar, y quien la llama decide. Es el único sitio de todo el proyecto donde se
traga un error a propósito, y por eso queda escrito aquí.
"""
import os
import socket
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import auditoria
from .auth import exige
from .db import q, q1

# La biblioteca es opcional a propósito (ver la decisión 2 de arriba).
try:                                             # pragma: no cover - depende de la instalación
    from escpos.printer import Dummy
    HAY_ESCPOS = True
except ImportError:                              # pragma: no cover
    Dummy = None
    HAY_ESCPOS = False

FALTA_LA_BIBLIOTECA = ("La impresión necesita `python-escpos`, que no está instalada en este "
                       "equipo. Se instala con: pip install -r backend/requirements.txt")

# Ancho del papel en caracteres. 42 es el de 80 mm, que es el de una impresora de cocina; el de
# 58 mm son 32 y se pone en ajustes.
ANCHO_POR_DEFECTO = 42


def _ajuste(clave: str, por_defecto: str = "") -> str:
    fila = q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    return str(fila["valor"]).strip() if fila else por_defecto


def activa() -> bool:
    """El interruptor general. **Apagado de fábrica**: ver `37_impresion.sql`."""
    return _ajuste("impresion_activa", "no").lower() in ("si", "sí", "1", "true")


def ancho() -> int:
    try:
        return max(24, min(int(_ajuste("impresion_ancho", str(ANCHO_POR_DEFECTO))), 64))
    except ValueError:
        return ANCHO_POR_DEFECTO


def destino(estacion: str) -> str:
    """A dónde va el papel de esa estación. Vacío = esa estación no imprime.

    El valor es una de estas tres cosas, y se distinguen solas:
      · `192.168.1.50`        → red, puerto 9100 (el de todas las impresoras de tique)
      · `192.168.1.50:9101`  → red, con puerto
      · `/ruta/comandas.bin` → a fichero, que es como se prueba y como se guarda una copia
    """
    return _ajuste(f"impresora_{estacion}", "")


# ─────────────── El papel ───────────────
def _linea_doble(izquierda: str, derecha: str, cols: int) -> str:
    hueco = cols - len(izquierda) - len(derecha)
    return izquierda + " " * max(1, hueco) + derecha


def construir(comanda: dict, estacion: str | None = None, cols: int | None = None) -> bytes:
    """Los bytes ESC/POS de una comanda, sin tocar ninguna impresora.

    Separado del envío **para poder probarlo sin hardware**: `Dummy` es la impresora de mentira de
    `python-escpos`, que en vez de escribir en un puerto acumula exactamente los mismos bytes que
    se mandarían. La prueba compara esos bytes con un patrón.
    """
    if not HAY_ESCPOS:
        raise HTTPException(503, FALTA_LA_BIBLIOTECA)
    cols = cols or ANCHO_POR_DEFECTO
    p = Dummy()
    # ESC @ primero, y no es adorno: una impresora de cocina encadena trabajos, y si el anterior
    # dejó puesta la negrita o el doble alto, esta comanda saldría con ello. `Dummy` no lo manda
    # sola, así que se pide: es lo que hace que cada comanda salga igual que la primera del día.
    p.hw("INIT")
    p.set(align="center", bold=True, double_height=True)
    p.text((estacion or "PASE").upper() + "\n")
    p.set(align="center", bold=False, double_height=False)
    mesa = comanda.get("mesa") or (comanda.get("cliente") or "").strip() or comanda.get("tipo", "")
    p.text(f"{mesa}\n")
    p.set(align="left")
    desde = comanda.get("desde") or datetime.now()
    p.text("-" * cols + "\n")
    p.text(_linea_doble(f"Comanda #{comanda.get('pedido_id', '')}",
                        desde.strftime("%H:%M") if hasattr(desde, "strftime") else str(desde),
                        cols) + "\n")
    p.text("-" * cols + "\n")
    for l in comanda.get("lineas", []):
        p.set(bold=True)
        p.text(f"{l.get('cantidad', 1)} x {l.get('producto', '')}\n")
        p.set(bold=False)
        # Lo elegido y la nota van sangrados debajo, que es como se lee de un vistazo con el papel
        # en la mano: primero qué plato, luego qué tiene de distinto.
        for m in l.get("modificadores") or []:
            p.text(f"   - {m['nombre']}\n")
        if l.get("notas"):
            p.text(f"   * {l['notas']}\n")
    p.text("-" * cols + "\n")
    if comanda.get("camarero"):
        p.text(f"Toma: {comanda['camarero']}\n")
    p.cut()
    return p.output


# ─────────────── El envío ───────────────
# Las dos guardas de la impresión a fichero salen del ENTORNO del servicio y no de la tabla
# `ajustes`, y eso es justo lo que las hace guardas. Una guarda que vive en la misma tabla que
# vigila no guarda nada: si `impresion_carpeta` fuera un ajuste, el encargado la pondría a `/` y el
# destino volvería a estar libre; se habría subido el listón de un ajuste a dos y nada más. Aquí el
# modelo de amenaza es precisamente quien edita los ajustes, así que la carpeta tiene que estar
# donde esa pantalla no llega: `deploy/entorno.sh` y el `Environment=` de la unidad.
VARIABLE_CARPETA = "KDS_IMPRESION_CARPETA"
VARIABLE_TOPE = "KDS_IMPRESION_TOPE_KB"
TOPE_POR_DEFECTO_KB = 2048


def carpeta_de_ficheros() -> Path | None:
    """La única carpeta donde se permite escribir comandas a fichero. Sin variable, no se permite."""
    puesta = (os.getenv(VARIABLE_CARPETA) or "").strip()
    return Path(puesta).resolve() if puesta else None


def tope_de_fichero() -> int:
    """Tamaño máximo del fichero de comandas, en bytes."""
    try:
        return max(1024, int(os.getenv(VARIABLE_TOPE) or TOPE_POR_DEFECTO_KB) * 1024)
    except ValueError:
        return TOPE_POR_DEFECTO_KB * 1024


def _a_fichero(ruta: str, datos: bytes) -> None:
    """Añade la comanda a un fichero, dentro de la carpeta permitida y sin pasar del tope.

    Las dos guardas son de seguridad, no de higiene. El destino sale de `ajustes`, y los ajustes
    los cambia cualquier encargado desde una pantalla: sin acotar, esto convierte «cambiar un
    ajuste» en «hacer que el servicio añada bytes al final de cualquier fichero en el que pueda
    escribir», que es otra cosa muy distinta y bastante peor. Y sin tope, una impresora de fichero
    que nadie vacía llena el disco de la Raspberry, y con el disco lleno no se cobra.
    """
    carpeta = carpeta_de_ficheros()
    if carpeta is None:
        raise PermissionError(f"no hay carpeta de comandas configurada (variable {VARIABLE_CARPETA})")
    destino = Path(ruta).resolve()
    if carpeta != destino.parent and carpeta not in destino.parents:
        raise PermissionError(f"«{ruta}» está fuera de la carpeta de comandas ({carpeta})")
    tope = tope_de_fichero()
    if destino.exists() and destino.stat().st_size + len(datos) > tope:
        raise OSError(f"el fichero de comandas ha llegado al tope de {tope // 1024} kB: vacíalo")
    destino.parent.mkdir(parents=True, exist_ok=True)
    with open(destino, "ab") as f:
        f.write(datos)


def _a_red(host: str, puerto: int, datos: bytes, espera: float = 3.0) -> None:
    """Se manda con un socket pelado y no con `Network`, y hay motivo.

    `escpos.printer.Network` abre la conexión en el constructor y sin tiempo de espera: una
    impresora apagada deja la petición colgada hasta que el sistema operativo se cansa, que en
    Linux son dos minutos largos. Y eso ocurriría dentro de `POST .../enviar`, o sea con el
    camarero esperando. Los bytes ya están hechos por `python-escpos`, que es lo que importaba; lo
    único que hace falta aquí es un canal con reloj.
    """
    with socket.create_connection((host, puerto), timeout=espera) as s:
        s.settimeout(espera)
        s.sendall(datos)


def enviar(datos: bytes, a_donde: str) -> dict:
    """Manda los bytes al destino indicado. Devuelve qué ha pasado; no lanza por fallo de la
    impresora (ver la decisión 3 de la cabecera)."""
    if not a_donde:
        return {"ok": False, "motivo": "sin destino configurado"}
    try:
        if a_donde.startswith("/") or a_donde.startswith("./"):
            _a_fichero(a_donde, datos)
            return {"ok": True, "via": "fichero", "destino": a_donde}
        host, _, puerto = a_donde.partition(":")
        _a_red(host, int(puerto or 9100), datos)
        return {"ok": True, "via": "red", "destino": f"{host}:{puerto or 9100}"}
    except (OSError, ValueError) as e:
        # `PermissionError` de `_a_fichero` es un `OSError`, así que cae aquí: un destino fuera de
        # la carpeta permitida se cuenta como impresora que no responde, no como fallo del TPV.
        # Aquí sí se traga: una impresora sin papel no puede impedir que la comanda entre en
        # cocina, que ya está en la pantalla y en la base de datos. Se devuelve el motivo para
        # que quien llama lo pueda enseñar o apuntar.
        return {"ok": False, "motivo": f"{type(e).__name__}: {e}"}


def imprimir_comanda(comanda: dict, estacion: str) -> dict:
    """Imprime la parte de una comanda que le toca a una estación, si todo está encendido."""
    if not activa():
        return {"ok": False, "motivo": "impresión apagada"}
    a_donde = destino(estacion)
    if not a_donde:
        return {"ok": False, "motivo": f"la estación {estacion} no tiene impresora"}
    if not HAY_ESCPOS:
        return {"ok": False, "motivo": FALTA_LA_BIBLIOTECA}
    return enviar(construir(comanda, estacion, ancho()), a_donde)


# ─────────────── Lo que ve y toca el encargado ───────────────
router = APIRouter(prefix="/api/impresion", tags=["impresion"])


@router.get("")
def estado_impresion(u: dict = Depends(exige("encargado"))):
    """Cómo está la impresión y a dónde va el papel de cada estación.

    Lo lee quien instala el local: sin esto, la única manera de saber si una impresora está
    configurada es mirar la tabla `ajustes` a mano.
    """
    estaciones = q("SELECT clave, nombre FROM estaciones WHERE activa ORDER BY orden, clave")
    return {"activa": activa(), "ancho": ancho(), "biblioteca": HAY_ESCPOS,
            "estaciones": [{**e, "destino": destino(e["clave"])} for e in estaciones]}


@router.post("/prueba")
def prueba_de_impresion(estacion: str, u: dict = Depends(exige("encargado"))):
    """Manda una comanda de mentira a la impresora de esa estación, para probar la instalación.

    No mira el interruptor general a propósito: se usa justo para comprobar que la impresora
    responde ANTES de encenderlo. Lo que sí mira es que haya destino y biblioteca.
    """
    if not q1("SELECT clave FROM estaciones WHERE clave=%s", (estacion,)):
        raise HTTPException(404, "Esa sección de cocina no existe")
    if not HAY_ESCPOS:
        raise HTTPException(503, FALTA_LA_BIBLIOTECA)
    a_donde = destino(estacion)
    if not a_donde:
        raise HTTPException(409, f"La estación {estacion} no tiene impresora configurada "
                                 f"(ajuste «impresora_{estacion}»)")
    ejemplo = {"pedido_id": 0, "mesa": "PRUEBA", "tipo": "sala", "camarero": u["nombre"],
               "desde": datetime.now(),
               "lineas": [{"cantidad": 1, "producto": "Comanda de prueba",
                           "modificadores": [{"nombre": "si lees esto, la impresora va"}],
                           "notas": None}]}
    return {"estacion": estacion, **enviar(construir(ejemplo, estacion, ancho()), a_donde)}


# ─────────────── El cajón portamonedas (mejora 7) ───────────────
# El cajón no tiene cable propio: va enchufado a la impresora de tique y se abre mandándole un
# pulso por el mismo canal por el que se le manda el papel. De ahí que viva en este módulo.
def destino_caja() -> str:
    """La impresora de la barra, de la que cuelga el cajón. Vacío = no hay cajón."""
    return _ajuste("impresora_caja", "")


def pin_cajon() -> int:
    """Contacto del RJ-11: 2 o 5 según el fabricante. Con el que no es, no pasa nada: ni se abre ni
    da error, que es el fallo más desesperante de montar esto."""
    try:
        return 5 if int(_ajuste("cajon_pin", "2")) == 5 else 2
    except ValueError:
        return 2


def bytes_del_pulso() -> bytes:
    """El pulso de apertura, generado por `python-escpos` (`cashdraw`), no a mano."""
    if not HAY_ESCPOS:
        raise HTTPException(503, FALTA_LA_BIBLIOTECA)
    p = Dummy()
    p.cashdraw(pin_cajon())
    return p.output


def abrir_cajon() -> dict:
    """Abre el cajón, si hay cajón que abrir.

    No mira `impresion_activa`: ese interruptor es el del papel de cocina, y un local puede querer
    cajón sin querer comandas impresas. Lo que decide aquí es si `impresora_caja` está puesta.
    """
    a_donde = destino_caja()
    if not a_donde:
        return {"ok": False, "motivo": "no hay cajón configurado (ajuste «impresora_caja»)"}
    if not HAY_ESCPOS:
        return {"ok": False, "motivo": FALTA_LA_BIBLIOTECA}
    return {**enviar(bytes_del_pulso(), a_donde), "pin": pin_cajon()}


def abrir_y_apuntar(u: dict, detalle: str) -> dict:
    """Abre el cajón POR ALGO QUE NO ES UN COBRO, y lo deja escrito pase lo que pase.

    Un solo criterio para las cuatro aperturas sin venta detrás —el botón de la barra, la apertura
    de caja, el cierre Z y un movimiento de caja—, y es el del botón: **lo auditable es que alguien
    pidió abrirlo, no que el hardware obedeciera**. Antes tres de ellas apuntaban solo si el cajón
    contestaba, de modo que en la configuración de fábrica, que es sin cajón, las aperturas de caja
    no dejaban absolutamente nada. El apunte dice en `despues` si se abrió o no, que es la
    información que faltaba, en vez de callar la apertura entera.

    Un cobro en efectivo NO pasa por aquí: esa apertura ya está justificada en `pagos` y apuntarla
    sería ruido. Lo que sí se apunta de un cobro es el cajón que falla (ver `CAJON_FALLIDO`).
    """
    resultado = abrir_cajon()
    # El verbo cambia según lo que haya pasado, y no es cosmético: con `CAJON_ABIERTO` para las dos
    # cosas, la auditoría se leía «Cajón abierto sin cobro» con un `despues` que decía «no se ha
    # abierto», o sea que el renglón se contradecía consigo mismo. Quien audita lee el verbo.
    auditoria.apuntar(u,
                      auditoria.CAJON_ABIERTO if resultado["ok"] else auditoria.CAJON_FALLIDO,
                      "caja", None, antes="cerrado",
                      despues="abierto" if resultado["ok"]
                              else f"no se ha abierto: {resultado['motivo']}"[:200],
                      detalle=detalle)
    return resultado


router_caja = APIRouter(prefix="/api/caja", tags=["caja"])


class AperturaCajon(BaseModel):
    motivo: str = Field(min_length=3, max_length=120)


# Estas dos rutas son `def` y no `async def`, y así tienen que quedarse: FastAPI corre una ruta
# síncrona en su propio hilo, así que el socket del cajón no toca el bucle de eventos. Pasarlas a
# `async def` sin más las metería en el bucle y volvería a parar el servicio entero mientras una
# impresora apagada no contesta, que es el fallo que se arregló en los seis sitios de `main.py`.
@router_caja.post("/cajon")
def abrir_cajon_a_mano(d: AperturaCajon, u: dict = Depends(exige("camarero", "encargado"))):
    """Abre el cajón sin que haya un cobro detrás: dar cambio, sacar un billete para el proveedor.

    **Esta es la apertura que se audita**, y es el sentido de que exista el botón en vez de dejar
    que cada uno tire del cajón a mano: una apertura con un cobro detrás ya está justificada en
    `pagos`, y una sin cobro no tiene más justificación que lo que diga quien la hizo. Por eso el
    motivo es obligatorio y queda escrito con su nombre y su hora (mejora 2).
    """
    resultado = abrir_y_apuntar(u, d.motivo.strip())
    if not resultado["ok"]:
        # El apunte se hace igual aunque el cajón no responda: lo que hay que poder auditar es que
        # alguien pidió abrirlo, no que el hardware obedeciera.
        raise HTTPException(409, f"No se ha podido abrir el cajón: {resultado['motivo']}")
    return resultado


@router_caja.get("/cajon")
def estado_del_cajon(u: dict = Depends(exige("encargado"))):
    """Si hay cajón configurado y por dónde se abre. Lo mira quien instala el local."""
    return {"configurado": bool(destino_caja()), "destino": destino_caja(),
            "pin": pin_cajon(), "biblioteca": HAY_ESCPOS}
