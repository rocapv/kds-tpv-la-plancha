"""Panel del parque: el estado de ESTA instalación, en un solo JSON (mejora 13).

Un bar es una caja negra. Cuando el socio llama diciendo «va raro», lo primero que hay que
averiguar está repartido en cinco sitios: qué versión corre (`git log`), si la copia de
seguridad se está haciendo (`copia.sh estado`), si el día anterior quedó arqueado (la base de
datos), cuánto queda de disco (`df`) y si la API contesta (`/api/salud`). Esto lo junta en una
respuesta y lo enseña en una pantalla, para no tener que entrar por SSH a mirar cinco cosas.

Desde la mejora 19 son seis: también **en qué versión está el esquema de la base**, que es la
pregunta que explica de golpe media lista de síntomas raros cuando un despliegue ha dejado el código
y la base en sitios distintos.

**Pensado para dieciocho bares.** La respuesta es plana, sin HTML ni textos de pantalla: un panel
central podrá pedir `/api/parque` a cada local y pintar una fila por bar sin interpretar nada. Por
eso cada aviso lleva una `clave` estable (`copia_vieja`, `disco_lleno`…) además del texto en
castellano: lo que se compara entre locales es la clave, el texto es para la persona que mira.

Qué NO hace, a propósito:

  · **No toca la red.** Nada de `git fetch` para ver si hay versión nueva: esta ruta la va a
    llamar un panel cada pocos segundos y una llamada que depende de Internet convertiría un
    problema de línea en «el bar está mal». Lo que hay en marcha se mira en local y punto.
  · **No escribe.** Ni una tabla, ni un fichero. Es una fotografía.
  · **No sustituye a `/api/salud`**, que sigue siendo el `SELECT 1` de siempre: eso lo consulta
    `actualizar.sh` cada vez que reinicia el servicio y tiene que contestar en un parpadeo
    aunque el disco esté lleno y la copia sea de hace un mes.

Los umbrales (horas desde la última copia, mínimo de disco, días sin arquear) son ajustes y no
números en el código: ver `32_parque.sql`. Lo que para un bar de menú es un aviso, para el que
abre tres días por semana es lo normal.
"""
import os
import shutil
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends

from .auth import exige
from .db import q, q1

router = APIRouter(prefix="/api/parque", tags=["parque"])

# La copia del proyecto que está corriendo: .../kds_tpv/backend/app/parque.py → .../kds_tpv
RAIZ = Path(__file__).resolve().parents[2]

# Dónde deja las copias `deploy/copia.sh`. Mismo valor por defecto y misma variable que allí: si
# alguien mueve las copias con `KDS_COPIAS`, el panel las sigue encontrando sin tocar código.
def _dir_copias() -> Path:
    return Path(os.getenv("KDS_COPIAS") or (Path.home() / "copias/kds_tpv"))


def _ajustes() -> dict:
    """Los ajustes, leídos aquí y no con `main.ajustes_dict`: `main` importa este módulo (sería
    circular) y además la mejora 20 va a partir ese fichero en routers. Es una consulta de dos
    columnas; copiarla sale más barato que atarse a dónde viva mañana esa función."""
    return {r["clave"]: r["valor"] for r in q("SELECT clave, valor FROM ajustes")}


def _umbral(aj: dict, clave: str, por_defecto: int) -> int:
    """Un ajuste numérico. Si alguien lo deja a mano con letras, vale el de fábrica: un panel de
    estado que revienta porque un ajuste está mal escrito no sirve para nada."""
    try:
        return int(str(aj.get(clave, por_defecto)).strip())
    except (TypeError, ValueError):
        return por_defecto


# ─────────────── Versión en marcha ───────────────
def _git(*args: str) -> str | None:
    """Una orden de git en la copia que corre, o None si no se puede.

    `GIT_OPTIONAL_LOCKS=0` no es un adorno: sin eso, un `git status` desde la API puede querer
    refrescar el índice justo mientras alguien commitea, y entonces el panel pelea por el
    `index.lock` con una persona. Mirar nunca debe estorbar.
    """
    if not (RAIZ / ".git").exists():
        return None                                    # copia sin repositorio (las pruebas)
    try:
        r = subprocess.run(["git", "-C", str(RAIZ), *args], capture_output=True, text=True,
                           timeout=5, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.SubprocessError):
        return None                                    # no hay git instalado, o ha tardado
    return r.stdout.strip() if r.returncode == 0 else None


