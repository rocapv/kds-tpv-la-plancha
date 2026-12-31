"""Cobro con tarjeta por pasarela: el adaptador entero, **apagado** (33_pasarela.sql).

Lo que hay aquí es todo lo que hace falta para cobrar con una pasarela de verdad menos una cosa:
dar de alta el comercio. No hay proveedor, no hay credenciales, no se llama a ninguna dirección, no
se importa ningún cliente de red y el interruptor viene a «no». El día que se contrate una pasarela,
lo que se escribe es **una clase** —la que hable con ese proveedor— y se rellenan los ajustes; ni el
esquema, ni los estados, ni el cuadre, ni las rutas se tocan.

**Por qué está apagado y no a medias.** Una pasarela a medias cobra a medias, y un cobro a medias es
dinero de un cliente en el limbo. Mientras `pasarela_activa` sea «no» —que es como nace— todas las
rutas contestan 409 y ni siquiera se construye el adaptador.

── Las cuatro piezas ──

1. **La interfaz** (`Pasarela`). Dos operaciones, `autorizar` y `devolver`, y nada más: lo demás
   (numerar el cobro, apuntarlo en la caja, cuadrarlo) es del local y no del proveedor. Un adaptador
   que además tocara la base de datos haría que cambiar de proveedor fuera rehacer la caja.

2. **Los estados.** `iniciado → autorizado | rechazado`, y `autorizado → devuelto`. Se comprueban
   contra `TRANSICIONES` en un solo sitio, porque la mitad de los líos de una pasarela son un cobro
   que vuelve a cobrarse o una devolución sobre algo que nunca se autorizó.

3. **El enganche con la caja.** Solo un cobro autorizado escribe en `pagos`, con el método
   «pasarela» que estrena la migración. A partir de ahí el pedido se cierra como con cualquier otro
   cobro y el cierre Z lo separa solo en `por_metodo`.

4. **El cuadre** (`cuadre`). Lo que la pasarela dice que cobró frente a lo que hay apuntado en la
   caja, día por día, con los tres descuadres que de verdad pasan: cobrado y no apuntado, apuntado
   sin cobro detrás, y cobros que se quedaron iniciados porque el cliente cerró el navegador.

── Lo que este módulo NO hace, a propósito ──

· **No hay adaptador de ningún proveedor real.** El único que viene es `PasarelaDePruebas`, que
  simula autorización y rechazo sin red. Integrar Redsys (o quien sea) no es trabajo de código sino
  de contrato: hasta que haya comercio dado de alta, un adaptador con la firma HMAC de un proveedor
  es código que nadie ha podido probar nunca contra nada.
· **Una devolución no toca `pagos`.** La venta está facturada y una factura emitida no se reescribe
  (ver `facturacion.verificar_cadena`): lo que corresponde es una factura rectificativa, que no está
  hecha. El cobro queda «devuelto», el cuadre lo lista aparte y dice que falta rectificar. Es lo
  honesto: borrar el pago dejaría la factura apuntando a una operación que ya no existe.
· **No se guarda ni se ve ni un dígito de ninguna tarjeta.** Ni aquí ni en la base de datos: el
  número de tarjeta lo teclea el cliente en la pasarela, nunca en el TPV. De la pasarela vuelve un
  código de autorización y una referencia, que es lo único que se apunta.
· **La clave de firma no está en `ajustes`.** `GET /api/ajustes` devuelve la tabla entera a
  cualquiera con sesión abierta, pantalla de cocina incluida. La clave se lee de la variable de
  entorno `KDS_PASARELA_CLAVE` y no sale por ninguna ruta; en `ajustes` solo están los datos que no
  son secretos (comercio, terminal, entorno, dirección), creados y vacíos.
"""
import os
import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import exige
from .db import conn, q, q1

METODO = "pasarela"                 # el valor que se escribe en `pagos.metodo`
MONEDA = "EUR"

INICIADO, AUTORIZADO, RECHAZADO, DEVUELTO = "iniciado", "autorizado", "rechazado", "devuelto"
ESTADOS = (INICIADO, AUTORIZADO, RECHAZADO, DEVUELTO)

# El único sitio donde se dice qué puede venir después de qué. Un cobro autorizado no se vuelve a
# autorizar y una devolución necesita algo autorizado debajo.
TRANSICIONES = {
    INICIADO: (AUTORIZADO, RECHAZADO),
    AUTORIZADO: (DEVUELTO,),
    RECHAZADO: (),
    DEVUELTO: (),
}

