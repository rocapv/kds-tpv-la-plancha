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
-- escritas aquí: viven en la tabla `estaciones` desde `09_estaciones.sql`, así que una sección nueva
-- solo necesita su ajuste, no una migración.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('impresion_activa', 'no'),   -- interruptor general; de fábrica, apagado
 ('impresion_ancho',  '42');   -- caracteres por línea: 42 son 80 mm, 32 son 58 mm

-- Una por cada estación que haya en la carta, todas vacías. Se crean desde la propia tabla de
-- estaciones para que no haya que repetir aquí la lista y para que no falte ninguna.
INSERT IGNORE INTO ajustes (clave, valor)
SELECT CONCAT('impresora_', e.clave), '' FROM estaciones e;
