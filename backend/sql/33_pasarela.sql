-- Pasarela de cobro con tarjeta: el adaptador, **apagado**.
--
-- Hasta aquí el método «app» de `26_pago_app.sql` era un simulacro declarado: el valor decía de
-- dónde salió la orden de pago, no que hubiera dinero en ninguna cuenta. Esto es el paso siguiente
-- y solo ese: dejar montado todo lo que hace falta para enchufar una pasarela de verdad —los
-- estados del cobro, el enganche con la caja y el cuadre— **sin dar de alta ningún comercio**. No
-- hay proveedor, no hay credenciales, no se llama a ninguna dirección y el interruptor viene a
-- «no». Lo único que queda por hacer el día que se contrate es escribir el adaptador del proveedor
-- y rellenar los ajustes.
--
-- ── Por qué un método de pago propio y no «tarjeta» ──
--
-- Por el mismo motivo que «app» tiene el suyo. Un cobro con el datáfono de la barra deja un
-- justificante en el datáfono contra el que cuadrar al cerrar; uno que pasa por la pasarela deja el
-- justificante **en la pasarela**, que es otro sitio y otro extracto. Meterlos en el mismo montón
-- obliga al encargado a cuadrar a ciegas una parte de la caja. Con su propio nombre, `por_metodo`
-- del cierre Z los separa solo, sin tocar ni una línea del informe.
--
-- Y tampoco se añade a la lista de métodos que aceptan las rutas del personal: «pasarela» solo lo
-- escribe `app/pasarela.py` cuando la pasarela ha dicho que sí. Un camarero no puede marcar un
-- cobro como autorizado por una pasarela, porque él no es la pasarela.
--
-- ── Por qué la clave de firma NO está aquí ──
--
-- Las credenciales del comercio se parten en dos a propósito:
--
--   · lo que no es secreto —número de comercio, terminal, entorno, dirección— va a `ajustes`, que
--     es donde el encargado puede verlo y cambiarlo;
--   · la **clave de firma** no, porque `GET /api/ajustes` devuelve la tabla entera a cualquiera que
--     tenga sesión abierta, pantalla de cocina incluida, y `factura_completa()` la mete dentro del
--     documento de la factura. Un secreto en esta tabla es un secreto repartido por todas las
--     pantallas del local.
--
-- La clave se lee de la variable de entorno `KDS_PASARELA_CLAVE`, que vive en el fichero de la
-- unidad de systemd y no sale por ninguna ruta. Está vacía, y mientras lo esté la pasarela se
-- niega a funcionar aunque se encienda el interruptor.
SET NAMES utf8mb4;