# Ajustes que tienen que estar rellenos para que una pasarela de verdad pueda trabajar. El de
# pruebas no necesita ninguno, que es lo que permite probar el camino entero sin dar de alta nada.
AJUSTES_DEL_COMERCIO = ("pasarela_comercio", "pasarela_terminal", "pasarela_url")

# La clave de firma, fuera de la base de datos. Ver la cabecera del módulo y 33_pasarela.sql.
VARIABLE_DE_LA_CLAVE = "KDS_PASARELA_CLAVE"

router = APIRouter(prefix="/api/pasarela", tags=["pasarela"])


# ─────────────── El aviso a las pantallas ───────────────
# `main.py` tiene el concentrador del WebSocket, y este módulo no puede importarlo sin montar un
# import circular: `main.py` ya importa este. Se deja el enganche puesto y **sin conectar**, que es
# lo que convierte esto en «listo para enchufar»: una línea en `main.py`
# (`pasarela.conectar_aviso(hub.emitir)`) hace que un cobro autorizado refresque las mesas como
# cualquier otro cobro. Esa línea es de quien sea dueño de `main.py`; aquí queda el sitio.
#
# Por eso las rutas de este módulo son `async def` aunque hoy no esperen a nada: si fueran
# síncronas, FastAPI las correría en un hilo sin bucle de eventos y el día que se conecte el aviso
# no habría dónde esperarlo. Mientras no esté conectado no se avisa a nadie, el cobro se apunta
# igual y la pantalla lo ve en el siguiente refresco.
_aviso = None


def conectar_aviso(funcion) -> None:
    """Enchufa el avisador de pantallas (en `main.py`, `hub.emitir`). Se espera una corrutina."""
    global _aviso
    _aviso = funcion


# ─────────────── La interfaz ───────────────
@dataclass(frozen=True)
class SolicitudDeCobro:
    """Lo que se le pide a la pasarela. Nada de aquí identifica a una persona ni a una tarjeta."""
    referencia: str                 # la nuestra, única, la que permite preguntar después
    importe_cent: int
    moneda: str = MONEDA
    concepto: str = ""
    # Solo lo mira `PasarelaDePruebas`, para decidir si simula un sí o un no. Un adaptador de
    # verdad lo ignora: lo que autoriza o rechaza es el banco, no el que pide el cobro. Va en la
    # solicitud y no en el constructor porque así es como funcionan los entornos de pruebas de los
    # proveedores —una tarjeta de prueba por desenlace— y el día que haya uno real el campo sobra
    # sin que haya que cambiar la interfaz.
    simulacion: str = "autoriza"


@dataclass(frozen=True)
class RespuestaDePasarela:
    """Lo que contesta. `autorizado` es lo único que decide si hay dinero."""
    autorizado: bool
    motivo: str | None = None               # por qué no, en castellano y para la pantalla
    autorizacion: str | None = None         # código de autorización del banco
    referencia_externa: str | None = None   # cómo llama el proveedor a esta operación
    detalle: str | None = None              # lo que se quiera dejar en el rastro


class Pasarela(ABC):
    """Lo que tiene que saber hacer un proveedor para enchufarse aquí.

    Dos métodos y ninguna base de datos. Un adaptador recibe una solicitud y devuelve una
    respuesta; quién numera el cobro, quién lo apunta en la caja y quién lo cuadra es cosa de este
    módulo. Escrito al revés, cambiar de proveedor sería rehacer la caja.
    """
    nombre: str = ""
    # Un adaptador que hable por la red lo pone a True; sirve para que `estado()` avise de que
    # encender eso saca tráfico del local, que trabaja sin salida a internet.
    usa_red: bool = False

    @abstractmethod
    def autorizar(self, solicitud: SolicitudDeCobro) -> RespuestaDePasarela:
        """Pide el cobro. No debe levantar excepción por un rechazo: un «no» es una respuesta."""

    @abstractmethod
    def devolver(self, solicitud: SolicitudDeCobro,
                 referencia_externa: str | None) -> RespuestaDePasarela:
        """Devuelve un cobro ya autorizado."""


