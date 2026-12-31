-- Registro de auditoría: qué se tocó, quién lo tocó y qué valor tenía antes.
--
-- Hasta aquí solo se guardaban los intentos de ENTRADA (24_intentos_login.sql): se sabía quién
-- había abierto sesión, y nada de lo que hacía después. Las operaciones que quitan dinero de la
-- cuenta —anular una línea que ya estaba en cocina, tirar un pedido entero, deshacer un cobro,
-- borrar un movimiento del cajón— no dejaban rastro ninguno. En un bar eso es el agujero clásico:
-- se sirve, se cobra en mano y se anula la línea.
--
-- Lo que se apunta y por qué está cada columna:
--
--  · `empleado_id` es quien lo hizo, sacado de la SESIÓN y no de lo que mande el navegador. Va sin
--    clave ajena, igual que `empleado_intentos`: la mejora 4 apunta aquí los bloqueos de acceso, y
--    en un bloqueo el número de empleado es «el que se dijo», que puede no existir. Una clave ajena
--    haría fallar justo el apunte que más interesa.
--  · `accion` es el verbo (`linea_anulada`, `precio_cambiado`, …) y `objeto`/`objeto_id` la cosa
--    tocada. Separar verbo y objeto es lo que permite filtrar «todas las anulaciones del jueves»
--    sin leer texto libre.
--  · `antes` y `despues` son el valor de lo que cambió, en texto corto y legible. No se guarda la
--    fila entera: una auditoría que nadie lee no sirve, y un volcado JSON de 2 KB por apunte no lo
--    lee nadie. Lo que importa es «12,50 € → 0 €».
--  · `ip` es desde dónde se hizo. Con el TPV abierto a internet, «lo anuló Laura» y «lo anuló
--    alguien con el token de Laura desde una IP de fuera» son dos sucesos muy distintos.
--
-- **Nadie puede borrar sus propias entradas**, y de hecho nadie puede borrar ninguna: no hay ruta
-- en la aplicación que borre de esta tabla, y además los dos disparadores de abajo rechazan
-- cualquier DELETE o UPDATE aunque se intente desde el cliente de MariaDB con el usuario de la
-- aplicación. Un registro de auditoría que el auditado puede editar no es un registro.
--
-- Lo que esto NO cubre, dicho antes de que alguien lo suponga: **descuentos e invitaciones**. No
-- se apuntan porque no existen todavía en el TPV —no hay ni campo ni ruta para rebajar el precio de
-- una línea ni para invitar a una mesa— y auditar una operación inexistente sería dejar código
-- muerto. Cuando se construyan, el apunte entra en el mismo sitio donde se escriba el precio.
-- Queda escrito en `docs/PENDIENTES.md`.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS auditoria (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  cuando      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  empleado_id INT          NULL,
  accion      VARCHAR(40)  NOT NULL,
  objeto      VARCHAR(40)  NOT NULL,
  objeto_id   INT          NULL,
  antes       VARCHAR(255) NULL,
  despues     VARCHAR(255) NULL,
  detalle     VARCHAR(255) NULL,
  ip          VARCHAR(45)  NULL,
  KEY ix_cuando (cuando),
  KEY ix_empleado (empleado_id, cuando),
  KEY ix_accion (accion, cuando)
) ENGINE=InnoDB;

-- Solo se añade. El cuerpo es una sola sentencia a propósito, para que el fichero siga
-- aplicándose con `mariadb < 30_auditoria.sql` sin tener que cambiar el delimitador.
DROP TRIGGER IF EXISTS auditoria_no_se_borra;
CREATE TRIGGER auditoria_no_se_borra BEFORE DELETE ON auditoria FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El registro de auditoria no se borra';

DROP TRIGGER IF EXISTS auditoria_no_se_cambia;
CREATE TRIGGER auditoria_no_se_cambia BEFORE UPDATE ON auditoria FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El registro de auditoria no se modifica';
