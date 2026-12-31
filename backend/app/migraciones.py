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

No reaplica una migración cuya huella haya cambiado: lo **avisa**. Reaplicarla sería peor —muchas
no son idempotentes— y callarlo es lo que se quería evitar.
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

    def consulta(self, sql: str) -> list[list[str]]:
        r = subprocess.run(self._orden_base() + ["-N", "-B", self.base, "-e", sql],
                           capture_output=True, text=True, check=True)
        return [l.split("\t") for l in r.stdout.splitlines() if l]

    def ejecuta(self, sql: str) -> None:
        subprocess.run(self._orden_base() + [self.base, "-e", sql],
                       capture_output=True, text=True, check=True)

    def ejecuta_fichero(self, fichero: Path) -> None:
        r = subprocess.run(self._orden_base() + [self.base],
                           input=fichero.read_text(encoding="utf-8"),
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"{fichero.name}: {r.stderr.strip() or 'falló sin decir por qué'}")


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
    pendientes, cambiadas = [], []
    for f in ficheros(raiz):
        if f.name in A_MANO:
            continue
        if f.name not in puestas:
            pendientes.append(f.name)
        elif puestas[f.name] and puestas[f.name] != huella_de(f):
            cambiadas.append(f.name)
    # Apuntadas en la base y que ya no están en el repositorio: casi siempre, un fichero renombrado.
    hay = {f.name for f in ficheros(raiz)}
    huerfanas = sorted(n for n in puestas if n not in hay)
    # La clave es `cuantas` y no `aplicadas` por algo tonto que costó cuatro pruebas rojas: `aplicar`
    # devuelve `{"aplicadas": <la lista de las que acaba de aplicar>, **estado(...)}`, así que una
    # clave con el mismo nombre aquí **pisaba la lista con un número** y quien leyera el resultado
    # recibía un entero donde esperaba una lista.
    return {"pendientes": pendientes, "cambiadas": cambiadas, "huerfanas": huerfanas,
            "cuantas": len(puestas)}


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
        cli.ejecuta(f"INSERT IGNORE INTO {TABLA} (fichero, huella, ms) "
                    f"VALUES ('{f.name}', '{huella_de(f)}', {ms})")
        hechas.append(f.name)
    return {"aplicadas": hechas, "fallo": fallo, **estado(raiz, cli)}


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
        return 1 if d["cambiadas"] else 0
    d = aplicar(raiz, cli, instalar="--instalar" in argv)
    for n in d["aplicadas"]:
        print(f"· aplicada {n}")
    print(f"ampliaciones aplicadas: {len(d['aplicadas'])}")
    if d["cambiadas"]:
        print("⚠ migraciones aplicadas cuyo fichero ha cambiado desde entonces: "
              + ", ".join(d["cambiadas"]))
        print("  No se reaplican (muchas no son idempotentes). Si el cambio importa, hace falta")
        print("  una migración nueva que lo ponga; si no, está bien así y conviene dejarlo dicho.")
    if d["fallo"]:
        print(f"✋ PARADO: {d['fallo']}")
        return 1
    return 0


if __name__ == "__main__":                      # pragma: no cover - entrada de consola
    sys.exit(_cli(sys.argv[1:]))