def version() -> dict:
    """Qué código está corriendo aquí.

    `limpio` es la pregunta que más caro ha salido en este proyecto: Raspa se quedó dos meses y
    medio sin actualizarse porque había dos ficheros sin seguir y `actualizar.sh` —que hace bien
    en no pisar trabajo ajeno— se iba sin decírselo a nadie. En el panel se ve a la primera.
    """
    datos = _git("log", "-1", "--pretty=%H%n%cI%n%s")
    main_py = RAIZ / "backend/app/main.py"
    v: dict = {
        "commit": None, "corto": None, "fecha": None, "asunto": None,
        "rama": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "limpio": None, "sin_commitear": [],
        # Cuándo se tocó por última vez el código que está sirviendo. Sirve de versión cuando no
        # hay repositorio (una instalación hecha por copia, sin git).
        "codigo_tocado_en": (datetime.fromtimestamp(main_py.stat().st_mtime).isoformat(" ", "seconds")
                             if main_py.is_file() else None),
    }
    if datos:
        partes = (datos.split("\n") + ["", "", ""])[:3]
        v["commit"], v["fecha"], v["asunto"] = partes
        v["corto"] = partes[0][:7]
        sucio = _git("status", "--porcelain")
        if sucio is not None:
            lineas = [l for l in sucio.split("\n") if l.strip()]
            v["limpio"] = not lineas
            # Solo los primeros: si hay cuarenta, la lista entera no cabe en una pantalla ni dice
            # nada que no diga el número.
            v["sin_commitear"] = lineas[:10]
            v["cuantos_sin_commitear"] = len(lineas)
    return v


# ─────────────── Copias de seguridad ───────────────
def _ultima(directorio: Path, patrones: tuple[str, ...]) -> dict | None:
    """El fichero más reciente de un directorio, con su tamaño y si está cifrado."""
    if not directorio.is_dir():
        return None
    ficheros = [f for p in patrones for f in directorio.glob(p) if f.is_file()]
    if not ficheros:
        return None
    f = max(ficheros, key=lambda x: x.stat().st_mtime)
    st = f.stat()
    return {"fichero": f.name, "momento": datetime.fromtimestamp(st.st_mtime).isoformat(" ", "seconds"),
            "tamano_bytes": st.st_size, "cifrada": f.name.endswith(".cms"),
            "horas": round((time.time() - st.st_mtime) / 3600, 1)}


def copias() -> dict:
    """Qué hay guardado y, sobre todo, **si la clave privada sigue aquí**.

    Lo de la privada no es un detalle de tiquismiquis: la copia se cifra con clave pública justo
    para que quien entre en el servidor del bar no pueda leerla. Si la privada se quedó al lado,
    el cifrado es decorado. `copia.sh claves` ya lo avisa al crearlas, pero eso lo lee una persona
    una vez; esto lo mira el panel todos los días.
    """
    base = _dir_copias()
    claves = Path(os.getenv("KDS_COPIA_CLAVES") or (base / "claves"))
    publica = Path(os.getenv("KDS_COPIA_PUBLICA") or (claves / "publica.pem"))
    completas = base / "completas"
    enviado = None
    registro = base / "copias.log"
    if registro.is_file():
        try:
            envios = [l for l in registro.read_text(encoding="utf-8", errors="replace").splitlines()
                      if "enviado a" in l]
            enviado = envios[-1] if envios else None
        except OSError:
            enviado = None
    return {
        "directorio": str(base),
        "ultima_completa": _ultima(completas, ("*.sql.gz", "*.sql.gz.cms")),
        "cuantas_completas": len(list(completas.glob("*.sql.gz"))) + len(list(completas.glob("*.sql.gz.cms")))
                             if completas.is_dir() else 0,
        "ultima_incremental": _ultima(base / "incrementales", ("*.gz", "*.gz.cms")),
        "cifradas": publica.is_file() and publica.stat().st_size > 0,
        "privada_aqui": (claves / "privada.pem").is_file(),
        "destino_fuera": os.getenv("KDS_COPIA_FUERA") or None,
        "ultimo_envio": enviado,
    }


