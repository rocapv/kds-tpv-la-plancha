"""Registro de entradas del personal y freno al acceso.

`home.pr1.es` está abierto a internet y la puerta es un PIN de cuatro cifras. Primero se puso el
registro (24_intentos_login.sql), para que el encargado VIERA qué estaba pasando antes de decidir
cómo frenarlo; ahora, con esos datos, está el freno (31_freno_acceso.sql). Se apunta cada entrada,
buena o mala, pero nunca lo que se tecleó.

El freno vive aquí y no en `auth.py` porque se calcula con la misma tabla que el registro: los
fallos seguidos **son** las filas de `empleado_intentos`. No hay un contador aparte que pueda
desincronizarse, ni estado en memoria que se pierda al reiniciar el servicio.
"""
from ipaddress import ip_address

from fastapi import HTTPException

from . import auditoria
from .db import q, q1


def _dias_de_registro() -> int:
    fila = q1("SELECT valor FROM ajustes WHERE clave='intentos_dias'")
    try:
        return max(1, int(fila["valor"])) if fila else 30
    except ValueError:
        return 30


def apuntar(ip: str | None, via: str, ok: bool, empleado_id: int | None = None,
            agente: str | None = None) -> None:
    q("""INSERT INTO empleado_intentos (ip, via, ok, empleado_id, agente)
         VALUES (%s,%s,%s,%s,%s)""",
      (ip, via, ok, empleado_id, (agente or "")[:120] or None))
    q("DELETE FROM empleado_intentos WHERE cuando < NOW() - INTERVAL %s DAY",   # limpieza perezosa
      (_dias_de_registro(),))


# ─────────────── El freno (31_freno_acceso.sql) ───────────────
# Una sola frase, palabra por palabra la misma para todos los casos. Si el mensaje cambiara según
# si el empleado existe, o según si frena la dirección o la persona, el propio freno sería el
# oráculo que dice qué números de empleado están dados de alta.
FRENADO = "Demasiados intentos seguidos. Vuelve a probar dentro de {segundos} s."

POR_DEFECTO = {"freno_fallos": 5, "freno_espera_s": 2, "freno_espera_max_s": 60,
               "freno_bloqueo_fallos": 12, "freno_bloqueo_min": 15, "freno_ventana_min": 60,
               "freno_pin_fallos": 40, "freno_pin_min": 30}

# Vías que cuentan como intento de entrar. `pin_frenado` queda fuera a propósito: es el rastro de
# un PIN correcto negado por bloqueo, y si contara como fallo cada intento negado alargaría el
# bloqueo y la persona no saldría nunca (ver 34_cadena_y_freno.sql).
VIAS_QUE_CUENTAN = ("pin", "contrasena")


def ajustes_del_freno() -> dict:
    """Los umbrales, que son ajustes y no constantes: se calibran con el registro de intentos."""
    puestos = {f["clave"]: f["valor"] for f in
               q("SELECT clave, valor FROM ajustes WHERE clave LIKE 'freno_%'")}
    cfg = {}
    for clave, defecto in POR_DEFECTO.items():
        try:
            cfg[clave] = max(1, int(puestos.get(clave, defecto)))
        except (TypeError, ValueError):
            cfg[clave] = defecto
    return cfg


