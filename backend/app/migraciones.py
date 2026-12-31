"""Aplicador de migraciones con versión en la base (41_esquema_version.sql, mejora 19).

Sabe qué falta, lo aplica en orden y no repite. Y, sobre todo, **sabe si algo ya aplicado ha
cambiado**, que es lo que le faltaba al de antes y lo que más falta ha hecho aquí: dos veces en un
mismo día se editó una migración ya commiteada, y las dos veces hubo que ir a comprobar a mano
contra la máquina viva si estaba aplicada o no. Esa pregunta la contesta ahora la base.

── Lo que se encontró, y con lo que hay que convivir ───────────────────────────────────────────

**La serie nace sucia.** `11_carta_completa.sql` y `11_cliente.sql` comparten número y las dos están
aplicadas desde el 22/09/2026. Así que la clave es el **nombre del fichero**, no el número, y el
orden sale del nombre completo: dos ficheros con el mismo número conviven sin renumerar nada de lo
ya aplicado. Renumerar el pasado sería mentir sobre él.

**Dos ficheros no se aplican nunca de forma automática.** `01_schema.sql` empieza con `DROP TABLE`
—aplicarlo en un local en marcha es borrar el servicio del día— y `02_seed.sql` son datos de
ejemplo. Se instalan a mano, una vez, con `--instalar`.

**El salto es grande.** El local está en la 27 y el repositorio en la 41: al actualizar se aplican
catorce de golpe. Por eso se aplican una a una, en orden, apuntando cada una según termina: si la
novena falla, las ocho anteriores quedan apuntadas y el reintento sigue por donde se quedó, no
desde el principio.

── Lo que este aplicador NO hace ───────────────────────────────────────────────────────────────

No deshace. No hay «bajadas» y no las va a haber: una migración que borra una columna no se puede
deshacer sin inventarse los datos, y en un TPV lo que hay para volver atrás es la copia de la
mejora 3, que es lo honesto. Lo que sí hace es parar en cuanto una falla, en vez de seguir
adelante y dejar la base a medias sin decirlo.

No reaplica una migración cuya huella haya cambiado: lo **avisa y para**. Reaplicarla sería peor
—muchas no son idempotentes— y callarlo es lo que se quería evitar. Avisar sin parar también:
`deploy/raspa/actualizar.sh` hace `migrar.sh || deshacer`, así que mientras esto devolviera 0 el
despliegue entraba igual y el aviso se quedaba en una línea del journal que no lee nadie. Desde el
31/12/2026 el aplicador sale distinto de 0 si hay alguna cambiada, en los dos modos, y el
despliegue se deshace solo.

── Las que ya estaban puestas, y por qué se sellan ─────────────────────────────────────────────

Las filas que vienen de la tabla vieja entran con `huella = NULL`, que quiere decir «aplicada antes
de que hubiera huellas». Eso es verdad, pero la consecuencia es la que importa y faltaba decirla:
**mientras sigan a NULL no se pueden verificar nunca**, así que las veintiséis migraciones que el
bar ya tiene puestas —toda la serie 01…27— se podían editar eternamente sin que saltara nada. O
sea, justo las más antiguas, que son las que más tiempo han tenido para que alguien las toque; y no
es teórico, porque `22_pedido_cliente.sql` se editó el mismo día que se escribió esto.

Por eso la primera pasada que aplica las **sella** con el contenido de hoy (`sellar_las_de_antes`).
Dicho sin adornos: el sello **no comprueba el pasado** —si una ya se había editado, el sello guarda
la versión de hoy y da esa diferencia por buena, porque esa información se perdió el día que se
editó sin huella— pero **cierra el agujero hacia delante**, que es el motivo entero de la mejora.
Queda escrito en la propia fila, en `notas`, para que una sellada no se confunda con una aplicada.
"""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

# Nunca de forma automática: ver la cabecera.
A_MANO = ("01_schema.sql", "02_seed.sql")
TABLA = "esquema_version"


def _orden(fichero: Path):
    """Por número y luego por nombre completo.

    El nombre completo desempata, y hace falta: el 11 está duplicado. Ordenar solo por número
    dejaría el orden de esos dos al azar del sistema de ficheros, y aunque hoy da igual —los dos
    están aplicados— un orden que depende de la máquina es justo lo que no se quiere en un
    aplicador de migraciones.
    """
    m = re.match(r"(\d+)", fichero.name)
    return (int(m.group(1)) if m else 9999, fichero.name)


def ficheros(raiz: Path) -> list[Path]:
    """Las migraciones del repositorio, en el orden en que se aplican."""
    return sorted((raiz / "sql").glob("[0-9][0-9]_*.sql"), key=_orden)