# ─────────────── Caja ───────────────
def arqueo() -> dict:
    """El último cierre Z y si hay caja abierta ahora mismo."""
    cerrado = q1("""SELECT a.id, a.fecha, a.z_ejercicio, a.z_numero, a.contado_cent, a.esperado_cent,
                           a.diferencia_cent, a.ventas_total_cent, a.tickets, a.cerrado_en,
                           e.nombre AS cerrado_por
                    FROM arqueos a LEFT JOIN empleados e ON e.id=a.cerrado_por
                    WHERE a.estado='cerrado' ORDER BY a.fecha DESC, a.id DESC LIMIT 1""")
    abierto = q1("""SELECT id, fecha, fondo_cent, abierto_en FROM arqueos
                    WHERE estado='abierto' ORDER BY fecha DESC, id DESC LIMIT 1""")
    dias = None
    if cerrado and cerrado["fecha"]:
        dias = (datetime.now().date() - cerrado["fecha"]).days
    return {"ultimo_cerrado": cerrado, "abierto": abierto, "dias_desde_el_cierre": dias}


# ─────────────── Disco ───────────────
def discos() -> list[dict]:
    """El hueco que queda donde vive el código y donde viven las copias.

    Son dos sitios porque pueden ser dos discos: en Raspa las copias acaban en el externo. Si el
    camino no existe todavía (nunca se ha hecho una copia) se mira el primero que exista hacia
    arriba, que es el punto de montaje que de verdad se va a llenar.
    """
    salida, vistos = [], set()
    for nombre, ruta in (("código", RAIZ), ("copias", _dir_copias())):
        p = Path(ruta)
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            uso = shutil.disk_usage(p)
        except OSError:
            continue
        clave = (uso.total, uso.free)
        if clave in vistos:
            continue                                   # mismo disco: no se enseña dos veces
        vistos.add(clave)
        salida.append({"que": nombre, "ruta": str(p), "total_bytes": uso.total,
                       "libre_bytes": uso.free,
                       "libre_pct": round(uso.free / uso.total * 100, 1) if uso.total else 0.0})
    return salida


# ─────────────── Salud ───────────────
def bd() -> dict:
    """Si la base de datos contesta y cuánto tarda en hacerlo."""
    t0 = time.perf_counter()
    try:
        q1("SELECT 1 AS ok")
        ms = round((time.perf_counter() - t0) * 1000, 1)
        version_bd = (q1("SELECT VERSION() AS v") or {}).get("v")
        return {"ok": True, "ms": ms, "version": version_bd}
    except Exception as e:                             # noqa: BLE001 — se informa, no se traga
        return {"ok": False, "ms": None, "version": None, "error": str(e)[:200]}


def esquema() -> dict:
    """La versión del esquema de la base (mejora 19), que es la quinta cosa que había que ir a mirar.

    Aquí es donde más falta hace de las tres: `/api/salud` lo contesta para una máquina y el journal
    para quien entre por SSH, pero este panel es lo que mira una persona cuando «va raro», y «la base
    no es de la misma versión que el código» explica de golpe media lista de síntomas raros.
    """
    from . import migraciones
    try:
        return migraciones.revision()
    except Exception as e:                             # noqa: BLE001 — se informa, no se traga
        return {"ok": False, "tabla": False, "aplicadas": 0, "pendientes": [], "cambiadas": [],
                "sin_huella": 0, "error": str(e)[:200]}