class PasarelaDePruebas(Pasarela):
    """La que viene con el proyecto: simula los dos desenlaces y no toca la red.

    No es un adorno para que las pruebas pasen: es lo que permite recorrer el camino entero —cobro,
    autorización, apunte en caja, cierre del pedido y cuadre— sin dar de alta ningún comercio, que
    es justo lo que pedía esta mejora. El desenlace lo decide `solicitud.simulacion`, igual que en
    el entorno de pruebas de un proveedor lo decide la tarjeta de prueba que se usa.

    Lo que **no** hace, y es lo importante: no abre ningún socket, no importa ningún cliente HTTP y
    no tiene ninguna dirección a la que ir. Si alguien la confunde con un proveedor real, lo peor
    que puede pasar es que no cobre nada.
    """
    nombre = "pruebas"
    usa_red = False

    MOTIVO_RECHAZO = "La pasarela de pruebas ha simulado un rechazo"

    def autorizar(self, solicitud: SolicitudDeCobro) -> RespuestaDePasarela:
        if solicitud.simulacion == "rechaza":
            return RespuestaDePasarela(False, motivo=self.MOTIVO_RECHAZO,
                                       detalle="simulación: rechaza")
        if solicitud.simulacion != "autoriza":
            return RespuestaDePasarela(False, motivo="Simulación desconocida",
                                       detalle=f"simulación: {solicitud.simulacion}")
        return RespuestaDePasarela(
            True,
            autorizacion=f"P{solicitud.referencia[:6].upper()}",
            referencia_externa=f"pruebas-{solicitud.referencia}",
            detalle="simulación: autoriza")

    def devolver(self, solicitud: SolicitudDeCobro,
                 referencia_externa: str | None) -> RespuestaDePasarela:
        return RespuestaDePasarela(True, referencia_externa=referencia_externa,
                                   detalle="simulación: devolución aceptada")


# Los proveedores que hay. Uno, y es el de pruebas. **Aquí no se mete ningún proveedor real** sin
# comercio dado de alta: un adaptador con la firma de un banco que nadie ha podido probar nunca
# contra nada es peor que no tener adaptador, porque parece que funciona.
PROVEEDORES: dict[str, type[Pasarela]] = {PasarelaDePruebas.nombre: PasarelaDePruebas}


# ─────────────── Ajustes e interruptor ───────────────
def _ajuste(clave: str, por_defecto: str = "") -> str:
    fila = q1("SELECT valor FROM ajustes WHERE clave=%s", (clave,))
    return str(fila["valor"]).strip() if fila else por_defecto


def activa() -> bool:
    return _ajuste("pasarela_activa", "no").lower() in ("si", "sí", "1", "true")


def clave_de_firma() -> str:
    """La clave del comercio, de la variable de entorno. Nunca de `ajustes`, nunca de una ruta."""
    return (os.getenv(VARIABLE_DE_LA_CLAVE) or "").strip()


def entorno() -> str:
    valor = _ajuste("pasarela_entorno", "pruebas").lower()
    return valor if valor in ("pruebas", "produccion") else "pruebas"


def _espera_min() -> int:
    try:
        return int(_ajuste("pasarela_espera_min", "30"))
    except ValueError:
        return 30


def estado() -> dict:
    """Si se puede cobrar por pasarela y, si no, qué falta exactamente.

    **No devuelve ni un valor de credencial**, solo si están puestas. Un panel que enseña la clave
    para que el encargado compruebe que «está bien escrita» es la manera más común de regalarla.
    """
    nombre = _ajuste("pasarela_proveedor")
    clase = PROVEEDORES.get(nombre)
    falta = [c for c in AJUSTES_DEL_COMERCIO if not _ajuste(c)]
    necesita_comercio = bool(clase) and clase is not PasarelaDePruebas
    return {
        "activa": activa(),
        "proveedor": nombre or None,
        "proveedores_disponibles": sorted(PROVEEDORES),
        "proveedor_conocido": bool(clase),
        "entorno": entorno(),
        "usa_red": bool(clase and clase.usa_red),
        "clave_puesta": bool(clave_de_firma()),
        "clave_en": VARIABLE_DE_LA_CLAVE,
        "ajustes_sin_rellenar": falta if necesita_comercio else [],
        "lista": bool(activa() and clase and (not necesita_comercio
                                              or (not falta and clave_de_firma()))),
    }


