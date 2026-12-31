-- Comanda impresa por estación, en ESC/POS (mejora 6).
--
-- «Todo en pantalla, sin impresora» era y sigue siendo una decisión consciente del proyecto, así
-- que esto **viene apagado de fábrica**: `impresion_activa = 'no'`. Lo que cambia es que ya se
-- puede encender en el local que lo pida, que es la mitad de los bares. La plancha quiere su papel
-- aunque tenga pantalla, porque el papel se clava en la barra de pinchos y no se apaga cuando se va
-- la luz.
--
-- `impresora_<estación>` dice a dónde va el papel de cada sección, y hay una por estación porque es
-- justo el sentido de la mejora: la comanda de la plancha no tiene por qué salir en la freidora. El
-- valor admite tres formas y se distinguen solas (ver `app/comanda.py`):
--
--     192.168.1.50          red, puerto 9100 (el de todas las impresoras de tique)
--     192.168.1.50:9101     red, con puerto
--     /var/tmp/plancha.bin  a fichero, que es como se prueba y como se guarda una copia
--
-- Vacío = esa estación no imprime, que es como quedan todas al instalar. Las estaciones no están
-- escritas aquí: viven en la tabla `estaciones` desde `09_estaciones.sql`, y el INSERT de abajo
-- siembra un ajuste por cada una de las que haya al aplicar esto. Una sección creada DESPUÉS, desde
-- `POST /api/estaciones`, se siembra el suyo en ese mismo endpoint: este fichero no se entera de
-- ella, y sin el ajuste no habría forma de ponerle impresora, porque `PUT /api/ajustes/{clave}`
-- contesta 404 cuando la clave no existe. (El comentario anterior decía que bastaba con esto, y
-- era falso: la sección nueva se quedaba sin poder imprimir para siempre.)
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('impresion_activa', 'no'),   -- interruptor general; de fábrica, apagado
 ('impresion_ancho',  '42');   -- caracteres por línea: 42 son 80 mm, 32 son 58 mm

-- NO se añaden aquí los ajustes de la impresión a fichero (`impresion_carpeta`, `impresion_tope_kb`)
-- y hay dos motivos, los dos aprendidos a base de error:
--
--  1. **Este fichero ya está aplicado en los locales que hay en marcha.** `deploy/raspa/migrar.sh`
--     lleva la cuenta por nombre de fichero en la tabla `migraciones`: lo que ya está apuntado no
--     se vuelve a ejecutar nunca. Editar una migración vieja para añadirle una clave significa que
--     esa clave NO EXISTIRÁ en ninguna máquina que ya la tenga puesta, y como `PUT /api/ajustes`
--     contesta 404 cuando la clave no existe, nadie puede crearla desde la pantalla. Las pruebas no
--     lo cazan: `conftest.py` levanta la base aplicando todos los `.sql` sobre una base vacía, así
--     que editar una migración vieja sale siempre en verde. Vale para todo lo que se toque aquí.
--  2. Y además esas dos no son ajustes: son **guardas de seguridad** contra lo que puede hacer
--     quien edita los ajustes. Una guarda que vive en la misma tabla que vigila no guarda nada:
--     basta poner la carpeta a `/` para que el destino vuelva a estar libre. Viven en el entorno
--     del servicio (`KDS_IMPRESION_CARPETA`, `KDS_IMPRESION_TOPE_KB`, en `deploy/entorno.sh`), que
--     es lo que la pantalla de ajustes no alcanza.

-- Una por cada estación que haya en la carta, todas vacías. Se crean desde la propia tabla de
-- estaciones para que no haya que repetir aquí la lista y para que no falte ninguna.
INSERT IGNORE INTO ajustes (clave, valor)
SELECT CONCAT('impresora_', e.clave), '' FROM estaciones e;
