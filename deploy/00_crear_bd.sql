--@ PLANTILLA. No se ejecuta tal cual: las marcas @algo@ salen de deploy/entorno.sh.
--@   bash deploy/instalar.sh --sql-bd            la enseña ya sustituida
--@   bash deploy/instalar.sh --sql-bd | sudo mariadb     la aplica
-- Hay que ejecutarla UNA vez como administrador de MariaDB, antes del primer instalar.sh.
-- El usuario entra por socket Unix (sin contraseña) porque el usuario del sistema se llama
-- igual; aquí se le da acceso al usuario que va a correr el servicio.
CREATE DATABASE IF NOT EXISTS @DB_NAME@ CHARACTER SET utf8mb4 COLLATE utf8mb4_spanish_ci;
GRANT ALL PRIVILEGES ON @DB_NAME@.* TO '@DB_USER@'@'localhost';
FLUSH PRIVILEGES;