def adaptador() -> Pasarela:
    """El adaptador configurado, o 409 diciendo qué falta.

    Las comprobaciones van en este orden porque es el orden en que se contesta a quien pregunta
    «¿por qué no cobra?»: primero el interruptor, después el proveedor y al final las credenciales.
    """
    e = estado()
    if not e["activa"]:
        raise HTTPException(409, "La pasarela de cobro está apagada. Se enciende en Ajustes, "
                                 "y antes hay que dar de alta el comercio")
    if not e["proveedor"]:
        raise HTTPException(409, "No hay ninguna pasarela dada de alta: falta «pasarela_proveedor»")
    if not e["proveedor_conocido"]:
        raise HTTPException(409, f"La pasarela «{e['proveedor']}» no tiene adaptador en este "
                                 f"sistema; las que hay son: {', '.join(e['proveedores_disponibles'])}")
    if e["ajustes_sin_rellenar"]:
        raise HTTPException(409, "Faltan datos del comercio: "
                                 + ", ".join(e["ajustes_sin_rellenar"]))
    if not e["lista"] and not e["clave_puesta"]:
        raise HTTPException(409, f"Falta la clave de firma del comercio, que se pone en la "
                                 f"variable de entorno {VARIABLE_DE_LA_CLAVE} y nunca en Ajustes")
    return PROVEEDORES[e["proveedor"]]()


# ─────────────── El cobro ───────────────
def _cobro(referencia: str) -> dict:
    c = q1("SELECT * FROM cobros_pasarela WHERE referencia=%s", (referencia,))
    if not c:
        raise HTTPException(404, "Ese cobro de pasarela no existe")
    return c


def _exigir_transicion(cobro: dict, nuevo: str) -> None:
    if nuevo not in TRANSICIONES[cobro["estado"]]:
        raise HTTPException(409, f"Un cobro {cobro['estado']} no puede pasar a {nuevo}")


def _anotar(cur, cobro_id: int, estado_: str, motivo=None, detalle=None) -> None:
    cur.execute("""INSERT INTO cobros_pasarela_eventos (cobro_id, estado, motivo, detalle)
                   VALUES (%s,%s,%s,%s)""",
                (cobro_id, estado_, (motivo or None), (detalle or None)))


def pendiente_de(pedido_id: int) -> int:
    """Lo que queda por cobrar de una mesa, con las mismas cuentas que la caja."""
    total = q1("""SELECT COALESCE(SUM(CASE WHEN estado<>'anulada'
                                      THEN cantidad*precio_cent END),0) AS total
                  FROM lineas_pedido WHERE pedido_id=%s""", (pedido_id,))["total"]
    pagado = q1("SELECT COALESCE(SUM(importe_cent),0) AS pagado FROM pagos WHERE pedido_id=%s",
                (pedido_id,))["pagado"]
    return int(total) - int(pagado)


def iniciar(pedido_id: int, importe_cent: int | None = None,
            simulacion: str = "autoriza") -> dict:
    """Abre un cobro en la pasarela. Todavía no hay dinero de nadie.

    Se exigen las mismas condiciones que para cobrar en caja —mesa abierta y nada sin enviar a
    cocina— y una más: **un solo cobro en curso por mesa**. Dos cobros iniciados a la vez sobre la
    misma cuenta es la manera de cobrarle dos veces al mismo cliente cuando los dos acaban
    autorizados; la pasarela no lo impide, así que lo impide el local.
    """
    adaptador()                        # 409 con el motivo si está apagada o sin configurar
    p = q1("SELECT id, estado FROM pedidos WHERE id=%s", (pedido_id,))
    if not p:
        raise HTTPException(404, "Pedido no encontrado")
    if p["estado"] != "abierto":
        raise HTTPException(409, f"El pedido está {p['estado']}")
    if q1("""SELECT id FROM lineas_pedido
             WHERE pedido_id=%s AND estado='pendiente'""", (pedido_id,)):
        raise HTTPException(409, "Hay líneas sin enviar a cocina")
    en_curso = q1("SELECT referencia FROM cobros_pasarela WHERE pedido_id=%s AND estado=%s",
                  (pedido_id, INICIADO))
    if en_curso:
        raise HTTPException(409, "Esta mesa ya tiene un cobro en curso en la pasarela "
                                 f"({en_curso['referencia']}): hay que resolverlo antes de abrir otro")

    pendiente = pendiente_de(pedido_id)
    importe = pendiente if importe_cent is None else int(importe_cent)
    if importe <= 0:
        raise HTTPException(409, "No queda nada por cobrar en esta mesa")
    if importe > pendiente:
        raise HTTPException(422, "No se puede cobrar más de lo pendiente")

    referencia = secrets.token_hex(16)
    e = estado()
    with conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO cobros_pasarela (referencia, proveedor, entorno, pedido_id,
                                                    importe_cent, moneda, estado)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (referencia, e["proveedor"], entorno(), pedido_id, importe, MONEDA, INICIADO))
        _anotar(cur, cur.lastrowid, INICIADO,
                detalle=f"pedido {pedido_id}, {importe} cent, simulación: {simulacion}")
    return {**publico(_cobro(referencia)), "pendiente_cent": pendiente,
            "concepto": f"Cobro con tarjeta del pedido {pedido_id}"}


