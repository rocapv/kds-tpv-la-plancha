"""Comanda impresa por estación, en ESC/POS (37_impresion.sql, mejora 6).

Se prueba **sin impresora**, que es la única manera de probarlo en una suite: los bytes se generan
con la impresora de mentira de `python-escpos` (`Dummy`, que acumula exactamente lo que se mandaría
por el puerto) y se comparan con un patrón; y el envío se comprueba contra un fichero y contra un
puerto cerrado.

Las tres cosas que no se pueden romper, y que aquí se fijan:

  · **viene apagada de fábrica** y apagada no escribe nada;
  · **una comanda por estación**, no el papel entero en las dos impresoras;
  · **una impresora que no responde no tumba la comanda**: el plato ya está en la pantalla de
    cocina y en la base de datos, y eso no puede depender de que haya papel.
"""
import pytest

from conftest import mesa_libre

CHEESEBURGER = 2      # plancha
PATATAS = 7           # freidora: con los dos se prueba la comanda por estación


def _db():
    from app import db
    return db


def _comanda():
    from app import comanda
    return comanda


@pytest.fixture
def ajustes(cliente, encargado, tmp_path, monkeypatch):
    """Pone ajustes y los deja como estaban, pase lo que pase en la prueba.

    Declara de entrada la carpeta de comandas: desde el arreglo de la mejora 6, un destino de
    fichero solo vale si cae dentro de `impresion_carpeta`, así que sin esto no se podría probar
    nada contra fichero. Que haya que declararla es justo lo que se quería.
    """
    previos = {}

    def poner(**kv):
        de_antes = cliente.get("/api/ajustes", headers=encargado).json()
        for clave, valor in kv.items():
            previos.setdefault(clave, de_antes.get(clave, ""))
            r = cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": str(valor)})
            assert r.status_code == 200, r.text

    # La carpeta de comandas es una variable del ENTORNO, no un ajuste: es una guarda contra lo
    # que puede poner quien edita los ajustes, así que no puede vivir en la tabla que vigila.
    monkeypatch.setenv("KDS_IMPRESION_CARPETA", str(tmp_path))
    yield poner
    for clave, valor in previos.items():
        cliente.put(f"/api/ajustes/{clave}", headers=encargado, json={"valor": valor})


@pytest.fixture
def pedido(cliente, camarero):
    pid = cliente.post("/api/pedidos", headers=camarero,
                       json={"tipo": "sala",
                             "mesa_id": mesa_libre(cliente, camarero)["id"]}).json()["id"]
    yield pid
    if cliente.get(f"/api/pedidos/{pid}", headers=camarero).json()["estado"] == "abierto":
        cliente.post(f"/api/pedidos/{pid}/anular", headers=camarero)


# ─────────────── Los bytes ───────────────
def test_los_bytes_de_la_comanda_siguen_el_patron():
    """El patrón, trozo a trozo: inicialización, cabecera, líneas y corte.

    No se compara el volcado entero con una cadena literal a propósito: eso ataría la prueba a la
    versión exacta de `python-escpos` y se rompería al actualizarla sin que nada estuviera mal. Lo
    que se fija es lo que de verdad tiene que estar: que empiece inicializando, que el texto sea el
    que es —con los modificadores y la nota sangrados bajo su plato— y que acabe cortando.
    """
    c = _comanda()
    datos = c.construir({
        "pedido_id": 42, "mesa": "S3", "tipo": "sala", "camarero": "Laura",
        "desde": __import__("datetime").datetime(2026, 12, 31, 13, 42),
        "lineas": [
            {"cantidad": 2, "producto": "Fundido de Ceres",
             "modificadores": [{"nombre": "Al punto"}, {"nombre": "Sin cebolla"}],
             "notas": "alergia al sesamo"},
            {"cantidad": 1, "producto": "Patatas deluxe", "modificadores": [], "notas": None},
        ]}, "plancha", cols=42)

    assert isinstance(datos, bytes)
    assert datos.startswith(b"\x1b@"), "una comanda empieza inicializando la impresora (ESC @)"
    assert b"\x1dV" in datos, "y acaba cortando el papel (GS V)"

    texto = datos.decode("latin-1")
    assert "PLANCHA" in texto, "la estación, en grande y en mayúsculas"
    assert "S3" in texto and "Comanda #42" in texto and "13:42" in texto
    assert "2 x Fundido de Ceres" in texto
    # Lo elegido y la nota, sangrados debajo de su plato: primero qué, luego qué tiene de distinto.
    assert texto.index("2 x Fundido de Ceres") < texto.index("   - Al punto") < texto.index("   - Sin cebolla")
    assert "   * alergia al sesamo" in texto
    assert texto.index("   - Sin cebolla") < texto.index("1 x Patatas deluxe")
    assert "Toma: Laura" in texto
    # Y el ancho se respeta: la raya mide lo que se le ha pedido.
    assert "-" * 42 in texto and "-" * 43 not in texto


