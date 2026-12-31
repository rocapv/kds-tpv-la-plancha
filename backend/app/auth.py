"""Sesiones con token y control de roles.

El PIN solo viaja en el momento de entrar; a partir de ahí cada petición lleva
`Authorization: Bearer <token>`. El token se guarda en la BD, así que un reinicio
del servicio no echa a nadie a media comanda.

Roles:
  camarero  → sala: carta, mesas, pedidos, cobros y documentos.
  cocina    → pantallas KDS y avance de comandas.
  encargado → todo lo anterior más usuarios, carta, ajustes e informes.
"""
import hashlib
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, Header, HTTPException, Request

from .db import conn, q, q1

DURACION_POR_DEFECTO_H = 12

# La contraseña de gestión nunca se guarda en claro: pbkdf2 con sal por usuario. No hace falta
# una librería externa para esto y en un proyecto de aula se entiende leyendo el código.
PBKDF2_VUELTAS = 200_000


def cifrar_clave(clave: str) -> str:
    sal = secrets.token_hex(16)
    resumen = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), PBKDF2_VUELTAS).hex()
    return f"pbkdf2${PBKDF2_VUELTAS}${sal}${resumen}"


def clave_correcta(clave: str, guardada: str | None) -> bool:
    if not guardada or guardada.count("$") != 3:
        return False
    _, vueltas, sal, resumen = guardada.split("$")
    calculado = hashlib.pbkdf2_hmac("sha256", clave.encode(), bytes.fromhex(sal), int(vueltas)).hex()
    return secrets.compare_digest(calculado, resumen)


_PEGA: str | None = None


def _clave_de_pega() -> str:
    """Resumen contra el que comparar cuando no hay con qué: ni empleado, ni contraseña guardada.

    Se calcula una vez por proceso (200.000 vueltas, unas décimas) y nunca acierta nadie, porque la
    contraseña de la que sale es aleatoria y no la conoce ni este código.
    """
    global _PEGA
    if _PEGA is None:
        _PEGA = cifrar_clave(secrets.token_urlsafe(24))
    return _PEGA


def escalafon_de(clave: str | None) -> dict:
    """Nivel y permisos de gestión del escalafón.

    OJO con el sentido de la escala: **a menor número, más mando** (1 = administrador). Se
    numera así para que la empresa pueda crecer por abajo —que es por donde crece— sin
    renumerar lo de arriba. Si la fila no existe, se supone lo más bajo posible.
    """
    e = q1("SELECT * FROM escalafones WHERE clave=%s", (clave,)) if clave else None
    return e or {"clave": clave or "base", "nombre": clave or "Empleado base",
                 "nivel": 99, "gestion": 0, "plus_pct": 0}


def _horas_sesion() -> int:
    fila = q1("SELECT valor FROM ajustes WHERE clave='sesion_horas'")
    try:
        return max(1, int(fila["valor"])) if fila else DURACION_POR_DEFECTO_H
    except ValueError:
        return DURACION_POR_DEFECTO_H


def abrir_sesion(pin: str, agente: str | None, empleado_id: int | None = None,
                 contrasena: str | None = None) -> dict:
    """Dos puertas al mismo sitio: el PIN de cuatro cifras, que es lo que se teclea en barra,
    y número de empleado + contraseña, que es lo que usa quien entra a la gestión."""
    if contrasena is not None:
        e = q1("SELECT id, nombre, rol, contrasena FROM empleados WHERE id=%s AND activo", (empleado_id,))
        # El pbkdf2 se calcula SIEMPRE, exista el empleado o no y tenga contraseña o no. Si se
        # ahorrara, responder «ese número no existe» tardaría una milésima y «esa contraseña no es»
        # un décimo de segundo, y entonces el reloj diría qué números están dados de alta: justo lo
        # que el freno de 31_freno_acceso.sql se cuida de no decir. Se compara contra un resumen de
        # pega, que no coincide con nada porque su contraseña es aleatoria.
        correcta = clave_correcta(contrasena, (e or {}).get("contrasena") or _clave_de_pega())
        if not e or not correcta:
            raise HTTPException(401, "Número de empleado o contraseña incorrectos")
        e.pop("contrasena", None)
    else:
        e = q1("SELECT id, nombre, rol FROM empleados WHERE pin=%s AND activo", (pin,))
    if not e:
        raise HTTPException(401, "PIN incorrecto")
    token = secrets.token_urlsafe(32)
    caduca = datetime.now() + timedelta(hours=_horas_sesion())
    q("""INSERT INTO sesiones (token, empleado_id, caduca_en, agente) VALUES (%s,%s,%s,%s)""",
      (token, e["id"], caduca, (agente or "")[:120] or None))
    q("DELETE FROM sesiones WHERE caduca_en < NOW()")          # limpieza perezosa
    return {"token": token, "caduca_en": caduca, **e}