def resolver(referencia: str, simulacion: str = "autoriza") -> dict:
    """Le pregunta a la pasarela y deja el cobro autorizado o rechazado.

    En una pasarela de verdad esto es lo que atiende la notificación del proveedor; aquí es una
    ruta que se llama a mano, porque no hay proveedor que notifique nada.

    Antes de preguntar se vuelve a mirar lo pendiente: entre que se abrió el cobro y ahora, alguien
    ha podido pagar en efectivo. Si ya no cabe, **no se le pide el cobro a la pasarela** —que es lo
    único que evita cobrar de más de verdad— y el cobro se queda iniciado para que se resuelva o se
    deje morir.
    """
    api = adaptador()
    cobro = _cobro(referencia)
    _exigir_transicion(cobro, AUTORIZADO)
    pendiente = pendiente_de(cobro["pedido_id"])
    if int(cobro["importe_cent"]) > pendiente:
        raise HTTPException(409, "La cuenta ha cambiado desde que se abrió este cobro: ahora "
                                 f"quedan {pendiente} céntimos y el cobro es de "
                                 f"{cobro['importe_cent']}")

    solicitud = SolicitudDeCobro(referencia=referencia, importe_cent=int(cobro["importe_cent"]),
                                 moneda=cobro["moneda"], simulacion=simulacion,
                                 concepto=f"Pedido {cobro['pedido_id']}")
    r = api.autorizar(solicitud)

    with conn() as c, c.cursor() as cur:
        if not r.autorizado:
            cur.execute("""UPDATE cobros_pasarela SET estado=%s, motivo=%s, resuelto_en=NOW()
                           WHERE id=%s AND estado=%s""",
                        (RECHAZADO, (r.motivo or "Rechazado por la pasarela")[:120],
                         cobro["id"], INICIADO))
            if not cur.rowcount:
                raise HTTPException(409, "Ese cobro ya se había resuelto")
            _anotar(cur, cobro["id"], RECHAZADO, motivo=r.motivo, detalle=r.detalle)
        else:
            pago_id = _apuntar_en_caja(cur, cobro)
            cur.execute("""UPDATE cobros_pasarela
                              SET estado=%s, pago_id=%s, autorizacion=%s, referencia_externa=%s,
                                  resuelto_en=NOW()
                            WHERE id=%s AND estado=%s""",
                        (AUTORIZADO, pago_id, r.autorizacion, r.referencia_externa,
                         cobro["id"], INICIADO))
            if not cur.rowcount:
                raise HTTPException(409, "Ese cobro ya se había resuelto")
            _anotar(cur, cobro["id"], AUTORIZADO, detalle=r.detalle)
    return publico(_cobro(referencia))


def _apuntar_en_caja(cur, cobro: dict) -> int:
    """Escribe el cobro en `pagos` y cierra la mesa si con esto queda saldada.

    Es la misma caja de siempre, con el método «pasarela»: no hay efectivo, así que no hay entregado
    ni cambio, y por eso no se llama a nada que los calcule.

    **Esto repite la parte final de `main._registrar_pago`** y no por gusto: `main.py` importa este
    módulo, así que importarlo de vuelta sería un ciclo. Lo que corresponde es que ese trozo de caja
    viva en un módulo propio del que tiren los dos, y eso es exactamente lo que va a hacer la mejora
    20 al partir `main.py`. Queda anotado para entonces.
    """
    cur.execute("""INSERT INTO pagos (pedido_id, metodo, concepto, importe_cent)
                   VALUES (%s,%s,%s,%s)""",
                (cobro["pedido_id"], METODO,
                 f"Pasarela {cobro['proveedor']} {cobro['referencia'][:8]}",
                 cobro["importe_cent"]))
    pago_id = cur.lastrowid
    cur.execute("SELECT COALESCE(SUM(importe_cent),0) AS pagado FROM pagos WHERE pedido_id=%s",
                (cobro["pedido_id"],))
    pagado = cur.fetchone()["pagado"]
    cur.execute("""SELECT COALESCE(SUM(CASE WHEN estado<>'anulada'
                                       THEN cantidad*precio_cent END),0) AS total
                   FROM lineas_pedido WHERE pedido_id=%s""", (cobro["pedido_id"],))
    if pagado >= cur.fetchone()["total"]:
        cur.execute("UPDATE pedidos SET estado='cobrado', cerrado_en=NOW() WHERE id=%s",
                    (cobro["pedido_id"],))
    return pago_id