def test_el_ancho_del_papel_se_respeta():
    """58 mm son 32 caracteres; 80 mm, 42. Pasarse parte las líneas en la impresora."""
    c = _comanda()
    estrecho = c.construir({"pedido_id": 1, "mesa": "S1", "lineas": []}, "barra", cols=32)
    assert ("-" * 32) in estrecho.decode("latin-1")
    assert ("-" * 33) not in estrecho.decode("latin-1")


# ─────────────── El interruptor ───────────────
def test_viene_apagada_de_fabrica(cliente, encargado):
    """La decisión del proyecto sigue siendo «todo en pantalla»: esto se enciende a mano."""
    puestos = cliente.get("/api/ajustes", headers=encargado).json()
    assert puestos["impresion_activa"] == "no"
    # Y ninguna estación trae impresora puesta.
    assert all(v == "" for k, v in puestos.items() if k.startswith("impresora_"))
    assert _comanda().activa() is False


def test_apagada_no_escribe_nada(cliente, camarero, encargado, ajustes, pedido, tmp_path):
    papel = tmp_path / "plancha.bin"
    ajustes(impresion_activa="no", impresora_plancha=str(papel))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200
    assert r.json()["impresion"] == []
    assert not papel.exists(), "con el interruptor apagado no se toca la impresora"


# ─────────────── El envío ───────────────
def test_la_comanda_sale_a_fichero(cliente, camarero, encargado, ajustes, pedido, tmp_path):
    papel = tmp_path / "plancha.bin"
    ajustes(impresion_activa="si", impresora_plancha=str(papel))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 2})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200, r.text
    impresion = r.json()["impresion"]
    assert len(impresion) == 1 and impresion[0]["ok"] is True
    assert impresion[0]["via"] == "fichero" and impresion[0]["estacion"] == "plancha"
    contenido = papel.read_bytes().decode("latin-1")
    assert "PLANCHA" in contenido and "2 x" in contenido


