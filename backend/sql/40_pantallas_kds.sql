-- Identidad de dispositivo para las pantallas de cocina (mejora 17).
--
-- Hasta aquí, una pantalla de cocina era cualquier navegador con una sesión abierta. Eso tiene dos
-- problemas distintos: el obvio —quien consigue un PIN ve las comandas desde su casa si entra en la
-- red— y el que de verdad duele en el día a día: la pantalla de la plancha está atornillada a la
-- pared y alguien tiene que teclear un PIN en ella cada vez que se reinicia, así que acaba con una
-- sesión eterna o con el PIN escrito en un papel pegado al marco.
--
-- Esta tabla le da identidad al APARATO. El secreto se enseña **una sola vez**, al darlo de alta, y
-- se graba en esa pantalla; a partir de ahí entra sin PIN y sin sesión. Mismo patrón que las
-- pantallas de mesa de `21_mesa_qr.sql`, que ya funcionaba: un secreto de 64 hexadecimales, único,
-- con su último latido para saber cuál está muerta y una baja que lo revoca.
--
-- OJO con la diferencia entre las dos tablas de pantallas, que confunde: `kds_pantallas`
-- (09_estaciones.sql) son PERFILES de pantalla —qué secciones de cocina enseña «el pase» o «la
-- plancha»—, no aparatos. Un mismo perfil puede estar en tres monitores. Lo que esta tabla registra
-- son los tres monitores.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS kds_dispositivos (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  nombre      VARCHAR(40)  NOT NULL,          -- «la de la plancha», para saber cuál revocar
  perfil      VARCHAR(20)  NULL,              -- clave de `kds_pantallas`; NULL = el pase entero
  secreto     CHAR(64)     NOT NULL,
  visto_en    DATETIME     NULL,              -- último latido: sin él, no se sabe si sigue viva
  creado_en   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revocado_en DATETIME     NULL,              -- se revoca, no se borra: el alta queda en el historial
  activo      BOOLEAN      NOT NULL DEFAULT TRUE,
  UNIQUE KEY uq_secreto (secreto),
  KEY ix_activo (activo)
) ENGINE=InnoDB;

-- El interruptor. **Apagado de fábrica**, y conviene entender por qué: encendido, una pantalla sin
-- testigo deja de ver comandas, así que encenderlo antes de haber dado de alta los monitores deja la
-- cocina a ciegas en mitad de un servicio. El orden es: dar de alta las pantallas, grabarles el
-- testigo, comprobar que ven las comandas, y entonces encenderlo. Mientras está apagado, el testigo
-- ya FUNCIONA —una pantalla con testigo entra sin PIN— y lo único que no hace es ser obligatorio.
INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('kds_exige_testigo', 'no');