def huella_de(fichero: Path) -> str:
    return hashlib.sha256(fichero.read_bytes()).hexdigest()


def comilla(valor: str) -> str:
    """Un literal de cadena para SQL, escapado.

    Hace falta porque por aquí no hay sentencias preparadas: estos ficheros los aplica el cliente de
    consola (ver `Cliente`), así que el SQL se arma como texto. El riesgo real es bajo —los nombres
    salen de un glob `[0-9][0-9]_*.sql`, no de nadie de fuera— pero «bajo» no es «ninguno»: un
    fichero con una comilla en el nombre parte la sentencia, y entonces el fallo no es un error de
    sintaxis que se vea, sino un `INSERT` que hace otra cosa. Se escapa la barra y la comilla, que
    es lo que entiende MariaDB mientras no esté `NO_BACKSLASH_ESCAPES`.
    """
    return "'" + valor.replace("\\", "\\\\").replace("'", "''") + "'"


class Cliente:
    """Habla con MariaDB por el cliente de consola, no por PyMySQL.

    Y es a propósito: estos ficheros llevan `DELIMITER`, procedimientos y varias sentencias por
    fichero, y PyMySQL no ejecuta eso. Es además lo que ya hacían `migrar.sh` y el montaje de las
    pruebas, así que el aplicador se comporta igual que lo que sustituye.
    """

    def __init__(self, base: str, socket: str | None = None, usuario: str | None = None):
        self.base = base
        self.socket = socket or os.getenv("KDS_DB_SOCKET") or ""
        self.usuario = usuario or os.getenv("KDS_DB_USER") or ""

    def _orden_base(self) -> list[str]:
        orden = ["mariadb"]
        if self.socket:
            orden.append(f"--socket={self.socket}")
        if self.usuario:
            orden.append(f"-u{self.usuario}")
        return orden + ["--skip-ssl"]

    def _corre(self, orden: list[str], entrada: str | None = None,
               que: str = "") -> subprocess.CompletedProcess:
        """Lanza el cliente y, si falla, **levanta con el motivo que ha dado MariaDB**.

        Esto era un `check=True` con `capture_output=True`, que es la peor pareja posible: el
        `CalledProcessError` que levanta dice «returned non-zero exit status 1» y nada más, porque
        el texto de esa excepción NO incluye el `stderr`, y el `stderr` es lo único que dice qué ha
        pasado —«Unknown column», «Access denied», «Table doesn't exist»—. Capturarlo para luego
        tirarlo es dejar al que recoja el fallo sin la única línea que le sirve, y en una noche de
        despliegue eso son veinte minutos de SSH para averiguar algo que la máquina ya había dicho.
        """
        r = subprocess.run(orden, input=entrada, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{que or orden[-1]}: "
                               f"{r.stderr.strip() or 'falló sin decir por qué'}")
        return r

    def consulta(self, sql: str) -> list[list[str]]:
        r = self._corre(self._orden_base() + ["-N", "-B", self.base, "-e", sql], que=sql[:120])
        return [l.split("\t") for l in r.stdout.splitlines() if l]

    def ejecuta(self, sql: str) -> None:
        self._corre(self._orden_base() + [self.base, "-e", sql], que=sql[:120])

    def ejecuta_fichero(self, fichero: Path) -> None:
        self._corre(self._orden_base() + [self.base],
                    entrada=fichero.read_text(encoding="utf-8"), que=fichero.name)


def asegura_tabla(cli: Cliente) -> None:
    """Crea la tabla de versiones si no está, e importa la cuenta vieja.

    Lo hace el aplicador y no solo la migración 41, y tiene que ser así: la 41 crea la tabla donde
    el aplicador apunta, o sea que sin esto el primer apunte no tendría dónde ir. Las dos vías
    convergen y las dos son idempotentes.
    """
    cli.ejecuta(f"""CREATE TABLE IF NOT EXISTS {TABLA} (
        fichero     VARCHAR(120) NOT NULL PRIMARY KEY,
        huella      CHAR(64)     NULL,
        aplicada_en DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
        ms          INT          NULL,
        notas       VARCHAR(200) NULL
    ) ENGINE=InnoDB""")
    vieja = cli.consulta("""SELECT COUNT(*) FROM information_schema.tables
                            WHERE table_schema=DATABASE() AND table_name='migraciones'""")
    if vieja and vieja[0][0] != "0":
        cli.ejecuta(f"""INSERT IGNORE INTO {TABLA} (fichero, huella, aplicada_en, notas)
                        SELECT fichero, NULL, aplicada, 'importada de la tabla migraciones'
                          FROM migraciones""")