def test_una_comanda_por_estacion(cliente, camarero, encargado, ajustes, pedido, tmp_path):
    """La plancha no tiene por qué leer lo que hace la freidora."""
    plancha, freidora = tmp_path / "pl.bin", tmp_path / "fr.bin"
    ajustes(impresion_activa="si", impresora_plancha=str(plancha),
            impresora_freidora=str(freidora))
    for prod in (CHEESEBURGER, PATATAS):
        cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                     json={"producto_id": prod, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    salidas = {s["estacion"]: s for s in r.json()["impresion"]}
    assert set(salidas) == {"plancha", "freidora"} and all(s["ok"] for s in salidas.values())
    en_plancha = plancha.read_bytes().decode("latin-1")
    en_freidora = freidora.read_bytes().decode("latin-1")
    assert "PLANCHA" in en_plancha and "FREIDORA" in en_freidora
    # Y cada papel lleva SOLO lo suyo. Los nombres se cogen de la carta y no se escriben a mano:
    # el tema de la casa los renombra («Patatas fritas» es «Regolito frito»), así que una prueba
    # con el nombre a pelo mide el tema, no la impresión.
    carta = cliente.get("/api/catalogo", headers=camarero).json()
    nombre = {p["id"]: p["nombre"] for c in carta for p in c["productos"]}
    assert nombre[PATATAS] not in en_plancha
    assert nombre[PATATAS] in en_freidora
    assert nombre[CHEESEBURGER] in en_plancha


def test_no_se_reimprime_lo_que_ya_estaba_en_cocina(cliente, camarero, encargado, ajustes,
                                                    pedido, tmp_path):
    papel = tmp_path / "plancha.bin"
    ajustes(impresion_activa="si", impresora_plancha=str(papel))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    primera = papel.read_bytes()
    # Segundo envío sin líneas nuevas: no sale papel.
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.json()["impresion"] == []
    assert papel.read_bytes() == primera


def test_una_impresora_que_no_responde_no_tumba_la_comanda(cliente, camarero, cocina, encargado,
                                                           ajustes, pedido):
    """Lo más importante de la mejora: el papel es un extra, la comanda no.

    El puerto 1 de localhost no escucha nadie, así que la conexión se rechaza al instante.
    """
    ajustes(impresion_activa="si", impresora_plancha="127.0.0.1:1")
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200, "una impresora caída no puede devolver un error al camarero"
    fallo = r.json()["impresion"][0]
    assert fallo["ok"] is False and fallo["motivo"]
    # Y la comanda está donde tiene que estar: en la pantalla de cocina.
    comandas = cliente.get("/api/kds", headers=cocina).json()["comandas"]
    assert any(c["pedido_id"] == pedido for c in comandas)


def test_una_estacion_sin_impresora_no_es_un_error(cliente, camarero, encargado, ajustes, pedido):
    ajustes(impresion_activa="si", impresora_plancha="")
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200
    assert r.json()["impresion"][0]["ok"] is False
    assert "no tiene impresora" in r.json()["impresion"][0]["motivo"]


# ─────────────── Lo que ve quien instala ───────────────
def test_el_estado_dice_a_donde_va_cada_estacion(cliente, encargado, ajustes, tmp_path):
    ajustes(impresora_plancha=str(tmp_path / "x.bin"))
    d = cliente.get("/api/impresion", headers=encargado).json()
    assert d["biblioteca"] is True and d["ancho"] == 42
    plancha = next(e for e in d["estaciones"] if e["clave"] == "plancha")
    assert plancha["destino"].endswith("x.bin")


def test_la_prueba_de_impresion_escribe_de_verdad(cliente, encargado, ajustes, tmp_path):
    """Sirve para comprobar la impresora ANTES de encender el interruptor, así que no lo mira."""
    papel = tmp_path / "prueba.bin"
    ajustes(impresion_activa="no", impresora_plancha=str(papel))
    r = cliente.post("/api/impresion/prueba?estacion=plancha", headers=encargado)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert "Comanda de prueba" in papel.read_bytes().decode("latin-1")


def test_la_prueba_avisa_si_falta_configurar(cliente, encargado, ajustes):
    ajustes(impresora_plancha="")
    r = cliente.post("/api/impresion/prueba?estacion=plancha", headers=encargado)
    assert r.status_code == 409 and "impresora_plancha" in r.json()["detail"]
    assert cliente.post("/api/impresion/prueba?estacion=noexiste",
                        headers=encargado).status_code == 404


def test_solo_gestion_toca_la_impresion(cliente, camarero, cocina):
    assert cliente.get("/api/impresion", headers=camarero).status_code == 403
    assert cliente.post("/api/impresion/prueba?estacion=plancha",
                        headers=cocina).status_code == 403
    assert cliente.get("/api/impresion").status_code == 401


# ─────────────── Sin la biblioteca ───────────────
def test_sin_la_biblioteca_el_tpv_sigue_funcionando(cliente, camarero, encargado, ajustes,
                                                    pedido, monkeypatch):
    """La dependencia es opcional: un local sin impresora no tiene por qué cargar con ella, y el
    día que `pip` falle en una Raspberry el servicio tiene que levantar igual."""
    c = _comanda()
    monkeypatch.setattr(c, "HAY_ESCPOS", False)
    ajustes(impresion_activa="si", impresora_plancha="/tmp/no-se-usa.bin")

    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200, "sin biblioteca se sigue mandando a cocina"
    assert "python-escpos" in r.json()["impresion"][0]["motivo"]
    # Y quien pida imprimir a mano recibe un 503 que dice qué instalar, no un 500.
    assert cliente.post("/api/impresion/prueba?estacion=plancha",
                        headers=encargado).status_code == 503


# ─────────────── El arreglo: lo que NO puede bloquear ni desbordar ───────────────
def test_la_impresion_no_corre_sobre_el_bucle_de_eventos(cliente, camarero, encargado, ajustes,
                                                          pedido, monkeypatch):
    """Lo más grave que tenía la mejora 6, y lo que esta prueba impide que vuelva.

    El socket tiene hasta tres segundos de espera por estación, y antes de eso resuelve el nombre
    de la máquina, que no tiene reloj ninguno. Corriendo sobre el bucle de eventos, una impresora
    que traga paquetes sin contestar no bloquea solo la petición que la disparó: bloquea el
    SERVICIO ENTERO, el KDS y el monitor de la barra incluidos.

    La comprobación no mira nombres de hilo, que en el cliente de pruebas no son los de producción,
    sino la única propiedad que importa: en el hilo donde se abre el socket **no puede haber un
    bucle de eventos corriendo**. Si se vuelve a llamar en línea, `get_running_loop()` lo encuentra.
    """
    import asyncio

    from app import comanda as c
    visto = {}

    def _finge_red(host, puerto, datos, espera=3.0):
        try:
            asyncio.get_running_loop()
            visto["sobre_el_bucle"] = True
        except RuntimeError:
            visto["sobre_el_bucle"] = False

    monkeypatch.setattr(c, "_a_red", _finge_red)
    ajustes(impresion_activa="si", impresora_plancha="10.0.0.9:9100")
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200, r.text
    assert visto.get("sobre_el_bucle") is False, "el socket se ha abierto sobre el bucle de eventos"


def test_la_conexion_lleva_reloj_y_el_plantón_no_tumba_la_comanda(cliente, camarero, cocina,
                                                                   encargado, ajustes, pedido,
                                                                   monkeypatch):
    """La prueba que faltaba: el camino del TIEMPO DE ESPERA.

    La que ya había usa el puerto 1, que rechaza al instante, así que nunca tocaba este camino: una
    impresora que acepta el paquete y no contesta nunca es un fallo distinto al de una apagada.
    """
    from app import comanda as c
    pedido_asi = {}

    def _finge_create_connection(direccion, timeout=None, *a, **k):
        pedido_asi["timeout"] = timeout
        raise TimeoutError("la impresora no contesta")

    monkeypatch.setattr(c.socket, "create_connection", _finge_create_connection)
    ajustes(impresion_activa="si", impresora_plancha="impresora-plancha.local")
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)

    assert r.status_code == 200, "un plantón de la impresora no puede devolver un error al camarero"
    assert pedido_asi["timeout"], "la conexión se ha abierto SIN tiempo de espera"
    assert 0 < pedido_asi["timeout"] <= 10
    fallo = r.json()["impresion"][0]
    assert fallo["ok"] is False and "TimeoutError" in fallo["motivo"]
    # Y la comanda está en la pantalla de cocina, que es lo que no se puede perder.
    assert any(x["pedido_id"] == pedido
               for x in cliente.get("/api/kds", headers=cocina).json()["comandas"])