def devolver(referencia: str, motivo: str | None = None) -> dict:
    """Devuelve un cobro autorizado. **No toca `pagos` ni la factura.**

    La venta está apuntada y puede estar facturada, y una factura emitida no se reescribe: lo que
    corresponde es una rectificativa, que no está hecha (ver la cabecera del módulo). Así que aquí
    el cobro pasa a «devuelto», queda el rastro con el motivo, y el cuadre lo lista aparte diciendo
    que falta rectificar. Dejarlo a medias y callarlo sería lo único peor.
    """
    api = adaptador()
    cobro = _cobro(referencia)
    _exigir_transicion(cobro, DEVUELTO)
    solicitud = SolicitudDeCobro(referencia=referencia, importe_cent=int(cobro["importe_cent"]),
                                 moneda=cobro["moneda"], concepto="Devolución")
    r = api.devolver(solicitud, cobro["referencia_externa"])
    if not r.autorizado:
        raise HTTPException(409, f"La pasarela no ha aceptado la devolución: "
                                 f"{r.motivo or 'sin motivo'}")
    with conn() as c, c.cursor() as cur:
        cur.execute("""UPDATE cobros_pasarela SET estado=%s, motivo=%s, devuelto_en=NOW()
                       WHERE id=%s AND estado=%s""",
                    (DEVUELTO, (motivo or "Devolución pedida en el local")[:120],
                     cobro["id"], AUTORIZADO))
        if not cur.rowcount:
            raise HTTPException(409, "Ese cobro ya no estaba autorizado")
        _anotar(cur, cobro["id"], DEVUELTO, motivo=motivo, detalle=r.detalle)
    return publico(_cobro(referencia))


async def _avisar() -> None:
    """Refresca las pantallas, si alguien ha conectado el aviso. Ver `conectar_aviso`."""
    if _aviso is not None:
        await _aviso("mesas")


def publico(c: dict) -> dict:
    """El cobro como se enseña. Sin identificadores internos de la base y sin credenciales."""
    return {"referencia": c["referencia"], "proveedor": c["proveedor"], "entorno": c["entorno"],
            "pedido_id": c["pedido_id"], "pago_id": c["pago_id"],
            "importe_cent": int(c["importe_cent"]), "moneda": c["moneda"],
            "estado": c["estado"], "motivo": c["motivo"], "autorizacion": c["autorizacion"],
            "referencia_externa": c["referencia_externa"],
            "iniciado_en": c["iniciado_en"], "resuelto_en": c["resuelto_en"],
            "devuelto_en": c["devuelto_en"]}


def eventos(referencia: str) -> list[dict]:
    c = _cobro(referencia)
    return q("""SELECT estado, motivo, detalle, creado_en FROM cobros_pasarela_eventos
                WHERE cobro_id=%s ORDER BY id""", (c["id"],))