def fallos_seguidos(ip: str | None = None, empleado_id: int | None = None,
                    ventana: int | None = None, via: str | None = None) -> dict:
    """Fallos **desde la última entrada buena** del mismo sujeto, y hace cuánto fue el último.

    `via` acota la cuenta a una sola puerta, y eso importa para el empleado: sin ello, una entrada
    buena **con PIN** borraba la cuenta de fallos de CONTRASEÑA de esa persona, así que en un bar
    —donde el PIN se teclea cada pocos minutos— el bloqueo por contraseña se reiniciaba solo una y
    otra vez. La cuenta por dirección sí mezcla las dos vías a propósito: una entrada buena desde
    esa IP significa que ahí hay alguien de la casa.

    Que se cuenten solo los posteriores al último acierto es lo que evita frenar al personal: la
    camarera que se equivoca tres veces a lo largo del turno acierta en medio, y la cuenta vuelve a
    cero. Un atacante, por definición, no acierta.

    El «hace cuánto» lo calcula el servidor de base de datos (`TIMESTAMPDIFF ... NOW()`) y no
    Python: las dos horas son la misma máquina hoy, pero comparar un reloj con el otro es la clase
    de detalle que un día deja el freno abierto o pegado.
    """
    # La ventana se puede pasar ya leída: quien pregunta por las dos cuentas (dirección y empleado)
    # en la misma petición no tiene por qué leer los ajustes dos veces.
    if ventana is None:
        ventana = ajustes_del_freno()["freno_ventana_min"]
    if empleado_id is not None:
        donde, valor = "empleado_id <=> %s", empleado_id
    else:
        donde, valor = "ip <=> %s", ip
    filtro_via = " AND via=%s" if via else " AND via IN ('pin','contrasena')"
    args = [valor, ventana] + ([via] if via else [])
    args += [valor] + ([via] if via else [])
    fila = q1(f"""SELECT COUNT(*) AS fallos,
                         COALESCE(TIMESTAMPDIFF(SECOND, MAX(cuando), NOW()), 0) AS hace
                  FROM empleado_intentos
                  WHERE NOT ok AND {donde}
                    AND cuando >= NOW() - INTERVAL %s MINUTE{filtro_via}
                    AND id > COALESCE((SELECT MAX(id) FROM empleado_intentos
                                        WHERE ok AND {donde}{filtro_via}), 0)""",
              tuple(args))
    return {"fallos": int(fila["fallos"]), "hace": int(fila["hace"])}


def fallos_de_pin_en_el_local() -> dict:
    """Fallos de PIN de TODA la instalación dentro de la ventana, sin mirar de dónde vienen.

    Es la tercera cuenta, y la que tapa el agujero de verdad del PIN: un fallo de PIN no sabe a
    quién iba, así que por empleado no se puede contar, y por dirección quien tenga una lista de
    direcciones tiene doce intentos por cuarto de hora **y por cada una**. Diez mil combinaciones
    de cuatro cifras salían en horas.

    **Un acierto no la borra**, al revés que las otras dos: el que acierta es la camarera y el que
    falla es otro, y si un acierto la reiniciara bastaría con que el local estuviera trabajando
    para dejar la puerta abierta. Decae sola con la ventana.
    """
    cfg = ajustes_del_freno()
    fila = q1("""SELECT COUNT(*) AS fallos,
                        COALESCE(TIMESTAMPDIFF(SECOND, MAX(cuando), NOW()), 0) AS hace
                 FROM empleado_intentos
                 WHERE NOT ok AND via='pin' AND cuando >= NOW() - INTERVAL %s MINUTE""",
              (cfg["freno_ventana_min"],))
    fallos, hace = int(fila["fallos"]), int(fila["hace"])
    cerrado = fallos >= cfg["freno_pin_fallos"] and hace < cfg["freno_pin_min"] * 60
    return {"fallos": fallos, "hace": hace, "cerrado_fuera": cerrado,
            "umbral": cfg["freno_pin_fallos"],
            "quedan": max(0, cfg["freno_pin_min"] * 60 - hace) if cerrado else 0}


def _espera_de(fallos: int, cfg: dict) -> int:
    """Segundos que hay que esperar tras `fallos` seguidos. Dobla con cada fallo, con tope."""
    if fallos < cfg["freno_fallos"]:
        return 0
    if fallos >= cfg["freno_bloqueo_fallos"]:
        return cfg["freno_bloqueo_min"] * 60
    crecida = cfg["freno_espera_s"] * 2 ** (fallos - cfg["freno_fallos"])
    return min(crecida, cfg["freno_espera_max_s"])


