-- Ampliación: umbrales del panel del parque (mejora 13).
--
-- El panel (`/api/parque`) no guarda nada: mira la versión, las copias, la caja y el disco y
-- contesta. Lo único que necesita de la base de datos son los tres números a partir de los
-- cuales algo deja de ser normal y pasa a ser un aviso.
--
-- Están en `ajustes` y no en el código por lo de siempre: dieciocho bares no se parecen. El de
-- menú diario cierra caja todos los días y hace copia cada noche; el que abre jueves, viernes y
-- sábado estaría tres días en rojo sin que pase nada malo. Cambiar el umbral de ese local es
-- tocar una fila, no desplegar.
--
-- Aplicable sobre una base de datos en uso: no crea tablas ni cambia ninguna.
SET NAMES utf8mb4;

INSERT IGNORE INTO ajustes (clave, valor) VALUES
  -- Horas desde la última copia completa. 48 y no 24: la completa es semanal y entre medias van
  -- los incrementales, pero más de dos días sin ninguna copia nueva ya es raro.
  ('parque_copia_max_horas', '48'),
  -- Mínimo de disco libre, en por ciento. Por debajo de 3 el aviso pasa a rojo: con el disco
  -- lleno MariaDB deja de escribir y el bar se queda sin poder cobrar.
  ('parque_disco_min_pct',   '10'),
  -- Días sin cerrar un arqueo. Dos aguanta un festivo sin dar la lata.
  ('parque_arqueo_max_dias', '2');