def aplicadas(cli: Cliente) -> dict[str, str | None]:
    """Lo que la base dice tener puesto: fichero → huella (None si se aplicó antes de las huellas)."""
    filas = cli.consulta(f"SELECT fichero, COALESCE(huella,'') FROM {TABLA}")
    return {f[0]: (f[1] or None) for f in filas}


def estado(raiz: Path, cli: Cliente) -> dict:
    """Qué falta, qué sobra y qué ha cambiado. No toca nada: sirve para mirar antes de aplicar."""
    asegura_tabla(cli)
    puestas = aplicadas(cli)
    pendientes, cambiadas, sin_huella = [], [], []
    for f in ficheros(raiz):
        if f.name in A_MANO:
            continue
        if f.name not in puestas:
            pendientes.append(f.name)
        elif not puestas[f.name]:
            # Apuntada sin huella: no se puede comparar con nada, así que no se puede decir ni que
            # esté bien ni que esté mal. Se cuenta aparte y se sella en la primera pasada que
            # aplique (ver `sellar_las_de_antes`), porque callarlo deja un agujero permanente.
            sin_huella.append(f.name)
        elif puestas[f.name] != huella_de(f):
            cambiadas.append(f.name)
    # Apuntadas en la base y que ya no están en el repositorio: casi siempre, un fichero renombrado.
    hay = {f.name for f in ficheros(raiz)}
    huerfanas = sorted(n for n in puestas if n not in hay)
    # La clave es `cuantas` y no `aplicadas` por algo tonto que costó cuatro pruebas rojas: `aplicar`
    # devuelve `{"aplicadas": <la lista de las que acaba de aplicar>, **estado(...)}`, así que una
    # clave con el mismo nombre aquí **pisaba la lista con un número** y quien leyera el resultado
    # recibía un entero donde esperaba una lista.
    return {"pendientes": pendientes, "cambiadas": cambiadas, "huerfanas": huerfanas,
            "sin_huella": sin_huella, "cuantas": len(puestas)}


def sellar_las_de_antes(raiz: Path, cli: Cliente) -> list[str]:
    """Pone huella a las filas que la tienen a NULL, con el contenido de HOY. Devuelve cuáles.

    POR QUÉ, Y QUÉ SIGNIFICA EXACTAMENTE, que es lo que importa aquí
    ─────────────────────────────────────────────────────────────────
    Las filas importadas de la tabla vieja entran con `huella = NULL`, que quiere decir «aplicada
    antes de que hubiera huellas». Eso estaba escrito. Lo que no estaba escrito es la consecuencia,
    que es la que de verdad cuenta: mientras sigan a NULL **no se pueden verificar nunca**, así que
    las veintiséis migraciones que el bar ya tiene puestas —toda la serie 01…27— se podían seguir
    editando eternamente sin que saltara nada. Y no es teórico: `22_pedido_cliente.sql` se editó el
    mismo día que se escribió todo esto, y en la máquina del bar esa edición es invisible.

    O sea que «NULL para siempre» deja fuera del invento justo a las que llevan más tiempo
    aplicadas, que son las que más posibilidades han tenido de que alguien las toque. La otra opción
    —la que se ha tomado— es sellarlas con el contenido de hoy. Lo que eso significa, dicho sin
    adornos para que nadie lo lea de más:

      · **NO verifica el pasado.** Si una de esas ya se editó entre el día que se aplicó y hoy, el
        sello guarda la versión de hoy y da por buena esa diferencia. Esa información se perdió
        cuando se editó sin huella, y no hay manera de recuperarla: inventarla sería peor.
      · **Sí cierra el agujero hacia delante.** A partir del sello, cualquier edición de esos
        ficheros la detecta la base igual que la de los demás, que es el motivo entero de la mejora.
      · Queda dicho en la propia fila: `notas` dice que se selló y cuándo, así que una fila sellada
        no se puede confundir con una aplicada por el aplicador.

    Se hace SOLO al aplicar, nunca al mirar: `--mirar` tiene que poder usarse en un local en marcha
    sin escribir una línea, y hay una prueba que lo exige.
    """
    puestas = aplicadas(cli)
    # Las de `A_MANO` quedan fuera, como en `estado()`: el aplicador no las lleva, así que sellarlas
    # haría que `selladas` y `sin_huella` hablaran de universos distintos.
    hay = {f.name: f for f in ficheros(raiz) if f.name not in A_MANO}
    sellar = sorted(n for n, h in puestas.items() if not h and n in hay)
    for nombre in sellar:
        cli.ejecuta(f"UPDATE {TABLA} SET huella={comilla(huella_de(hay[nombre]))}, "
                    f"notas={comilla('sellada el ' + _hoy() + ': contenido de ese día, no es una '
                                     'comprobación del pasado')} "
                    f"WHERE fichero={comilla(nombre)} AND huella IS NULL")
    return sellar