def _freno_de(cuenta: dict, quien: str, cfg: dict) -> dict | None:
    quedan = _espera_de(cuenta["fallos"], cfg) - cuenta["hace"]
    if quedan <= 0:
        return None
    return {"segundos": int(quedan), "fallos": cuenta["fallos"], "sujeto": quien,
            "clase": "bloqueo" if cuenta["fallos"] >= cfg["freno_bloqueo_fallos"] else "espera"}


def freno_de_empleado(empleado_id: int) -> dict | None:
    """Solo la cuenta del empleado, sin mirar de dónde viene la petición.

    Frena el ataque repartido entre muchas direcciones contra una persona concreta, y es también lo
    que impide saltarse el bloqueo entrando con el PIN. La cuenta se lleva con el número que se
    **tecleó**, exista o no: si solo se contaran los que existen, el freno distinguiría unos de
    otros y sería él mismo la lista de empleados dados de alta.
    """
    cfg = ajustes_del_freno()
    return _freno_de(fallos_seguidos(empleado_id=empleado_id, ventana=cfg["freno_ventana_min"],
                                     via="contrasena"),
                     "empleado", cfg)


def freno(ip: str | None, empleado_id: int | None = None) -> dict | None:
    """¿Hay que negar este intento? Devuelve cuánto falta, o None si puede pasar.

    Se miran dos cuentas separadas —la de la dirección y la del empleado— y manda la peor: de nada
    serviría bloquear a una persona si la máquina que la ataca sigue pudiendo probar, ni al revés.
    """
    cfg = ajustes_del_freno()
    ventana = cfg["freno_ventana_min"]
    candidatos = [_freno_de(fallos_seguidos(ip=ip, ventana=ventana), "ip", cfg)]
    if empleado_id is not None:
        candidatos.append(_freno_de(fallos_seguidos(empleado_id=empleado_id, ventana=ventana),
                                    "empleado", cfg))
    vivos = [c for c in candidatos if c]
    return max(vivos, key=lambda c: c["segundos"]) if vivos else None


def cortado(f: dict) -> HTTPException:
    """La respuesta 429 con su `Retry-After`, montada en un solo sitio.

    Devuelve la excepción en vez de lanzarla para que en quien la usa se vea el `raise`: una
    función que corta por dentro deja al lector creyendo que el código sigue.
    """
    return HTTPException(429, FRENADO.format(segundos=f["segundos"]),
                         headers={"Retry-After": str(f["segundos"])})


def exigir_paso(ip: str | None, empleado_id: int | None = None, via: str | None = None) -> None:
    """Corta con 429 si toca esperar. Se llama ANTES de mirar el PIN o la contraseña.

    Antes y no después a propósito: si la comprobación fuera después, acertar y fallar tardarían
    cosas distintas y el 429 solo aparecería a veces.

    La espera se **niega**, no se duerme: un `sleep` dejaría un trabajador del servidor ocupado por
    cada intento, que es justo lo que busca quien ataca. Con `Retry-After` el cliente honrado sabe
    cuándo volver y el deshonesto no puede ir más rápido igualmente.
    """
    # El PIN, cerrado a lo que venga de fuera cuando el local entero lleva demasiados fallos de
    # PIN. No se cierra para todos: desde la red del local se sigue entrando con cuatro cifras,
    # que es lo que permite dejar esto puesto sin parar el servicio un viernes por la noche. Quien
    # tenga que entrar desde fuera mientras tanto usa número de empleado y contraseña.
    if via == "pin":
        pin = fallos_de_pin_en_el_local()
        if pin["cerrado_fuera"] and origen(ip) != "local":
            raise cortado({"segundos": pin["quedan"]})
    f = freno(ip, empleado_id)
    if f:
        raise cortado(f)


