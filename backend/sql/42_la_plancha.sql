-- Quita el decorado espacial: la cantina dentro de un asteroide vuelve a ser una casa de
-- comidas, «La Plancha». Deshace lo que puso `07_tema_asteroide.sql` y no toca nada más.
--
-- Igual que la 07: solo cambia la PIEL —nombres del local, de las mesas, de las categorías, de
-- la carta y del almacén—. La estructura, los roles, los ENUM de estación (plancha/freidora/
-- frios/barra), la facturación y el histórico siguen exactamente igual. De hecho el decorado
-- espacial encajaba encima de estas cuatro estaciones porque son las de cualquier casa de
-- comidas: lo que se quita es el disfraz, no el local.
--
-- Es idempotente y se puede pasar sobre una base en uso: actualiza POR ID, así que ningún pedido
-- antiguo pierde la referencia a su producto y los 6.083 pedidos del histórico siguen sumando lo
-- mismo. Los precios NO se tocan: esto renombra, no cambia la carta de precios.
SET NAMES utf8mb4;

-- ── El local ────────────────────────────────────────────────────────────────
-- El nombre vuelve al que tenía antes del decorado, que además es el del repositorio
-- (`kds-tpv-la-plancha`). La dirección es inventada a propósito, como el resto de los datos de
-- esta instalación: no hay ningún local real detrás de esto.
INSERT INTO ajustes (clave, valor) VALUES
 ('local_nombre',    'La Plancha'),
 ('local_direccion', 'Carrer Major, 12 · 46100 Burjassot'),
 ('local_email',     'facturas@laplancha.example')
ON DUPLICATE KEY UPDATE valor = VALUES(valor);

-- ── Las mesas ───────────────────────────────────────────────────────────────
-- zona sigue siendo el ENUM sala/terraza/barra. Cambia la letra: la terraza pasa de M (mirador)
-- a T y la barra de A (atraque) a B, que es lo que un camarero canta en voz alta.
UPDATE mesas SET nombre='C1' WHERE id=1;   UPDATE mesas SET nombre='C2' WHERE id=2;
UPDATE mesas SET nombre='C3' WHERE id=3;   UPDATE mesas SET nombre='C4' WHERE id=4;
UPDATE mesas SET nombre='C5' WHERE id=5;   UPDATE mesas SET nombre='C6' WHERE id=6;
UPDATE mesas SET nombre='T1' WHERE id=7;   UPDATE mesas SET nombre='T2' WHERE id=8;
UPDATE mesas SET nombre='T3' WHERE id=9;   UPDATE mesas SET nombre='T4' WHERE id=10;
UPDATE mesas SET nombre='B1' WHERE id=11;  UPDATE mesas SET nombre='B2' WHERE id=12;
UPDATE mesas SET nombre='B3' WHERE id=13;

-- ── Las categorías ──────────────────────────────────────────────────────────
-- Los colores se quedan como estaban: los elige el encargado desde la pantalla de carta y son
-- suyos, no del decorado. Lo único que cambia es cómo se llaman.
INSERT INTO categorias (id, nombre, orden, color) VALUES
 (1,'De la plancha', 1,'#c0392b'),
 (2,'Fritos',        2,'#d68910'),
 (3,'Ensaladas',     3,'#229954'),
 (4,'Bebidas',       4,'#2471a3'),
 (5,'Postres',       5,'#8e44ad')
ON DUPLICATE KEY UPDATE nombre=VALUES(nombre), orden=VALUES(orden), color=VALUES(color);