def _hoy() -> str:
    from datetime import date
    return date.today().isoformat()


def aplicar(raiz: Path, cli: Cliente, instalar: bool = False) -> dict:
    """Aplica lo que falte, en orden, apuntando cada una según termina.

    Si una falla, **para ahí**: las anteriores quedan apuntadas y el reintento sigue por donde se
    quedó. Seguir adelante dejaría la base a medias sin decirlo, que es como se pierde una tarde
    buscando por qué falta una columna.
    """
    import time

    asegura_tabla(cli)
    if instalar:
        for nombre in A_MANO:
            f = raiz / "sql" / nombre
            if f.is_file():
                cli.ejecuta_fichero(f)

    # Las que venían de la tabla vieja se sellan aquí, antes de nada: es una vía de escritura, que es
    # donde toca. Ver `sellar_las_de_antes` para qué significa (y qué NO significa) el sello.
    selladas = sellar_las_de_antes(raiz, cli)

    puestas = aplicadas(cli)
    hechas, fallo = [], None
    for f in ficheros(raiz):
        if f.name in A_MANO or f.name in puestas:
            continue
        empezo = time.monotonic()
        try:
            cli.ejecuta_fichero(f)
        except RuntimeError as e:
            fallo = str(e)
            break
        ms = int((time.monotonic() - empezo) * 1000)
        # El apunte va DENTRO del try, y no es cosmético: si la migración se aplica y el apunte
        # falla, queda aplicada y sin apuntar, que es exactamente lo que el contrato de este módulo
        # dice que no pasa —y la siguiente pasada la reaplicaría, que es peor—. Antes ese `INSERT`
        # estaba fuera y reventaba la ejecución entera con un `CalledProcessError` pelado, sin decir
        # cuál se había quedado a medias. Ahora para igual, pero diciendo qué hay que hacer.
        try:
            cli.ejecuta(f"INSERT IGNORE INTO {TABLA} (fichero, huella, ms) VALUES "
                        f"({comilla(f.name)}, {comilla(huella_de(f))}, {ms})")
        except RuntimeError as e:
            fallo = (f"{f.name}: SE HA APLICADO pero no se ha podido apuntar en {TABLA} ({e}). "
                     f"Hay que apuntarla a mano antes de volver a pasar el aplicador, o la "
                     f"siguiente pasada la reaplicará creyendo que falta.")
            break
        hechas.append(f.name)
    return {"aplicadas": hechas, "selladas": selladas, "fallo": fallo, **estado(raiz, cli)}


# ─────────────── La comprobación al arrancar (y las dos rutas que la enseñan) ───────────────
# El criterio de la mejora pedía «comprobación al arrancar», y faltaba: nadie fuera de este módulo
# leía `esquema_version`, así que la información existía y no la veía nadie sin entrar por SSH a
# pasar `--mirar` a mano. Se mira en tres sitios y cada uno tiene su motivo:
#
#   · al arrancar el servicio, una línea en el journal (es lo que se mira cuando algo no cuadra);
#   · en `/api/salud`, que es lo que consulta `actualizar.sh` después de reiniciar;
#   · en `/api/parque`, que es el panel del encargado y lo que leerá un día el panel de 18 bares.
#
# Aquí se lee por la conexión de la aplicación (PyMySQL) y NO por el cliente de consola: esto lo
# llaman rutas, y lanzar un proceso por petición para esto no tiene ningún sentido. Por eso la
# comprobación no aplica nada ni crea nada; solo mira.
def revision(raiz: Path | None = None) -> dict:
    """Si el esquema de la base es el que espera este código. Solo lee.

    `ok` es `False` tanto si falta por aplicar como si algo aplicado ha cambiado, porque las dos
    cosas significan lo mismo para quien mira: **el código y la base no son la misma versión**.
    """
    from .db import q

    raiz = raiz or Path(__file__).resolve().parents[1]
    try:
        filas = q(f"SELECT fichero, huella FROM {TABLA}")
    except Exception as e:                       # noqa: BLE001 — se informa, no se traga
        # La tabla no está (base anterior a la 41) o la base no contesta. Lo segundo ya lo dice
        # `/api/salud` por su cuenta; lo primero es una respuesta legítima: «no se sabe».
        return {"ok": False, "tabla": False, "aplicadas": 0, "pendientes": [], "cambiadas": [],
                "sin_huella": 0, "error": str(e)[:200]}
    puestas = {f["fichero"]: f["huella"] for f in filas}
    pendientes, cambiadas, sin_huella = [], [], []
    for f in ficheros(raiz):
        if f.name in A_MANO:
            continue
        if f.name not in puestas:
            pendientes.append(f.name)
        elif not puestas[f.name]:
            sin_huella.append(f.name)
        elif puestas[f.name] != huella_de(f):
            cambiadas.append(f.name)
    return {"ok": not pendientes and not cambiadas, "tabla": True, "aplicadas": len(puestas),
            "pendientes": pendientes, "cambiadas": cambiadas, "sin_huella": len(sin_huella)}