def cerrar_sesion(token: str) -> None:
    q("DELETE FROM sesiones WHERE token=%s", (token,))


def _token_de(cabecera: str | None, alternativa: str | None) -> str | None:
    if cabecera and cabecera.lower().startswith("bearer "):
        return cabecera[7:].strip()
    return alternativa


def puesto_de(empleado: dict) -> dict | None:
    """El puesto donde está el empleado, con la pantalla y el rol que le toca allí."""
    if not empleado.get("puesto"):
        return None
    return q1("SELECT * FROM puestos WHERE clave=%s", (empleado["puesto"],))


def guis_de(rol_operativo: str | None, rol_real: str, gui: str | None) -> list[str]:
    """Pantallas que puede abrir alguien con ese puesto. El encargado conserva las de gestión
    aunque esté fregando platos: si no, se quedaría sin poder devolverse a la oficina."""
    # Consulta para todo el mundo: el plano del local y, sobre todo, los alérgenos con su
    # protocolo — quien tiene delante a alguien con una reacción no está para permisos.
    permitidas = {"index.html", "plano.html", "alergenos.html"}
    if rol_operativo == "camarero":
        permitidas |= {"tpv.html", "facturas.html", "sala.html", "reservas.html",
                       "mostrador.html"}
    elif rol_operativo == "cocina":
        permitidas |= {"kds.html", "recogida.html"}
    if rol_real == "encargado":
        permitidas |= {"usuarios.html", "carta.html", "ajustes.html", "informe.html",
                       "arqueo.html", "facturas.html", "tpv.html", "kds.html", "recogida.html",
                       "plano.html", "alergenos.html", "sala.html", "almacen.html",
                       "reservas.html", "parque.html", "mostrador.html"}
    if gui:
        permitidas.add(gui.split("?")[0])
    return sorted(permitidas)