def _avisos(aj: dict, v: dict, c: dict, caja: dict, ds: list[dict], base: dict,
            esq: dict) -> list[dict]:
    """Lo que habría que mirar, de peor a mejor. `clave` es lo que compara un panel central."""
    max_horas = _umbral(aj, "parque_copia_max_horas", 48)
    min_pct = _umbral(aj, "parque_disco_min_pct", 10)
    max_dias = _umbral(aj, "parque_arqueo_max_dias", 2)
    avisos: list[dict] = []
    def apunta(clave, gravedad, texto):
        avisos.append({"clave": clave, "gravedad": gravedad, "texto": texto})

    if not base["ok"]:
        apunta("bd_caida", "mal", "La base de datos no contesta")
    if not c["ultima_completa"]:
        apunta("sin_copia", "mal", f"No hay ninguna copia completa en {c['directorio']}")
    elif c["ultima_completa"]["horas"] > max_horas:
        dias = c["ultima_completa"]["horas"] / 24
        apunta("copia_vieja", "mal" if dias > 7 else "aviso",
               f"La última copia completa es de hace {dias:.1f} días")
    if c["ultima_completa"] and not c["cifradas"]:
        apunta("copia_en_claro", "mal", "Las copias no se están cifrando: no hay clave pública")
    if c["privada_aqui"]:
        apunta("privada_aqui", "mal",
               "La clave privada de las copias sigue en este equipo: sácala y bórrala de aquí")
    if c["ultima_completa"] and not c["destino_fuera"]:
        apunta("copia_dentro", "aviso",
               "Las copias no salen del equipo (KDS_COPIA_FUERA sin poner)")
    for d in ds:
        if d["libre_pct"] < min_pct:
            apunta("disco_lleno", "mal" if d["libre_pct"] < 3 else "aviso",
                   f"Queda el {d['libre_pct']} % libre en {d['ruta']} ({d['que']})")
    if caja["dias_desde_el_cierre"] is None:
        apunta("sin_arqueo", "aviso", "Nunca se ha cerrado un arqueo")
    elif caja["dias_desde_el_cierre"] > max_dias:
        apunta("arqueo_atrasado", "aviso",
               f"El último cierre Z es de hace {caja['dias_desde_el_cierre']} días")
    if esq["cambiadas"]:
        apunta("esquema_cambiado", "mal",
               "Hay migraciones aplicadas cuyo fichero ha cambiado desde entonces: "
               + ", ".join(esq["cambiadas"]))
    elif not esq["tabla"]:
        apunta("esquema_sin_tabla", "aviso",
               "No se puede saber en qué versión está el esquema (falta `esquema_version`)")
    elif esq["pendientes"]:
        apunta("esquema_atrasado", "aviso",
               f"Faltan {len(esq['pendientes'])} migraciones por aplicar: "
               + ", ".join(esq["pendientes"]))
    if v["limpio"] is False:
        apunta("arbol_sucio", "aviso",
               f"Hay {v.get('cuantos_sin_commitear', 0)} cambios sin commitear: "
               "mientras estén, la actualización automática no entra")
    return sorted(avisos, key=lambda a: 0 if a["gravedad"] == "mal" else 1)


def estado() -> dict:
    """La fotografía entera. Esto es lo que lee el panel, de aquí o de un día de dieciocho bares."""
    aj = _ajustes()
    base, v, c, caja, ds = bd(), version(), copias(), arqueo(), discos()
    esq = esquema()
    avisos = _avisos(aj, v, c, caja, ds, base, esq)
    salud = "mal" if any(a["gravedad"] == "mal" for a in avisos) else ("aviso" if avisos else "ok")
    return {
        "local": aj.get("local_nombre") or "",
        "equipo": socket.gethostname(),
        "mirado_en": datetime.now().isoformat(" ", "seconds"),
        "salud": salud,
        "avisos": avisos,
        "version": v,
        "copias": c,
        "arqueo": caja,
        "discos": ds,
        "bd": base,
        "esquema": esq,
        "umbrales": {"copia_max_horas": _umbral(aj, "parque_copia_max_horas", 48),
                     "disco_min_pct": _umbral(aj, "parque_disco_min_pct", 10),
                     "arqueo_max_dias": _umbral(aj, "parque_arqueo_max_dias", 2)},
    }


@router.get("")
def panel(u: dict = Depends(exige("encargado"))):
    """Estado de la instalación: versión, copias, caja, disco y salud.

    Lo pide el encargado —es quien responde de que la copia se esté haciendo— y, el día que
    exista, el panel central con un token de encargado de cada local.
    """
    return estado()