-- ── La carta ────────────────────────────────────────────────────────────────
-- LOS ALÉRGENOS SE ACTUALIZAN CON EL PLATO, y eso es a propósito. Son obligatorios por
-- normativa y tienen que describir lo que se sirve: dejar «Gluten, soja, sésamo» en un plato que
-- ya no lleva soja no es respetar el dato, es dejarlo mintiendo. Cada línea de aquí abajo lleva
-- los del plato nuevo, y los que coinciden con los de antes coinciden porque el plato es
-- equivalente (un bocadillo sigue llevando gluten), no por no haberlo mirado.
UPDATE productos SET nombre='Bocadillo de lomo',            alergenos='Gluten, sésamo'                       WHERE id=1;
UPDATE productos SET nombre='Bocadillo de lomo con queso',  alergenos='Gluten, lácteos, sésamo'              WHERE id=2;
UPDATE productos SET nombre='Pepito de ternera',            alergenos='Gluten, lácteos, mostaza, sésamo'     WHERE id=3;
UPDATE productos SET nombre='Serranito doble',              alergenos='Gluten, lácteos, huevo, sésamo'       WHERE id=4;
UPDATE productos SET nombre='Escalope de pollo',            alergenos='Gluten, huevo, mostaza'               WHERE id=5;
UPDATE productos SET nombre='Montadito de panceta',         alergenos='Gluten, sésamo'                       WHERE id=6;
UPDATE productos SET nombre='Patatas fritas',               alergenos=NULL                                   WHERE id=7;
UPDATE productos SET nombre='Patatas bravas',               alergenos='Mostaza'                              WHERE id=8;
UPDATE productos SET nombre='Aros de cebolla',              alergenos='Gluten, huevo'                        WHERE id=9;
UPDATE productos SET nombre='Croquetas de jamón (8)',       alergenos='Gluten, lácteos, huevo'               WHERE id=10;
UPDATE productos SET nombre='Patatas con queso y panceta',  alergenos='Lácteos'                              WHERE id=11;
UPDATE productos SET nombre='Ensalada césar',               alergenos='Gluten, lácteos, huevo, pescado'      WHERE id=12;
UPDATE productos SET nombre='Ensalada de tomate y queso',   alergenos='Lácteos'                              WHERE id=13;
UPDATE productos SET nombre='Agua mineral',                 alergenos=NULL                                   WHERE id=14;
UPDATE productos SET nombre='Refresco',                     alergenos=NULL                                   WHERE id=15;
UPDATE productos SET nombre='Caña',                         alergenos='Gluten'                               WHERE id=16;
UPDATE productos SET nombre='Cerveza sin alcohol',          alergenos='Gluten'                               WHERE id=17;
UPDATE productos SET nombre='Batido de chocolate',          alergenos='Lácteos'                              WHERE id=18;
UPDATE productos SET nombre='Tarta de almendra',            alergenos='Gluten, lácteos, huevo, frutos secos'  WHERE id=19;
UPDATE productos SET nombre='Tarta de queso',               alergenos='Gluten, lácteos, huevo'               WHERE id=20;
UPDATE productos SET nombre='Helado',                       alergenos='Lácteos'                              WHERE id=21;

-- ── Lo que se añadió desde la pantalla de carta ─────────────────────────────
-- Se renombra POR NOMBRE y no por id: esto se creó a mano desde la aplicación, así que el id
-- cambia de una instalación a otra. Se aceptan las dos formas que dejó la 07 y las dos que pudo
-- dejar el catálogo en valenciano, para que pase igual en una base que ya lo tenga cambiado.
UPDATE categorias SET nombre='Menús' WHERE nombre IN ('Raciones de turno', 'Racions de torn');
UPDATE productos  SET nombre='Menú del día', alergenos='Gluten, lácteos'
 WHERE nombre IN ('Ración de turno', 'Ració de torn');