# ─────────────── El cuadre ───────────────
def cuadre(dia: str) -> dict:
    """Lo que la pasarela dice que cobró frente a lo que hay apuntado en la caja.

    Las tres cosas que de verdad descuadran, y por qué cada una:

      · **Cobrado y no apuntado** (`sin_apuntar`): un cobro autorizado cuyo `pago_id` es NULL.
        Pasa cuando alguien deshace el cobro en caja: la clave ajena es `ON DELETE SET NULL`, así
        que el borrado no se lleva el rastro por delante y el descuadre sale aquí con nombre y
        apellidos. El dinero está en la pasarela y en el local no consta.
      · **Apuntado sin cobro detrás** (`apuntado_de_mas`): una fila de `pagos` con método
        «pasarela» que no cuelga de ningún cobro autorizado. No debería poder pasar —solo este
        módulo escribe ese método— y precisamente por eso se mira: si aparece, alguien ha escrito
        en `pagos` por otro sitio.
      · **Iniciados que se quedaron ahí** (`abandonados`): el cliente abrió el pago y cerró el
        navegador. No es un descuadre de dinero, pero sí lo que el encargado tiene que mirar antes
        de cerrar la caja, porque alguno puede estar autorizado al otro lado y sin notificar.

    El **cierre Z no entra en `ok`** a propósito: que un cobro llegue después del cierre es un aviso
    de calendario, no un descuadre de dinero. Se dice aparte (`tras_el_cierre`) para que se vea,
    porque las pruebas de este proyecto cierran la caja del día antes de llegar aquí y, sobre todo,
    porque en un local pasa igual: el Z se firma y entra un cobro de la pasarela cinco minutos
    después.

    Las devoluciones se listan en `devoluciones_sin_rectificar` y tampoco tumban el cuadre: el
    dinero salió, la venta sigue apuntada y lo que falta es una factura rectificativa, que no es
    cosa de la caja.
    """
    dia = _dia_valido(dia)
    # ── De qué día es un cobro ──
    # Del día en que se movió el dinero, no del día en que se abrió la ventana del pago:
    # `COALESCE(resuelto_en, iniciado_en)`. Importa en el único momento en que puede diferir, que es
    # el cambio de día: un cliente que abre el pago a las 23:58 y lo confirma a las 00:01 apunta su
    # fila en `pagos` con fecha del día siguiente, y contar el cobro en el día anterior inventaría
    # un descuadre en los dos días a la vez. Un cobro sin resolver no ha movido nada, así que
    # cuenta por el día en que se abrió, que es cuando hay que ir a mirarlo.
    DEL_DIA = "DATE(COALESCE(resuelto_en, iniciado_en))=%s"

    por_estado = {e: {"cobros": 0, "importe_cent": 0} for e in ESTADOS}
    for f in q(f"""SELECT estado, COUNT(*) AS cobros, COALESCE(SUM(importe_cent),0) AS importe_cent
                   FROM cobros_pasarela WHERE {DEL_DIA} GROUP BY estado""", (dia,)):
        por_estado[f["estado"]] = {"cobros": int(f["cobros"]),
                                   "importe_cent": int(f["importe_cent"])}

    # Lo que la pasarela cobró: autorizado más devuelto. Un cobro devuelto se cobró igual —el
    # dinero salió de la cuenta del cliente y volvió—, y su fila de `pagos` sigue ahí, así que
    # sacarlo de esta suma descuadraría el cuadre justo al revés.
    cobrado_cent = por_estado[AUTORIZADO]["importe_cent"] + por_estado[DEVUELTO]["importe_cent"]

    # Y lo que dice la caja: **todas** las filas de `pagos` con método «pasarela» de ese día, no
    # solo las que cuelgan de un cobro. Si se miraran únicamente las enganchadas, un apunte escrito
    # por otro sitio no saldría por ningún lado, que es justo el descuadre que hay que ver.
    caja = q1("""SELECT COUNT(*) AS pagos, COALESCE(SUM(importe_cent),0) AS importe_cent
                 FROM pagos WHERE metodo=%s AND DATE(pagado_en)=%s""", (METODO, dia))

    sin_apuntar = q(f"""SELECT referencia, importe_cent, resuelto_en FROM cobros_pasarela
                        WHERE {DEL_DIA} AND estado IN (%s,%s) AND pago_id IS NULL
                        ORDER BY id""", (dia, AUTORIZADO, DEVUELTO))

    apuntado_de_mas = q("""SELECT p.id AS pago_id, p.pedido_id, p.importe_cent, p.pagado_en
                           FROM pagos p
                           LEFT JOIN cobros_pasarela c
                                  ON c.pago_id=p.id AND c.estado IN (%s,%s)
                           WHERE p.metodo=%s AND DATE(p.pagado_en)=%s AND c.id IS NULL
                           ORDER BY p.id""", (AUTORIZADO, DEVUELTO, METODO, dia))

    # `<=` y no `<`: el plazo es «han pasado **al menos** N minutos». Con `<`, un plazo de cero
    # minutos —que significa «enséñamelos todos»— se dejaba fuera los cobros abiertos en el mismo
    # segundo en que se mira, porque `iniciado_en` tiene resolución de segundo y la comparación
    # salía falsa. No es una sutileza de prueba: con el plazo en cero es justo lo que el encargado
    # pide ver.
    abandonados = q(f"""SELECT referencia, importe_cent, pedido_id, iniciado_en
                        FROM cobros_pasarela
                        WHERE {DEL_DIA} AND estado=%s
                          AND iniciado_en <= NOW() - INTERVAL %s MINUTE
                        ORDER BY id""", (dia, INICIADO, _espera_min()))

    devoluciones = q(f"""SELECT referencia, importe_cent, motivo, devuelto_en FROM cobros_pasarela
                         WHERE {DEL_DIA} AND estado=%s ORDER BY id""", (dia, DEVUELTO))

    a = q1("""SELECT estado, z_ejercicio, z_numero, cerrado_en FROM arqueos WHERE fecha=%s""",
           (dia,))
    # Sin cierre firmado no hay nada «después del cierre», y la consulta se ahorra.
    tras_el_cierre = q(f"""SELECT referencia, importe_cent, resuelto_en FROM cobros_pasarela
                           WHERE {DEL_DIA} AND estado IN (%s,%s) AND resuelto_en > %s
                           ORDER BY id""",
                       (dia, AUTORIZADO, DEVUELTO, a["cerrado_en"])) if a and a["cerrado_en"] else []

    descuadre = cobrado_cent - int(caja["importe_cent"])
    return {
        "dia": dia,
        "pasarela": {"por_estado": por_estado, "cobrado_cent": cobrado_cent,
                     "devuelto_cent": por_estado[DEVUELTO]["importe_cent"]},
        "caja": {"pagos": int(caja["pagos"]), "importe_cent": int(caja["importe_cent"]),
                 "metodo": METODO},
        "descuadre_cent": descuadre,
        "sin_apuntar": sin_apuntar,
        "apuntado_de_mas": apuntado_de_mas,
        "abandonados": abandonados,
        "devoluciones_sin_rectificar": devoluciones,
        "arqueo": {"estado": a["estado"] if a else None,
                   "numero_z": f"Z{a['z_ejercicio']}/{a['z_numero']:05d}"
                               if a and a["z_numero"] else None,
                   "cerrado_en": a["cerrado_en"] if a else None},
        "tras_el_cierre": tras_el_cierre,
        "ok": descuadre == 0 and not sin_apuntar and not apuntado_de_mas,
    }