def avisar_al_arrancar(imprimir=print) -> dict:
    """La comprobación del arranque. No tumba el servicio: lo dice y sigue.

    Y es a propósito, porque las dos opciones tienen su precio y aquí el otro es más caro: si el
    esquema no cuadra, un TPV que no arranca deja al bar sin poder cobrar, y una base a la que le
    falta una columna normalmente deja fallar cuatro pantallas y no las dieciséis. Lo que sí hace
    falta es **que no se despliegue** con una migración cambiada, y eso se para antes y en el sitio
    que corresponde: el aplicador sale distinto de 0 y `actualizar.sh` deshace.
    """
    r = revision()
    if not r["tabla"]:
        imprimir(f"⚠ esquema: no se puede comprobar ({r.get('error', '')})")
    elif r["cambiadas"]:
        imprimir("⚠ esquema: migraciones aplicadas cuyo fichero HA CAMBIADO: "
                 + ", ".join(r["cambiadas"]))
    elif r["pendientes"]:
        imprimir(f"⚠ esquema: faltan {len(r['pendientes'])} migraciones por aplicar: "
                 + ", ".join(r["pendientes"]))
    else:
        imprimir(f"· esquema al día: {r['aplicadas']} migraciones apuntadas")
    return r


def _cli(argv: list[str]) -> int:
    raiz = Path(__file__).resolve().parents[1]
    base = os.getenv("KDS_DB_NAME", "kds_tpv")
    cli = Cliente(base)
    if "--mirar" in argv:
        d = estado(raiz, cli)
        print(f"base {base}: {d['cuantas']} aplicadas, {len(d['pendientes'])} pendientes")
        for n in d["pendientes"]:
            print(f"  pendiente  {n}")
        for n in d["cambiadas"]:
            print(f"  CAMBIADA   {n}  (aplicada y el fichero ya no es el mismo)")
        for n in d["huerfanas"]:
            print(f"  huérfana   {n}  (apuntada y ya no está en el repositorio)")
        if d["sin_huella"]:
            print(f"  {len(d['sin_huella'])} apuntadas sin huella (de la tabla vieja): se sellarán "
                  f"con el contenido de hoy en la primera pasada que aplique")
        return 1 if d["cambiadas"] else 0
    d = aplicar(raiz, cli, instalar="--instalar" in argv)
    for n in d["selladas"]:
        print(f"· sellada  {n}  (venía sin huella; desde hoy se puede verificar)")
    for n in d["aplicadas"]:
        print(f"· aplicada {n}")
    print(f"ampliaciones aplicadas: {len(d['aplicadas'])}")
    if d["fallo"]:
        print(f"✋ PARADO: {d['fallo']}")
        return 1
    if d["cambiadas"]:
        # **Esto sale distinto de 0 y para el despliegue**, y es el motivo entero de poner huellas.
        # Antes se imprimían estas tres líneas y se devolvía 0: `actualizar.sh` hace
        # `bash migrar.sh || deshacer`, así que con un 0 el despliegue seguía adelante tan contento y
        # el aviso se quedaba en una línea del journal que no lee nadie. Avisar sin parar, en una
        # máquina con el servicio del día dentro, es casi lo mismo que no avisar.
        print("✋ PARADO: migraciones aplicadas cuyo fichero ha cambiado desde entonces: "
              + ", ".join(d["cambiadas"]))
        print("  No se reaplican: muchas no son idempotentes y reaplicar a ciegas es peor. Si el")
        print("  cambio importa, hace falta una migración NUEVA que lo ponga; si no importa, se")
        print("  vuelve a poner el fichero como estaba o se sella a mano, y entonces esto pasa.")
        return 1
    return 0


if __name__ == "__main__":                      # pragma: no cover - entrada de consola
    sys.exit(_cli(sys.argv[1:]))