def apuntar_el_frenazo(ip: str | None, empleado_id: int | None = None) -> None:
    """Deja en la auditoría el momento en que empieza la espera y el momento del bloqueo.

    Se apunta **en el salto**, no en cada intento negado: durante un ataque de mil intentos lo que
    hay que poder leer es «a las 03:14 esta dirección quedó bloqueada», no mil líneas iguales que
    tapen todo lo demás del día.
    """
    cfg = ajustes_del_freno()
    for quien, clave in (("ip", None), ("empleado", empleado_id)):
        if quien == "empleado" and empleado_id is None:
            continue
        # Las mismas cuentas que mira el freno, no otras parecidas: la del empleado solo las
        # contraseñas (ver `freno_de_empleado`), la de la dirección las dos vías.
        cuenta = (fallos_seguidos(ip=ip, ventana=cfg["freno_ventana_min"]) if quien == "ip"
                  else fallos_seguidos(empleado_id=clave, ventana=cfg["freno_ventana_min"],
                                       via="contrasena"))
        fallos = cuenta["fallos"]
        # `>=` y no `==`: con dos fallos a la vez la cuenta puede saltar de 11 a 13 y, con la
        # igualdad exacta, el bloqueo **no se apuntaba**. Para que `>=` no deje un renglón por
        # intento se mira antes si ya hay uno de ese mismo suceso dentro de la ventana.
        # Cada apunte lleva SU sujeto: el de la dirección va sin número de empleado y el del
        # empleado con el suyo. Antes los dos llevaban el número, así que el registro decía dos
        # veces que esa persona había quedado bloqueada cuando una de las dos veces hablaba de la
        # dirección. Y el número de empleado que se tecleó ya está en `empleado_intentos`.
        if fallos >= cfg["freno_bloqueo_fallos"]:
            if not _ya_apuntado(auditoria.ACCESO_BLOQUEADO, ip, clave, quien, cfg):
                auditoria.apuntar(None, auditoria.ACCESO_BLOQUEADO, "login",
                                  antes=f"{fallos} fallos seguidos",
                                  despues=f"bloqueado {cfg['freno_bloqueo_min']} min",
                                  detalle=f"por {quien}", empleado_id=clave, ip=ip)
        elif fallos >= cfg["freno_fallos"]:
            if not _ya_apuntado(auditoria.ACCESO_FRENADO, ip, clave, quien, cfg):
                auditoria.apuntar(None, auditoria.ACCESO_FRENADO, "login",
                                  antes=f"{fallos} fallos seguidos",
                                  despues=f"espera de {_espera_de(fallos, cfg)} s",
                                  detalle=f"por {quien}", empleado_id=clave, ip=ip)


def _ya_apuntado(accion: str, ip: str | None, empleado_id: int | None, quien: str,
                 cfg: dict) -> bool:
    """¿Hay ya un apunte de ese suceso, para ese sujeto, dentro de la ventana del bloqueo?"""
    fila = q1("""SELECT 1 AS si FROM auditoria
                 WHERE accion=%s AND objeto='login' AND detalle=%s AND ip <=> %s
                   AND empleado_id <=> %s
                   AND cuando >= NOW() - INTERVAL %s MINUTE LIMIT 1""",
              (accion, f"por {quien}", ip, empleado_id, cfg["freno_bloqueo_min"]))
    return bool(fila)


def estado_del_freno() -> dict:
    """Con qué números trabaja el freno y a quién está frenando ahora mismo."""
    cfg = ajustes_del_freno()
    frenadas = []
    for f in q("""SELECT ip, MAX(cuando) AS ultimo FROM empleado_intentos
                  WHERE NOT ok AND cuando >= NOW() - INTERVAL %s MINUTE
                  GROUP BY ip ORDER BY MAX(cuando) DESC LIMIT 50""",
               (cfg["freno_ventana_min"],)):
        estado = freno(f["ip"])
        if estado:
            frenadas.append({"ip": f["ip"], "origen": origen(f["ip"]), **estado})
    return {"ajustes": cfg, "frenadas": frenadas, "pin": fallos_de_pin_en_el_local()}


