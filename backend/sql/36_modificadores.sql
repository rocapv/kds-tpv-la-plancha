-- Modificadores y variantes: «sin cebolla», «poco hecho», «con patatas +1,50».
--
-- La palabra no aparecía en todo el código, y es lo primero que pide cualquier bar: la hamburguesa
-- no es un producto, son nueve. Hasta ahora eso se apañaba con la nota de la línea, que es texto
-- libre: no suma al precio, no se puede obligar a elegir el punto de la carne y la cocina lee lo que
-- haya escrito quien tomó la comanda.
--
-- ── Tres tablas y por qué ─────────────────────────────────────────────────────────────────────
--
-- `modificador_grupos` es la pregunta («Punto de la carne») con su mínimo y su máximo. El mínimo es
-- lo que convierte una variante en obligatoria: con `minimo=1` no se puede mandar la hamburguesa a
-- cocina sin decir el punto, que es justo lo que hoy se olvida y acaba en una comanda devuelta. El
-- máximo permite «hasta tres extras» sin inventar tres preguntas.
--
-- `modificadores` son las respuestas, cada una con su precio en céntimos. Puede ser 0 («sin
-- cebolla» no cuesta nada) y puede ser **negativo** («sin queso, −0,50»), que es como se hace un
-- menú infantil sin duplicar la carta.
--
-- `linea_modificadores` es lo elegido en una línea concreta, **con el nombre y el precio
-- congelados**, igual que `lineas_pedido.precio_cent` congela el del producto. El enlace al
-- modificador de la carta es flojo (`ON DELETE SET NULL`): si mañana se quita «con bacon» de la
-- carta, la comanda de hace un mes tiene que seguir diciendo que llevaba bacon y lo que costó.
--
-- ── La decisión que sostiene todo lo demás ────────────────────────────────────────────────────
--
-- **`lineas_pedido.precio_cent` sigue siendo el precio unitario, y ahora incluye los
-- modificadores.** No se añade una columna de «extras» ni se suman aparte. El motivo es que el
-- total del pedido se calcula en seis sitios distintos —`v_totales_pedido`, `pedido_completo`,
-- `cuenta.py`, la factura, el arqueo, el informe— y todos hacen `cantidad * precio_cent`. Si los
-- modificadores sumaran por su lado, habría que acordarse de añadirlos en los seis, y el día que
-- alguien añada el séptimo se cobrará de menos sin que nadie se entere.
--
-- Con el precio ya dentro, no hay nada que recordar: `linea_modificadores` existe para PODER
-- IMPRIMIR el detalle y para saber qué se eligió, no para calcular. Todo en céntimos enteros, así
-- que no hay redondeo que cuadrar: el único de la casa sigue siendo la base del IVA en la factura.
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS modificador_grupos (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  producto_id INT          NOT NULL,
  nombre      VARCHAR(40)  NOT NULL,
  -- Cuántas respuestas hay que dar. minimo=0 → opcional; minimo=1 → obligatorio.
  minimo      TINYINT UNSIGNED NOT NULL DEFAULT 0,
  maximo      TINYINT UNSIGNED NOT NULL DEFAULT 1,
  orden       TINYINT UNSIGNED NOT NULL DEFAULT 0,
  activo      BOOLEAN      NOT NULL DEFAULT 1,
  FOREIGN KEY (producto_id) REFERENCES productos(id) ON DELETE CASCADE,
  KEY ix_producto (producto_id, orden),
  CONSTRAINT ck_grupo_tope CHECK (maximo >= minimo AND maximo >= 1)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS modificadores (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  grupo_id    INT          NOT NULL,
  nombre      VARCHAR(40)  NOT NULL,
  -- En céntimos, y con signo: 0 para «sin cebolla», negativo para «sin queso, −0,50».
  precio_cent INT          NOT NULL DEFAULT 0,
  orden       TINYINT UNSIGNED NOT NULL DEFAULT 0,
  activo      BOOLEAN      NOT NULL DEFAULT 1,
  FOREIGN KEY (grupo_id) REFERENCES modificador_grupos(id) ON DELETE CASCADE,
  KEY ix_grupo (grupo_id, orden)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS linea_modificadores (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  linea_id       INT          NOT NULL,
  -- Flojo a propósito: el modificador se puede dar de baja de la carta y la comanda vieja tiene
  -- que seguir contando lo que llevaba.
  modificador_id INT          NULL,
  grupo          VARCHAR(40)  NOT NULL,   -- congelado
  nombre         VARCHAR(40)  NOT NULL,   -- congelado
  precio_cent    INT          NOT NULL,   -- congelado
  FOREIGN KEY (linea_id) REFERENCES lineas_pedido(id) ON DELETE CASCADE,
  FOREIGN KEY (modificador_id) REFERENCES modificadores(id) ON DELETE SET NULL,
  KEY ix_linea (linea_id)
) ENGINE=InnoDB;

-- Un ejemplo de verdad en la carta de la casa, para que la pantalla tenga qué enseñar y la demo se
-- pueda ver: el punto de la carne de las hamburguesas y sus extras.
--
-- Se engancha a la **categoría 1 por su identificador**, y eso necesita explicación. Por el nombre
-- del producto no vale: en la semilla son «Clásica» o «Cheeseburger», y el tema de la casa
-- (`07_tema_asteroide.sql`) los renombra a «Roca Madre» o «Fundido de Ceres». Por el nombre de la
-- categoría tampoco: ese mismo tema cambia «Hamburguesas» por «Placas calientes». Lo único que no
-- se mueve de una carta a otra es el identificador, que es el de las placas calientes desde la
-- primera semilla. Si esa categoría no existe, no se siembra nada.
--
-- **El punto de la carne va con `minimo = 0` y no con 1, aunque en un bar sea obligatorio**, y el
-- motivo no es comodidad: el cliente pide desde su móvil por `POST /api/publico/visita/pedido`, y
-- esa ruta todavía no sabe preguntar por los modificadores (la mejora 5 pone la elección en el
-- TPV). Con `minimo = 1`, la hamburguesa quedaría o bien imposible de pedir desde la mesa, o bien
-- pedible saltándose la regla, y las dos cosas son peores que no exigirlo todavía. El día que la
-- app del cliente pregunte, esto pasa a 1 con un UPDATE de una línea. Queda en `PENDIENTES.md`.
INSERT INTO modificador_grupos (producto_id, nombre, minimo, maximo, orden)
SELECT p.id, 'Punto de la carne', 0, 1, 0
  FROM productos p
 WHERE p.categoria_id = 1
   AND NOT EXISTS (SELECT 1 FROM modificador_grupos g
                    WHERE g.producto_id = p.id AND g.nombre = 'Punto de la carne');

INSERT INTO modificadores (grupo_id, nombre, precio_cent, orden)
SELECT g.id, v.nombre, 0, v.orden FROM modificador_grupos g
  JOIN (SELECT 'Poco hecha' AS nombre, 0 AS orden
        UNION ALL SELECT 'Al punto', 1
        UNION ALL SELECT 'Muy hecha', 2) v
 WHERE g.nombre = 'Punto de la carne'
   AND NOT EXISTS (SELECT 1 FROM modificadores m WHERE m.grupo_id = g.id AND m.nombre = v.nombre);

INSERT INTO modificador_grupos (producto_id, nombre, minimo, maximo, orden)
SELECT p.id, 'Extras', 0, 3, 1
  FROM productos p
 WHERE p.categoria_id = 1
   AND NOT EXISTS (SELECT 1 FROM modificador_grupos g
                    WHERE g.producto_id = p.id AND g.nombre = 'Extras');

INSERT INTO modificadores (grupo_id, nombre, precio_cent, orden)
SELECT g.id, v.nombre, v.precio, v.orden FROM modificador_grupos g
  JOIN (SELECT 'Extra de queso' AS nombre, 100 AS precio, 0 AS orden
        UNION ALL SELECT 'Bacon', 150, 1
        UNION ALL SELECT 'Sin cebolla', 0, 2
        UNION ALL SELECT 'Sin queso', -50, 3) v
 WHERE g.nombre = 'Extras'
   AND NOT EXISTS (SELECT 1 FROM modificadores m WHERE m.grupo_id = g.id AND m.nombre = v.nombre);
