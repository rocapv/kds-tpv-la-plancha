"""Identidad de dispositivo para las pantallas de cocina (40_pantallas_kds.sql, mejora 17).

Hasta aquí una pantalla de cocina era cualquier navegador con una sesión abierta, y eso tiene dos
problemas distintos. El obvio: quien consiga un PIN ve las comandas desde cualquier sitio de la red.
Y el que de verdad duele a diario: la pantalla de la plancha está atornillada a la pared y alguien
tiene que teclear un PIN en ella cada vez que se reinicia, así que acaba con una sesión eterna o con
el PIN en un papel pegado al marco —que es peor que no tener PIN, porque además da la sensación de
que hay una llave—.

Lo que hay aquí le da identidad al **aparato**, no a la persona: un secreto de 64 hexadecimales que
se enseña una sola vez, se graba en esa pantalla y a partir de ahí la deja entrar sin PIN. Es el
mismo patrón que ya usaban las pantallas de mesa (`21_mesa_qr.sql`) y que lleva meses funcionando.

── Las dos tablas de «pantallas», que confunden ────────────────────────────────────────────────

`kds_pantallas` son **perfiles**: qué secciones de cocina enseña «el pase» o «la plancha». Un mismo
perfil puede estar en tres monitores. `kds_dispositivos`, la de aquí, son **los monitores**. Un
dispositivo apunta a un perfil, y si no apunta a ninguno ve el pase entero.

── Por qué el interruptor viene apagado ────────────────────────────────────────────────────────

Con `kds_exige_testigo` encendido, una pantalla sin testigo deja de ver comandas. Encenderlo antes de
haber dado de alta los monitores deja la cocina a ciegas en mitad de un servicio, y no es un riesgo
teórico: es exactamente lo que pasaría al actualizar un local que ya está en marcha. El orden es dar
de alta, grabar, comprobar y entonces encender. Mientras está apagado el testigo **ya funciona** —una
pantalla con testigo entra sin PIN, que es la mitad útil de la mejora— y lo único que no hace es ser
obligatorio. Queda anotado en `PENDIENTES.md` que ese es el último paso de la instalación.
"""
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from . import auditoria
from .auth import _token_de, exige, usuario_de_token
from .db import conn, q, q1

LARGO_DEL_SECRETO = 32          # bytes → 64 caracteres hexadecimales
CABECERA = "X-Pantalla-Kds"


def exige_testigo() -> bool:
    """El interruptor general. Apagado de fábrica: ver la cabecera del módulo."""
    fila = q1("SELECT valor FROM ajustes WHERE clave='kds_exige_testigo'")
    return bool(fila) and str(fila["valor"]).strip().lower() in ("si", "sí", "1", "true")


def de_secreto(secreto: str | None) -> dict | None:
    """El dispositivo que tiene ese secreto, si está vivo. Revocado o de baja, no vale."""
    if not secreto or len(secreto) != 64:
        return None
    return q1("""SELECT id, nombre, perfil FROM kds_dispositivos
                 WHERE secreto=%s AND activo AND revocado_en IS NULL""", (secreto,))


def _late(dispositivo_id: int) -> None:
    """Apunta el latido. Es lo único que permite saber qué pantalla está muerta sin ir a mirarla."""
    q("UPDATE kds_dispositivos SET visto_en=NOW() WHERE id=%s", (dispositivo_id,))


def de_la_peticion(x_pantalla_kds: str | None = Header(None)) -> dict | None:
    """El dispositivo que manda la petición, si manda un testigo válido. No levanta nada."""
    d = de_secreto((x_pantalla_kds or "").strip())
    if d:
        _late(d["id"])
    return d


def _sesion_opcional(authorization: str | None = Header(None),
                     x_token: str | None = Header(None)) -> dict | None:
    """La sesión, si la hay, sin cortar con 401. `auth.usuario` corta, y aquí no se puede cortar
    todavía: primero hay que mirar si viene el testigo de una pantalla."""
    return usuario_de_token(_token_de(authorization, x_token))


