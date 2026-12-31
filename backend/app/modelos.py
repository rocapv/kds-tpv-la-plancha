"""Modelos de entrada, todos juntos.

Esto salió de `main.py` al trocearlo (mejora 20). **No se cambió una línea de código: se movió.**
Lo que decidió el corte fueron las cabeceras de sección que ya tenía el fichero.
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
from . import auditoria, comanda, gestoria, intentos, modificadores, pantallas_kds, parque
from . import pasarela
from . import rutas_seguridad
from .db import conn, q, q1
from .simulacion import simulacion


class Login(BaseModel):
    pin: str | None = Field(None, min_length=4, max_length=4)
    empleado_id: int | None = None          # entrada de gestión: número de empleado…
    contrasena: str | None = Field(None, min_length=6, max_length=100)   # …y contraseña




class NuevoPedido(BaseModel):
    tipo: str = "sala"
    comensales: int | None = Field(None, ge=1, le=30)
    mesa_id: int | None = None
    cliente: str | None = None




class NuevaLinea(BaseModel):
    producto_id: int
    cantidad: int = Field(1, ge=1, le=50)
    notas: str | None = Field(None, max_length=120)
    # Qué se ha elegido de cada grupo de modificadores (36_modificadores.sql). El tope de 20 no es
    # por el precio sino por el papel: una comanda con treinta extras no se lee en la plancha.
    modificadores: list[int] | None = Field(None, max_length=20)




class CambioEstado(BaseModel):
    estado: str




class Cobro(BaseModel):
    metodo: str
    entregado_cent: int | None = None




class NuevoEmpleado(BaseModel):
    nombre: str = Field(min_length=2, max_length=60)
    apellidos: str | None = Field(None, max_length=80)
    rol: str = "camarero"
    escalafon: str = "base"
    pin: str | None = Field(None, pattern=r"^\d{4}$")      # vacío = lo genera el servidor
    contrasena: str | None = Field(None, min_length=6, max_length=100)
    activo: bool = True




class CambioEmpleado(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=60)
    apellidos: str | None = Field(None, max_length=80)
    rol: str | None = None
    escalafon: str | None = None
    pin: str | None = Field(None, pattern=r"^\d{4}$")
    contrasena: str | None = Field(None, min_length=6, max_length=100)
    activo: bool | None = None




class DatosFactura(BaseModel):
    tipo: str = "simplificada"
    cliente_nif: str | None = Field(None, max_length=20)
    cliente_nombre: str | None = Field(None, max_length=80)
    cliente_direccion: str | None = Field(None, max_length=120)




class NuevoProducto(BaseModel):
    categoria_id: int
    nombre: str = Field(min_length=2, max_length=60)
    precio_cent: int = Field(ge=0, le=100000)
    estacion: str
    alergenos: str | None = Field(None, max_length=120)      # texto libre (se recalcula)
    alergenos_claves: list[str] | None = None                # catálogo: lo que manda
    inventario_id: int | None = None
    foto: str | None = Field(None, max_length=200)
    orden: int = Field(0, ge=0, le=127)




class CambioProducto(BaseModel):
    categoria_id: int | None = None
    nombre: str | None = Field(None, min_length=2, max_length=60)
    precio_cent: int | None = Field(None, ge=0, le=100000)
    estacion: str | None = None
    alergenos: str | None = Field(None, max_length=120)
    alergenos_claves: list[str] | None = None
    inventario_id: int | None = None
    foto: str | None = Field(None, max_length=200)
    orden: int | None = Field(None, ge=0, le=127)
    activo: bool | None = None
    disponible: bool | None = None




class NuevaCategoria(BaseModel):
    nombre: str = Field(min_length=2, max_length=40)
    color: str = Field("#888888", pattern=r"^#[0-9a-fA-F]{6}$")
    orden: int = Field(0, ge=0, le=127)




class CambioCategoria(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=40)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    orden: int | None = Field(None, ge=0, le=127)
    activa: bool | None = None




class NuevoPago(BaseModel):
    metodo: str
    lineas: list[int] | None = None       # pago de unas líneas concretas
    importe_cent: int | None = None       # o un importe suelto (división en partes)
    entregado_cent: int | None = None
    concepto: str | None = Field(None, max_length=60)




class AperturaCaja(BaseModel):
    fondo_cent: int = Field(ge=0)




class MovimientoCaja(BaseModel):
    tipo: str
    importe_cent: int = Field(gt=0)
    motivo: str = Field(max_length=80)




class CierreCaja(BaseModel):
    contado_cent: int = Field(ge=0)
    retirada_cent: int = Field(0, ge=0)
    recuento: dict[str, int] | None = None      # desglose por billetes y monedas
    notas: str | None = Field(None, max_length=200)




class LineaSolicitada(BaseModel):
    producto_id: int
    # El tope de aquí es una barrera contra lo absurdo (nadie pide mil cafés ni por error de
    # dedo), no la regla del local: quien decide cuántas unidades admite una comanda es el
    # filtro de `pedido_cliente`, que además EXPLICA por qué la para. Un 422 seco de validación
    # le diría al cliente «Input should be less than or equal to 20», que no ayuda a nadie.
    cantidad: int = Field(1, ge=1, le=999)
    notas: str | None = Field(None, max_length=120)




class Solicitud(BaseModel):
    mesa_id: int | None = None
    cliente: str | None = Field(None, max_length=60)
    nota: str | None = Field(None, max_length=160)
    lineas: list[LineaSolicitada] = Field(min_length=1, max_length=40)




class LineaAlbaran(BaseModel):
    inventario_id: int
    cantidad: float = Field(gt=0)
    coste_cent: int | None = Field(None, ge=0)




class EntradaAlmacen(BaseModel):
    """Lo que trae el repartidor: un albarán con su proveedor y sus líneas."""
    proveedor: str = Field(min_length=1, max_length=60)
    documento: str | None = Field(None, max_length=40)
    lineas: list[LineaAlbaran] = Field(min_length=1, max_length=60)




class AjusteAlmacen(BaseModel):
    """Una corrección a mano: merma (se ha caído), recuento (he contado) o ajuste."""
    cantidad: float                                   # positiva entra, negativa sale
    motivo: str = "ajuste"
    nota: str | None = Field(None, max_length=160)




class LineaReceta(BaseModel):
    inventario_id: int
    cantidad: float = Field(gt=0)




class Receta(BaseModel):
    lineas: list[LineaReceta] = Field(max_length=30)




class CajaPuesto(BaseModel):
    """La caja de un puesto en el plano: dónde está, cuánto ocupa y cómo se llama."""
    nombre: str | None = Field(None, min_length=1, max_length=40)
    x: int | None = Field(None, ge=0, le=99)
    y: int | None = Field(None, ge=0, le=99)
    ancho: int | None = Field(None, ge=6, le=100)
    alto: int | None = Field(None, ge=6, le=100)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")




class Ajuste(BaseModel):
    valor: str = Field(max_length=200)


# Ojo con el nombre: `PATCH /api/pedidos/{id}/comensales` (que ya existía) dice CUÁNTOS son, y es
# lo que pinta la ocupación de sala. Esto de aquí es QUIÉNES son y qué ha pedido cada uno, y va
# por `/grupo` para que no se confundan al leerlas en la lista de rutas.
# Quién ocupa cada sitio y de quién es cada plato. Todo opcional: una línea sin comensal es «de
# la mesa», y una mesa sin comensales funciona como toda la vida.
class NuevoComensal(BaseModel):
    sitio: int | None = Field(None, ge=1, le=30)
    nombre: str | None = Field(None, max_length=40)




class NombreComensal(BaseModel):
    nombre: str | None = Field(None, max_length=40)




class DuenoDeLinea(BaseModel):
    comensal_id: int | None = None      # None = de la mesa


# Cobrar comensal a comensal, o dividir a partes iguales. Lo que decide cuánto le toca a cada uno
# está en `cuenta.py`; aquí solo se registra el cobro, con las mismas reglas de caja de siempre.
class CobroDeComensal(BaseModel):
    metodo: str
    entregado_cent: int | None = None
    con_compartido: bool = True        # ¿se lleva su parte de lo que comparte la mesa?


class NuevoAlergeno(BaseModel):
    clave: str = Field(pattern=r"^[a-z0-9_]{2,20}$")
    nombre: str = Field(min_length=2, max_length=40)
    icono: str = Field("⚠", max_length=8)
    gravedad: str = "grave"
    presente_en: str = Field("", max_length=200)
    protocolo: str = Field(min_length=10)
    orden: int = Field(0, ge=0, le=127)




class CambioAlergeno(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=40)
    icono: str | None = Field(None, max_length=8)
    gravedad: str | None = None
    presente_en: str | None = Field(None, max_length=200)
    protocolo: str | None = Field(None, min_length=10)
    orden: int | None = Field(None, ge=0, le=127)


class NuevaEstacion(BaseModel):
    clave: str = Field(pattern=r"^[a-z0-9_]{2,20}$")
    nombre: str = Field(min_length=2, max_length=40)
    icono: str = Field("🍳", max_length=8)
    orden: int = Field(0, ge=0, le=127)




class CambioEstacion(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=40)
    icono: str | None = Field(None, max_length=8)
    orden: int | None = Field(None, ge=0, le=127)
    activa: bool | None = None




# `NuevaPantallaKds` y no `NuevaPantalla`, que es como se llamaba. **Había DOS clases con el mismo
# nombre en este fichero**: esta, el perfil de una pantalla de cocina, y la de más abajo, el alta de
# una pantalla de mesa (`mesa_id` + `nombre`). Hoy no rompe nada, y conviene entender por qué: FastAPI
# lee la anotación al decorar la ruta, y cuando se decora `crear_pantalla` esta clase todavía es la
# buena; la de abajo la sustituye después, a tiempo para su propia ruta. O sea que funciona **por el
# orden del fichero**, que es una base malísima: reordenar las secciones, o importar las dos clases a
# un módulo de modelos, hace que una pise a la otra y una ruta empiece a validar contra el modelo
# equivocado sin que nada falle al arrancar. Se renombra antes de trocear el fichero (mejora 20),
# que es justo el movimiento que lo habría roto.
class NuevaPantallaKds(BaseModel):
    clave: str = Field(pattern=r"^[a-z0-9_]{2,20}$")
    nombre: str = Field(min_length=2, max_length=40)
    icono: str = Field("🔔", max_length=8)
    estaciones: str = Field("", max_length=200)          # vacío = todas (pase)
    orden: int = Field(0, ge=0, le=127)




class CambioPantalla(BaseModel):
    nombre: str | None = Field(None, min_length=2, max_length=40)
    icono: str | None = Field(None, max_length=8)
    estaciones: str | None = Field(None, max_length=200)
    orden: int | None = Field(None, ge=0, le=127)
    activa: bool | None = None




class ElementoPlano(BaseModel):
    tipo: str
    nombre: str = Field("", max_length=40)
    mesa_id: int | None = None
    puesto: str | None = Field(None, max_length=20)
    x: int = Field(0, ge=0, le=1000)
    y: int = Field(0, ge=0, le=1000)
    ancho: int = Field(60, ge=4, le=1000)
    alto: int = Field(60, ge=4, le=1000)
    forma: str = "rect"
    icono: str = Field("", max_length=8)
    color: str = Field("#3a3f49", max_length=7)
    z: int = Field(1, ge=0, le=20)




class CambioElemento(BaseModel):
    nombre: str | None = Field(None, max_length=40)
    mesa_id: int | None = None
    puesto: str | None = Field(None, max_length=20)
    x: int | None = Field(None, ge=0, le=1000)
    y: int | None = Field(None, ge=0, le=1000)
    ancho: int | None = Field(None, ge=4, le=1000)
    alto: int | None = Field(None, ge=4, le=1000)
    forma: str | None = None
    icono: str | None = Field(None, max_length=8)
    color: str | None = Field(None, max_length=7)


class Destino(BaseModel):
    puesto: str | None = None                       # None = quitar del plano
    x: int | None = Field(None, ge=0, le=100)       # posición de la ficha, en % del plano
    y: int | None = Field(None, ge=0, le=100)


# Tres cosas que el sistema ya sabía pero no contaba: cuánta gente hay dentro, quién lleva
# esperando y cuánto dura cada tramo de la visita. No hace falta ninguna cámara: todo esto
# está fechado en la base de datos desde el primer día.
class Comensales(BaseModel):
    comensales: int = Field(ge=1, le=30)


# Con la mesa vinculada por QR ya se sabe quién pide y desde dónde, así que la comanda entra
# sola en cocina. Lo que no pasa el filtro se queda esperando **con el motivo escrito**, para que
# la sala decida en dos segundos y el cliente sepa por qué su pedido no ha salido.
class PedidoDeMesa(BaseModel):
    lineas: list[LineaSolicitada] = Field(min_length=1, max_length=60)
    nota: str | None = Field(None, max_length=160)




class AjusteLinea(BaseModel):
    id: int
    cantidad: int = Field(ge=0, le=99)      # 0 = quitarla




class ResolucionSolicitud(BaseModel):
    lineas: list[AjusteLinea] = Field(default_factory=list)
    motivo: str | None = Field(None, max_length=200)


# La máquina de cobrar ya estaba hecha para el TPV: `cuenta.cobro_de()` decide cuánto le toca a
# cada uno y `_registrar_pago()` apunta el cobro y cierra el pedido cuando se salda. Aquí NO se
# vuelve a escribir nada de eso —una segunda copia de la lógica del dinero es como se acaba
# cobrando dos veces distintas por lo mismo—: solo se le abre la puerta al teléfono del cliente.
#
# Tres cosas que esta ruta hace distintas de la del camarero, y las tres a propósito:
#
#   · **De quién es el dinero lo dice el token, no el cuerpo.** El comensal se busca por
#     `comensales.dispositivo`, que es el token de la visita. Si viniera en el cuerpo, un móvil
#     sentado en la mesa podría pagar —o dejar a medias— lo de otro con solo cambiar un número.
#   · **El método no se elige.** Lo fija el servidor a «app». Desde un teléfono no se puede pagar
#     en efectivo, y dejar que el cliente escriba el método es dejarle marcar como cobrado en
#     metálico algo que nadie ha metido en el cajón.
#   · **Repetir no cobra dos veces.** El móvil del cliente está en una mesa con mal wifi y va a
#     reintentar: el middleware de idempotencia ya guarda la respuesta por `Idempotency-Key`, así
#     que basta con que el teléfono mande la misma clave en los reintentos de un mismo pago.
class PagoDesdeLaApp(BaseModel):
    todo: bool = False                 # pagar la cuenta entera de la mesa, no solo lo propio
    con_compartido: bool = True        # llevarse su parte del pan y de la botella


# El cliente pide su factura donde ya está: en la mesa, con el móvil en la mano. Lo que decide esta
# ruta no es cómo se numera —eso es de `facturacion.py`— sino **de qué es la factura**:
#
#   · `mio`  → el cobro de esta persona. El que se usa cuando la mesa paga a escote.
#   · `mesa` → la cuenta entera, y solo cuando está saldada del todo.
#
# Y una cosa que NO decide el cuerpo de la petición: de quién es el cobro. Igual que al pagar, eso
# lo dice el token de la visita. Si viniera en el cuerpo, cualquiera sentado en la mesa podría
# sacar la factura de otro con sus datos fiscales dentro.
class FacturaDesdeLaApp(BaseModel):
    alcance: str = "mio"                       # "mio" (mi cobro) | "mesa" (la cuenta entera)
    nif: str | None = Field(None, max_length=20)
    nombre: str | None = Field(None, max_length=80)
    direccion: str | None = Field(None, max_length=120)
    usar_mi_cuenta: bool = False               # coger los datos fiscales del perfil de cliente


# La pantalla de la mesa pide un código, lo enseña unos segundos y vuelve a pedir otro. El
# teléfono que lo lee abre la visita de esa mesa y se queda unido hasta que el grupo se va.
class Canje(BaseModel):
    codigo: str = Field(min_length=4, max_length=16)
    alias: str | None = Field(None, max_length=40)




class NuevaPantalla(BaseModel):
    mesa_id: int
    nombre: str | None = Field(None, max_length=40)


# La puerta de la calle. Un cliente entra con su correo y su contraseña, y se queda dentro hasta
# que sale: su token no caduca solo. Lo que abre ese token es lo suyo —su perfil, sus pedidos, sus
# facturas— y **nada del local**: ni cocina, ni caja, ni ajustes.
class AltaCliente(BaseModel):
    email: str = Field(max_length=120)
    contrasena: str = Field(min_length=8, max_length=100)
    nombre: str | None = Field(None, max_length=60)




class EntrarCliente(BaseModel):
    email: str = Field(max_length=120)
    contrasena: str = Field(max_length=100)




class PerfilCliente(BaseModel):
    nombre: str | None = Field(None, max_length=60)
    telefono: str | None = Field(None, max_length=20)
    nif: str | None = Field(None, max_length=20)
    razon_social: str | None = Field(None, max_length=80)
    direccion: str | None = Field(None, max_length=120)
    factura_auto: bool | None = None




class CambioClave(BaseModel):
    actual: str = Field(max_length=100)
    nueva: str = Field(min_length=8, max_length=100)


# El cliente reserva desde la calle y, si quiere, deja pedido. Ese pedido NO entra en cocina al
# reservar: se queda esperando y sale solo un rato antes de la hora. Quien lo suelta es el bucle
# de abajo, para que no dependa de que alguien tenga una pantalla abierta.
class LineaReserva(BaseModel):
    producto_id: int
    cantidad: int = Field(1, ge=1, le=20)
    notas: str | None = Field(None, max_length=120)




class NuevaReserva(BaseModel):
    hora: datetime
    comensales: int = Field(ge=1, le=30)
    nombre: str = Field(min_length=2, max_length=60)
    telefono: str | None = Field(None, max_length=20)
    zona: str | None = None
    nota: str | None = Field(None, max_length=200)
    lineas: list[LineaReserva] = Field(default_factory=list, max_length=40)
    # Solo lo usa la sala (el planning: «esta mesa, a esta hora»). El alta pública lo ignora:
    # desde internet se pide hora y zona, y la mesa la pone el local.
    mesa_id: int | None = None




class MesaDeReserva(BaseModel):
    mesa_id: int