def origen(ip: str | None) -> str:
    """«local» o «internet». Se mira la IP en sí, no `KDS_REDES`: en Raspa esa variable deja
    pasar a todo el mundo (0.0.0.0/0) y entonces cualquier IP parecería de casa."""
    if not ip:
        return "desconocido"
    try:
        dir_ = ip_address(ip)
    except ValueError:
        return "desconocido"
    return "local" if (dir_.is_private or dir_.is_loopback) else "internet"


def resumen(horas: int = 24) -> dict:
    """Lo que ve el encargado: una fila por IP con sus fallos, y los últimos intentos sueltos.

    Una IP que falla y después ENTRA se marca aparte: puede ser alguien del equipo que se
    equivocó de PIN, o alguien de fuera que lo acertó. Solo lo sabe quien conoce a su gente.
    """
    horas = max(1, min(int(horas), 24 * 30))
    por_ip = q("""SELECT ip,
                         SUM(NOT ok) AS fallos,
                         SUM(ok)     AS aciertos,
                         SUM(NOT ok AND via='pin')        AS fallos_pin,
                         SUM(NOT ok AND via='contrasena') AS fallos_contrasena,
                         MIN(cuando) AS primero,
                         MAX(cuando) AS ultimo,
                         MAX(CASE WHEN NOT ok THEN cuando END) AS ultimo_fallo,
                         MIN(CASE WHEN NOT ok THEN id END) AS primer_fallo_id
                  FROM empleado_intentos
                  WHERE cuando >= NOW() - INTERVAL %s HOUR
                  GROUP BY ip
                  HAVING fallos > 0
                  ORDER BY fallos DESC, ultimo DESC
                  LIMIT 100""", (horas,))
    for f in por_ip:
        for k in ("fallos", "aciertos", "fallos_pin", "fallos_contrasena"):
            f[k] = int(f[k] or 0)
        f["origen"] = origen(f["ip"])
        # Quién entró desde esa IP DESPUÉS de fallar: es la pregunta que importa. Se ordena por
        # id y no por hora, que va a segundos: un fallo y un acierto en el mismo segundo empatan.
        f["entraron_despues"] = [r["nombre"] for r in q(
            """SELECT DISTINCT e.nombre FROM empleado_intentos i
               JOIN empleados e ON e.id=i.empleado_id
               WHERE i.ok AND i.ip <=> %s AND i.id > %s""",
            (f["ip"], f.pop("primer_fallo_id")))]

    recientes = q("""SELECT i.cuando, i.ip, i.via, i.ok, i.empleado_id, e.nombre, i.agente
                     FROM empleado_intentos i LEFT JOIN empleados e ON e.id=i.empleado_id
                     WHERE i.cuando >= NOW() - INTERVAL %s HOUR AND NOT i.ok
                     ORDER BY i.id DESC LIMIT 50""", (horas,))
    for r in recientes:
        r["origen"] = origen(r["ip"])
        r["ok"] = bool(r["ok"])

    totales = q1("""SELECT COALESCE(SUM(NOT ok),0) AS fallos, COALESCE(SUM(ok),0) AS aciertos,
                           COUNT(DISTINCT CASE WHEN NOT ok THEN ip END) AS ips
                    FROM empleado_intentos WHERE cuando >= NOW() - INTERVAL %s HOUR""", (horas,))
    return {"horas": horas,
            "fallos": int(totales["fallos"]), "aciertos": int(totales["aciertos"]),
            "ips_con_fallos": int(totales["ips"]),
            "de_internet": sum(f["fallos"] for f in por_ip if f["origen"] == "internet"),
            "por_ip": por_ip, "recientes": recientes,
            "dias_de_registro": _dias_de_registro()}