def pantalla_o_sesion(dispositivo: dict | None = Depends(de_la_peticion),
                      u: dict | None = Depends(_sesion_opcional)) -> dict:
    """Quién puede ver las comandas: un dispositivo emparejado, o una persona con sesión.

    Las dos cosas, y en este orden, por un motivo práctico: el monitor de la pared entra con su
    testigo y sin PIN —que es lo que hace que la mejora sirva de algo— y el encargado sigue pudiendo
    abrir el pase desde su tableta con su sesión de siempre.

    Con el interruptor ENCENDIDO, la sesión ya no basta: sin testigo no se ven comandas, que es lo
    que pedía el encargo. Apagado, se admite cualquiera de las dos.
    """
    if dispositivo:
        return {"via": "pantalla", "pantalla": dispositivo,
                "rol": "cocina", "nombre": dispositivo["nombre"], "id": None}
    if not u:
        raise HTTPException(401, "Hace falta una sesión o el testigo de una pantalla")
    if exige_testigo():
        raise HTTPException(403, "Esta cocina solo atiende a pantallas emparejadas: "
                                 "da de alta esta pantalla en Ajustes y graba su testigo")
    return {"via": "sesion", "pantalla": None, **u}


# ─────────────── Alta, listado y revocación ───────────────
router = APIRouter(prefix="/api/kds/monitores", tags=["pantallas-kds"])


class NuevoDispositivo(BaseModel):
    nombre: str = Field(min_length=2, max_length=40)
    perfil: str | None = Field(None, max_length=20)


@router.get("")
def listar(u: dict = Depends(exige("encargado"))):
    """Las pantallas emparejadas, con su último latido. **El secreto no sale de aquí jamás.**

    Se enseña una sola vez, al darla de alta. Si se pierde, se revoca y se da de alta otra: no hay
    «ver el secreto otra vez», porque una pantalla cuyo secreto se puede volver a leer desde una
    pantalla de ajustes no es un aparato identificado, es un ajuste más.
    """
    filas = q("""SELECT id, nombre, perfil, visto_en, creado_en, revocado_en, activo,
                        TIMESTAMPDIFF(SECOND, visto_en, NOW()) AS hace_s
                 FROM kds_dispositivos ORDER BY revocado_en IS NOT NULL, id""")
    return {"exige_testigo": exige_testigo(),
            "pantallas": [{**f, "viva": f["hace_s"] is not None and f["hace_s"] < 180}
                          for f in filas]}


@router.post("", status_code=201)
def dar_de_alta(d: NuevoDispositivo, u: dict = Depends(exige("encargado"))):
    """Empareja una pantalla y devuelve su testigo **una sola vez**."""
    if d.perfil and not q1("SELECT clave FROM kds_pantallas WHERE clave=%s AND activa", (d.perfil,)):
        raise HTTPException(404, "Ese perfil de pantalla no existe")
    secreto = secrets.token_hex(LARGO_DEL_SECRETO)
    with conn() as c, c.cursor() as cur:
        cur.execute("INSERT INTO kds_dispositivos (nombre, perfil, secreto) VALUES (%s,%s,%s)",
                    (d.nombre.strip(), d.perfil, secreto))
        nuevo = cur.lastrowid
    auditoria.apuntar(u, auditoria.PANTALLA_EMPAREJADA, "kds_dispositivos", nuevo,
                      antes=None, despues=d.nombre.strip(),
                      detalle=f"perfil: {d.perfil or 'pase entero'}")
    return {"id": nuevo, "nombre": d.nombre.strip(), "perfil": d.perfil, "secreto": secreto,
            "aviso": "Este testigo no se vuelve a enseñar. Grábalo en la pantalla ahora."}


@router.delete("/{did}")
def revocar(did: int, u: dict = Depends(exige("encargado"))):
    """Revoca una pantalla: deja de ver comandas en la siguiente petición.

    Se revoca y **no se borra**: una pantalla que desaparece de la lista no deja saber que existió, y
    lo que se quiere poder contestar seis meses después es «qué aparatos han visto las comandas de
    esta cocina», no «cuáles ven las de hoy».
    """
    d = q1("SELECT id, nombre FROM kds_dispositivos WHERE id=%s", (did,))
    if not d:
        raise HTTPException(404, "Esa pantalla no existe")
    q("""UPDATE kds_dispositivos SET activo=FALSE, revocado_en=NOW()
         WHERE id=%s AND revocado_en IS NULL""", (did,))
    auditoria.apuntar(u, auditoria.PANTALLA_REVOCADA, "kds_dispositivos", did,
                      antes=d["nombre"], despues="revocada", detalle=None)
    return {"ok": True, "revocada_en": datetime.now()}