-- ── El cobro en la pasarela ────────────────────────────────────────────────
-- Un cobro no es un pago: es el intento. Nace «iniciado», acaba «autorizado» o «rechazado», y un
-- autorizado puede acabar «devuelto». Solo el autorizado crea una fila en `pagos`, y por eso el
-- enganche con la caja está aquí y no al revés: la caja no sabe nada de pasarelas.
CREATE TABLE IF NOT EXISTS cobros_pasarela (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  -- La referencia que viaja a la pasarela. Se inventa aquí, es única y es lo que permite preguntar
  -- «¿qué pasó con este cobro?» sin depender de que el proveedor conteste.
  referencia    CHAR(32) NOT NULL,
  proveedor     VARCHAR(30) NOT NULL,
  entorno       ENUM('pruebas','produccion') NOT NULL DEFAULT 'pruebas',
  pedido_id     INT NOT NULL,
  -- La fila de `pagos` que nació de este cobro, cuando lo autorizan.
  --
  -- `ON DELETE SET NULL` y no `RESTRICT`: deshacer un cobro de caja (`DELETE /api/pedidos/{id}/
  -- pagos/{pago}`) es una operación que ya existe y no se puede romper desde aquí. Lo que no puede
  -- pasar es que el borrado se lleve el rastro por delante: el cobro se queda «autorizado» con el
  -- pago a NULL y el cuadre lo canta como «la pasarela cobró y en la caja no está apuntado», que es
  -- exactamente lo que ha ocurrido.
  pago_id       INT NULL,
  importe_cent  INT NOT NULL,
  moneda        CHAR(3) NOT NULL DEFAULT 'EUR',
  estado        ENUM('iniciado','autorizado','rechazado','devuelto') NOT NULL DEFAULT 'iniciado',
  motivo        VARCHAR(120) NULL,          -- por qué se rechazó, o por qué se devolvió
  autorizacion  VARCHAR(40)  NULL,          -- el código que devuelve la pasarela
  referencia_externa VARCHAR(64) NULL,      -- el identificador que usa el proveedor
  iniciado_en   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  resuelto_en   DATETIME NULL,
  devuelto_en   DATETIME NULL,
  UNIQUE KEY uq_referencia (referencia),
  -- Un pago nace de un cobro y de uno solo. MariaDB no compara NULLs entre sí, así que los cobros
  -- sin pago (iniciados y rechazados) caben todos.
  UNIQUE KEY uq_pago (pago_id),
  KEY ix_pedido (pedido_id),
  KEY ix_dia (iniciado_en, estado),
  FOREIGN KEY (pedido_id) REFERENCES pedidos(id),
  FOREIGN KEY (pago_id)   REFERENCES pagos(id) ON DELETE SET NULL
) ENGINE=InnoDB;

-- ── El rastro de los cambios de estado ──────────────────────────────────────
-- La tabla de arriba dice en qué estado está el cobro **ahora**; esta dice por dónde pasó. Sin ella,
-- un cobro rechazado y otro devuelto se distinguen, pero no se sabe cuándo ni con qué respuesta
-- llegó cada cosa, que es lo único que sirve cuando el extracto de la pasarela no cuadra con la
-- caja tres semanas después.
CREATE TABLE IF NOT EXISTS cobros_pasarela_eventos (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  cobro_id   INT NOT NULL,
  estado     ENUM('iniciado','autorizado','rechazado','devuelto') NOT NULL,
  motivo     VARCHAR(120) NULL,
  detalle    VARCHAR(200) NULL,
  creado_en  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (cobro_id) REFERENCES cobros_pasarela(id) ON DELETE CASCADE,
  KEY ix_cobro (cobro_id, id)
) ENGINE=InnoDB;

-- ── El método de pago ───────────────────────────────────────────────────────
ALTER TABLE pagos
  MODIFY metodo ENUM('efectivo','tarjeta','bizum','app','pasarela') NOT NULL;

-- ── Los ajustes, creados y vacíos ───────────────────────────────────────────
-- Vacíos de verdad, no con un valor de ejemplo: un número de comercio inventado que alguien deje
-- puesto es peor que ninguno, porque la pasarela diría que está configurada.
--
-- `pasarela_activa` a «no» es el interruptor general. Mientras esté así, todas las rutas del módulo
-- contestan 409 y explican que está apagada; ni siquiera se construye el adaptador.
--
-- `pasarela_proveedor` vacío significa que no hay ninguno dado de alta. El único adaptador que trae
-- el proyecto es «pruebas», que simula autorización y rechazo sin tocar la red; Redsys o cualquier
-- otro proveedor real no están, y meterlos no es trabajo de esquema sino de contrato.
INSERT IGNORE INTO ajustes (clave, valor) VALUES
 ('pasarela_activa',    'no'),
 ('pasarela_proveedor', ''),
 ('pasarela_entorno',   'pruebas'),
 ('pasarela_comercio',  ''),
 ('pasarela_terminal',  ''),
 ('pasarela_url',       ''),
 -- Minutos que se le dan a un cobro iniciado antes de considerarlo abandonado en el cuadre. No es
 -- un plazo que se le imponga al cliente: es cuándo el encargado quiere verlo en la lista.
 ('pasarela_espera_min', '30');