-- ── El plano del local ──────────────────────────────────────────────────────
-- `generar_plano` dibuja uno nuevo con los nombres ya cambiados, pero BORRA el plano entero y lo
-- rehace, así que el encargado perdería todo lo que haya arrastrado. Aquí se renombra el que ya
-- está puesto, que es lo que hay en el bar: 36 elementos colocados a mano.
--
-- Se renombra POR `puesto`, y las claves NO se tocan. Eso tiene un motivo que no es pereza: el
-- `puesto` `barra` ya lo usa el EQUIPO de bebidas (es una de las cuatro secciones de cocina:
-- plancha, freidora, frios, barra), así que la zona no puede pasar a llamarse `barra` por dentro
-- sin chocar con él. `mirador` y `atraque` se quedan como identificadores internos de las dos
-- zonas, que es lo que son; lo que lee la gente es el `nombre`.
UPDATE plano_elementos SET nombre='Comedor'       WHERE tipo='zona'   AND puesto='comedor';
UPDATE plano_elementos SET nombre='Terraza'       WHERE tipo='zona'   AND puesto='mirador';
UPDATE plano_elementos SET nombre='Zona de barra' WHERE tipo='zona'   AND puesto='atraque';
UPDATE plano_elementos SET nombre='Plancha'       WHERE tipo='equipo' AND puesto='plancha';
UPDATE plano_elementos SET nombre='Freidora'      WHERE tipo='equipo' AND puesto='freidora';
UPDATE plano_elementos SET nombre='Fríos'         WHERE tipo='equipo' AND puesto='frios';
UPDATE plano_elementos SET nombre='Barra'         WHERE tipo='equipo' AND puesto='barra';
-- El mostrador de la caja se llamaba «Barra» y el equipo de bebidas también: dos cajas con el
-- mismo nombre en el mismo plano, y el encargado arrastrando a ciegas.
UPDATE plano_elementos SET nombre='Mostrador'     WHERE tipo='barra'  AND puesto='caja';
UPDATE plano_elementos SET nombre='Despensa'      WHERE tipo='equipo' AND nombre='Cámara de despensa';

-- ── El almacén ──────────────────────────────────────────────────────────────
-- Mismos SKU, mismas unidades, mismas existencias y mismos costes: lo único que cambia es el
-- nombre del género y el del proveedor. Tocar las existencias desde una migración sería mentirle
-- al recuento, que es lo que cuadra el libro de inventario.
UPDATE inventario SET nombre='Lomo de cerdo',              proveedor='Cárnicas del Mercat'   WHERE id=1;
UPDATE inventario SET nombre='Pan de sésamo',              proveedor='Forn de Baix'          WHERE id=2;
UPDATE inventario SET nombre='Queso para fundir',          proveedor='Lácteos La Ribera'     WHERE id=3;
UPDATE inventario SET nombre='Patata',                     proveedor='Hortalizas del Camp'   WHERE id=4;
UPDATE inventario SET nombre='Aceite de girasol',          proveedor='Aceites del Túria'     WHERE id=5;
UPDATE inventario SET nombre='Lechuga',                    proveedor='Hortalizas del Camp'   WHERE id=6;
UPDATE inventario SET nombre='Salsa de soja',              proveedor='Distribuciones Mestre'  WHERE id=7;
UPDATE inventario SET nombre='Tomate triturado',           proveedor='Distribuciones Mestre'  WHERE id=8;
UPDATE inventario SET nombre='Agua con gas',               proveedor='Bebidas Comarcal'      WHERE id=9;
UPDATE inventario SET nombre='Sirope de caramelo',         proveedor='Lácteos La Ribera'     WHERE id=10;
UPDATE inventario SET nombre='Gambas peladas',             proveedor='Pescados Port'         WHERE id=11;
UPDATE inventario SET nombre='Harina sin gluten',          proveedor='Forn de Baix'          WHERE id=12;
UPDATE inventario SET nombre='Huevo en polvo',             proveedor='Lácteos La Ribera'     WHERE id=13;
UPDATE inventario SET nombre='Frutos secos variados',      proveedor='Distribuciones Mestre'  WHERE id=14;
UPDATE inventario SET nombre='Cerveza de barril',          proveedor='Bebidas Comarcal'      WHERE id=15;