def test_no_se_escribe_fuera_de_la_carpeta_de_comandas(cliente, camarero, encargado, ajustes,
                                                       pedido, tmp_path, monkeypatch):
    """El destino sale de `ajustes`, y los ajustes los cambia cualquier encargado desde una
    pantalla: sin acotar, «cambiar un ajuste» sería «añadir bytes al final de cualquier fichero en
    el que el servicio pueda escribir»."""
    fuera = tmp_path.parent / "fuera-de-la-carpeta.bin"
    ajustes(impresion_activa="si", impresora_plancha=str(fuera))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.status_code == 200
    assert r.json()["impresion"][0]["ok"] is False
    assert "fuera de la carpeta" in r.json()["impresion"][0]["motivo"]
    assert not fuera.exists()
    # Y con la carpeta sin declarar tampoco se escribe en ningún sitio.
    dentro = tmp_path / "plancha.bin"
    monkeypatch.delenv("KDS_IMPRESION_CARPETA", raising=False)
    ajustes(impresora_plancha=str(dentro))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert "carpeta de comandas configurada" in r.json()["impresion"][0]["motivo"]
    assert not dentro.exists()


def test_el_fichero_de_comandas_tiene_tope(cliente, camarero, encargado, ajustes, pedido,
                                           tmp_path, monkeypatch):
    """Una impresora de fichero que nadie vacía llena el disco de la Raspberry, y con el disco
    lleno no se cobra."""
    papel = tmp_path / "plancha.bin"
    papel.write_bytes(b"x" * 2048)
    monkeypatch.setenv("KDS_IMPRESION_TOPE_KB", "1")
    ajustes(impresion_activa="si", impresora_plancha=str(papel))
    cliente.post(f"/api/pedidos/{pedido}/lineas", headers=camarero,
                 json={"producto_id": CHEESEBURGER, "cantidad": 1})
    r = cliente.post(f"/api/pedidos/{pedido}/enviar", headers=camarero)
    assert r.json()["impresion"][0]["ok"] is False
    assert "tope" in r.json()["impresion"][0]["motivo"]
    assert papel.stat().st_size == 2048, "no se ha añadido ni un byte por encima del tope"