def usuario(request: Request,
            authorization: str | None = Header(None),
            x_token: str | None = Header(None)) -> dict:
    """Devuelve el empleado de la sesión o corta con 401.

    Lleva de paso la IP del cliente (`u["ip"]`), que es lo que la auditoría tiene que apuntar. Se
    saca aquí y no en cada endpoint para que no se pueda olvidar en ninguno.

    **De dónde sale esa IP, dicho con precisión**, porque antes aquí ponía «nunca de una cabecera»
    y eso era engañoso: `request.client` lo rellena uvicorn, y uvicorn SÍ hace caso de
    `X-Forwarded-For` cuando la petición viene de una dirección que tiene por de confianza
    (`--forwarded-allow-ips`, que por omisión es solo `127.0.0.1`). Es lo que hay que querer con
    un nginx o un Apache delante, como en Raspa: si no, todas las peticiones parecerían venir del
    propio servidor y el freno por IP no distinguiría a nadie.

    Lo que hay que saber es el precio: **el día que alguien arranque uvicorn con
    `--forwarded-allow-ips='*'`, cualquiera podrá escribir la IP que quiera en una cabecera** y el
    freno por dirección de `31_freno_acceso.sql` y la IP de la auditoría pasarán a ser lo que diga
    el atacante. Esa lista de direcciones de confianza es parte de la seguridad del sistema, no un
    detalle de despliegue.
    """
    token = _token_de(authorization, x_token)
    if not token:
        raise HTTPException(401, "Hace falta iniciar sesión")
    s = q1("""SELECT s.token, s.caduca_en, e.id, e.nombre, e.apellidos, e.rol, e.escalafon, e.puesto
              FROM sesiones s JOIN empleados e ON e.id=s.empleado_id
              WHERE s.token=%s AND e.activo""", (token,))
    if not s:
        raise HTTPException(401, "Sesión no válida")
    if s["caduca_en"] < datetime.now():
        cerrar_sesion(token)
        raise HTTPException(401, "La sesión ha caducado")
    q("UPDATE sesiones SET ultimo_uso=NOW() WHERE token=%s", (token,))
    s["ip"] = request.client.host if request.client else None
    esc = escalafon_de(s.get("escalafon"))
    s["escalafon_nombre"] = esc["nombre"]
    s["nivel"] = int(esc["nivel"])
    s["gestion"] = bool(esc["gestion"])
    # El puesto del plano manda sobre el rol para todo lo operativo (ver 08_puestos.sql).
    p = puesto_de(s)
    s["puesto_nombre"] = p["nombre"] if p else None
    # Un puesto sin rol propio pero CON pantalla (la oficina) no quita nada: se trabaja con el
    # rol de siempre. Solo deja fuera de servicio el puesto que no tiene ni pantalla.
    if not p:
        s["rol_operativo"] = s["rol"]
    elif p["rol_operativo"]:
        s["rol_operativo"] = p["rol_operativo"]
    else:
        s["rol_operativo"] = s["rol"] if p["gui"] else None
    s["gui"] = (p["gui"] if p else None) or "index.html"
    s["guis"] = guis_de(s["rol_operativo"], s["rol"], s["gui"])
    return s


def exige(*roles: str):
    """Dependencia: exige sesión y, si se indican roles, uno de ellos.

    Dos varas de medir, a propósito:
      · gestión (`exige("encargado")` a secas) mira el rol REAL, para que el encargado no se
        quede fuera de la administración por haberse puesto en la plancha;
      · lo operativo mira el rol del PUESTO, que es lo que se ve en el plano.
    """
    def guardia(u: dict = Depends(usuario)) -> dict:
        if not roles:
            return u
        if tuple(roles) == ("encargado",):
            if not u["gestion"]:
                raise HTTPException(403, "Esto es de encargado para arriba; tu escalafón es "
                                         f"{u['escalafon_nombre']}")
            return u
        if u["rol_operativo"] in roles:
            return u
        if u["rol_operativo"] is None:
            raise HTTPException(403, f"{u['nombre']} está fuera de servicio"
                                     f"{' en ' + u['puesto_nombre'] if u['puesto_nombre'] else ''}:"
                                     " el encargado tiene que ponerte en un puesto del plano")
        raise HTTPException(403, f"Desde {u['puesto_nombre'] or 'tu puesto'} trabajas como "
                                 f"{u['rol_operativo']}, y esto es para {' o '.join(roles)}")
    return guardia


GERENCIA, ADMINISTRACION = 2, 1          # niveles; a menor número, más mando


def exige_nivel(tope: int, para: str = "Esto"):
    """Para lo que solo toca el escalafón alto: sueldos, escalafones, crear gerentes.
    `tope` es el número MÁXIMO admitido: 2 = gerente para arriba, 1 = solo administración."""
    def guardia(u: dict = Depends(usuario)) -> dict:
        if u["nivel"] > tope:
            raise HTTPException(403, f"{para} es de {'administración' if tope <= 1 else 'gerencia'} "
                                     f"para arriba; tú eres {u['escalafon_nombre']}")
        return u
    return guardia


def usuario_de_token(token: str | None) -> dict | None:
    """Validación suelta para el WebSocket, que no pasa por las dependencias HTTP."""
    if not token:
        return None
    return q1("""SELECT e.id, e.nombre, e.rol, e.puesto FROM sesiones s JOIN empleados e ON e.id=s.empleado_id
                 WHERE s.token=%s AND e.activo AND s.caduca_en > NOW()""", (token,))