def _dia_valido(dia: str | None) -> str:
    if not dia:
        return date.today().strftime("%Y-%m-%d")
    try:
        return datetime.strptime(dia, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(422, f"El día tiene que ser aaaa-mm-dd, y llegó «{dia}»")


# ─────────────── Rutas ───────────────
class NuevoCobro(BaseModel):
    pedido_id: int
    importe_cent: int | None = None
    # Solo lo mira la pasarela de pruebas; ver `SolicitudDeCobro.simulacion`.
    simulacion: str = "autoriza"


class Resolucion(BaseModel):
    simulacion: str = "autoriza"


class Devolucion(BaseModel):
    motivo: str | None = None


@router.get("/estado")
def ver_estado(u: dict = Depends(exige("encargado"))):
    """Si la pasarela está lista y, si no, qué falta. Sin enseñar ninguna credencial."""
    return estado()


@router.post("/cobros", status_code=201)
def abrir_cobro(d: NuevoCobro, u: dict = Depends(exige("camarero", "encargado"))):
    """Abre el cobro. No mueve dinero ni cambia la mesa, así que no hay nada que avisar."""
    return iniciar(d.pedido_id, d.importe_cent, d.simulacion)


@router.get("/cobros/{referencia}")
def ver_cobro(referencia: str, u: dict = Depends(exige("camarero", "encargado"))):
    return {**publico(_cobro(referencia)), "eventos": eventos(referencia)}


@router.post("/cobros/{referencia}/resolver")
async def resolver_cobro(referencia: str, d: Resolucion,
                         u: dict = Depends(exige("camarero", "encargado"))):
    """Lo que en una pasarela de verdad sería la notificación del proveedor."""
    cobro = resolver(referencia, d.simulacion)
    await _avisar()            # la mesa puede haber quedado cobrada; ver `conectar_aviso`
    return cobro


@router.post("/cobros/{referencia}/devolver")
async def devolver_cobro(referencia: str, d: Devolucion, u: dict = Depends(exige("encargado"))):
    """Devolver dinero es de encargado, como deshacer un movimiento de caja."""
    cobro = devolver(referencia, d.motivo)
    await _avisar()
    return cobro


@router.get("/cuadre")
def ver_cuadre(dia: str | None = None, u: dict = Depends(exige("encargado"))):
    return cuadre(_dia_valido(dia))