def test_el_modulo_se_importa_sin_la_biblioteca(cliente, encargado):
    """La decisión 2 del módulo, comprobada de verdad y no de mentira.

    La otra prueba cambia la bandera `HAY_ESCPOS` con `monkeypatch`, que está bien para comprobar
    las guardas, pero `escpos` sigue importado y la rama `except ImportError` NO SE EJECUTA NUNCA:
    no demuestra lo que el módulo promete, que es que el servicio levanta en una máquina sin la
    biblioteca. Esto lo comprueba en un proceso aparte, bloqueando el import de verdad.
    """
    import subprocess
    import sys
    from pathlib import Path

    codigo = """
import sys

class BloqueaEscpos:
    def find_spec(self, nombre, ruta=None, destino=None):
        if nombre == "escpos" or nombre.startswith("escpos."):
            raise ImportError("escpos bloqueado a proposito por la prueba")
        return None

sys.meta_path.insert(0, BloqueaEscpos())
import app.comanda as c
print("HAY_ESCPOS", c.HAY_ESCPOS)
print("DUMMY", c.Dummy)
print("MENSAJE", "python-escpos" in c.FALTA_LA_BIBLIOTECA)
"""
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True,
                       cwd=str(Path(__file__).resolve().parent.parent), timeout=120)
    assert r.returncode == 0, f"el módulo no se importa sin la biblioteca:\n{r.stderr}"
    assert "HAY_ESCPOS False" in r.stdout, r.stdout
    assert "DUMMY None" in r.stdout and "MENSAJE True" in r.stdout


def test_una_estacion_creada_en_caliente_puede_tener_impresora(cliente, encargado):
    """Antes no podía tener NUNCA: la migración solo sembró el ajuste de las secciones que existían
    al instalar, y `PUT /api/ajustes/{clave}` contesta 404 si la clave no existe."""
    clave = "pruebaimpr"
    _db().q("DELETE FROM ajustes WHERE clave=%s", (f"impresora_{clave}",))
    _db().q("DELETE FROM estaciones WHERE clave=%s", (clave,))
    try:
        r = cliente.post("/api/estaciones", headers=encargado,
                         json={"clave": clave, "nombre": "Prueba", "icono": "🖨", "orden": 99})
        assert r.status_code == 201, r.text
        # El ajuste existe y se puede poner, que es lo único que hacía falta.
        assert cliente.put(f"/api/ajustes/impresora_{clave}", headers=encargado,
                           json={"valor": "192.168.1.77"}).status_code == 200
        d = cliente.get("/api/impresion", headers=encargado).json()
        nueva = next(e for e in d["estaciones"] if e["clave"] == clave)
        assert nueva["destino"] == "192.168.1.77"
    finally:
        _db().q("DELETE FROM ajustes WHERE clave=%s", (f"impresora_{clave}",))
        _db().q("DELETE FROM estaciones WHERE clave=%s", (clave,))
