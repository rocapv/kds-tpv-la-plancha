-- Versión del esquema en la propia base (mejora 19).
--
-- Hasta aquí la cuenta la llevaba `deploy/raspa/migrar.sh` en una tabla `migraciones` con una sola
-- columna útil: el nombre del fichero. Funcionaba, y lleva meses funcionando, pero le faltaba lo que
-- más falta ha hecho en este proyecto: **saber si un fichero ya aplicado ha cambiado desde
-- entonces**. Dos veces en un mismo día se editó una migración ya commiteada; las dos veces resultó
-- inocuo porque no estaba aplicada, pero eso hubo que ir a comprobarlo a mano contra la máquina. Con
-- la huella del contenido, esa pregunta la contesta la base.
--
-- `esquema_version` sustituye a `migraciones` sin perderla: si existe, sus filas se importan con la
-- huella a NULL, que significa exactamente «aplicada antes de que hubiera huellas» y no «sin
-- comprobar». La tabla vieja se deja estar: no estorba, y borrarla sería perder el único registro de
-- cuándo se aplicó cada cosa en el local que está en marcha.
--
-- Lo que NO se arregla aquí, porque no se puede: el **número 11 está duplicado** —`11_carta_completa`
-- y `11_cliente`, las dos aplicadas el 22/09/2026— así que la serie nace sucia. Por eso la clave es
-- el NOMBRE DEL FICHERO y no el número, y el orden se saca del nombre completo: dos ficheros con el
-- mismo número conviven sin renumerar nada de lo ya aplicado, que es lo único que se puede hacer sin
-- mentir sobre el pasado.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS esquema_version (
  fichero     VARCHAR(120) NOT NULL PRIMARY KEY,
  huella      CHAR(64)     NULL,            -- SHA-256 del contenido; NULL = aplicada antes de esto
  aplicada_en DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ms          INT          NULL,            -- lo que tardó, para saber cuál es la lenta
  notas       VARCHAR(200) NULL
) ENGINE=InnoDB;

-- Importa lo que ya hubiera apuntado la tabla vieja, si existe.
--
-- Se hace con sentencia preparada y NO con un procedimiento, aunque un `IF EXISTS ... THEN` dentro
-- de un `CREATE PROCEDURE` se lea mucho mejor. El motivo es tonto y real: estos ficheros los aplica
-- el cliente de consola de MariaDB, que parte el texto por el punto y coma, así que un cuerpo con
-- `BEGIN ... END;` dentro se parte por la mitad y falla. Lo mismo que ya se sorteó en
-- `30_auditoria.sql` con sus disparadores de una sola sentencia. Aquí cada línea es una sentencia
-- entera y el fichero se aplica sin `DELIMITER`.
SET @hay_tabla_vieja := (SELECT COUNT(*) FROM information_schema.tables
                          WHERE table_schema = DATABASE() AND table_name = 'migraciones');
SET @importa := IF(@hay_tabla_vieja > 0,
  'INSERT IGNORE INTO esquema_version (fichero, huella, aplicada_en, notas)
     SELECT fichero, NULL, aplicada, ''importada de la tabla migraciones'' FROM migraciones',
  'DO 0');
PREPARE importar FROM @importa;
EXECUTE importar;
DEALLOCATE PREPARE importar;
