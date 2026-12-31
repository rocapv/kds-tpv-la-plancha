-- Anclaje de la cadena de huellas de las facturas (arreglo de la mejora 1).
--
-- ── 1 · El principio y el final de la cadena, fuera de las filas ─────────────────────────────
-- `29_huella_facturas.sql` dejaba la cadena contada solo con lo que hubiera en la tabla, y eso
-- tiene un agujero que no se ve: si alguien **vacía todos los sellos**, no queda cadena que
-- comprobar y la verificación decía «ok». Lo mismo con la última factura de la serie: borrarla no
-- rompe ningún eslabón, porque no hay nadie detrás que la eche en falta.
--
-- Se arregla guardando los dos extremos donde las filas no los puedan contradecir: cuál fue la
-- primera factura sellada y cuál es la última huella emitida. Lo escribe `facturacion.emitir()` en
-- la misma transacción que la factura, así que no pueden separarse.
--
-- ── 2 · El candado del eslabón ───────────────────────────────────────────────────────────────
-- El eslabón se tomaba con `SELECT … ORDER BY id DESC … FOR UPDATE` después del `MAX(numero)+1`, y
-- ese `MAX` solo serializa **dentro del mismo ejercicio**. En el cambio de año, dos facturas (una
-- de 2026 y otra de 2027) no se ven entre sí y pueden colgar del mismo eslabón. La fila
-- `cadena_candado` es un sitio común sobre el que tomar el candado antes de nada: a la serie se
-- entra de uno en uno, sea cual sea el ejercicio.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS cadena_candado (
  id   TINYINT    NOT NULL PRIMARY KEY,
  para VARCHAR(40) NOT NULL
) ENGINE=InnoDB;

INSERT IGNORE INTO cadena_candado (id, para) VALUES (1, 'serie de facturas');

INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('cadena_primera', ''),   -- A<ejercicio>/<numero> de la primera factura sellada
 ('cadena_ultima',  '');   -- huella de la última factura emitida

-- Los dos extremos de una instalación que ya facturaba con la cadena puesta (aplicó la 29 antes que
-- esta): se rellenan desde lo que haya, para que el eslabón no vuelva a empezar de cero y la
-- primera factura sellada siga siendo la que fue.
UPDATE ajustes SET valor = COALESCE(
    (SELECT huella FROM facturas WHERE huella IS NOT NULL ORDER BY id DESC LIMIT 1), '')
  WHERE clave = 'cadena_ultima' AND valor = '';
UPDATE ajustes SET valor = COALESCE(
    (SELECT CONCAT(serie, ejercicio, '/', LPAD(numero, 5, '0')) FROM facturas
      WHERE huella IS NOT NULL ORDER BY id LIMIT 1), '')
  WHERE clave = 'cadena_primera' AND valor = '';

-- El índice que sobra: `ix_huella (id, huella)` empezaba por la clave primaria, así que no añadía
-- nada que InnoDB no tuviera ya, y la consulta de la cadena no lo usaba. Se quita aquí para las
-- instalaciones que ya lo tengan; de `29_huella_facturas.sql` se ha quitado para las nuevas.
ALTER TABLE facturas DROP INDEX IF EXISTS ix_huella;
