CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE USER IF NOT EXISTS 'marketmirror_app'@'localhost' IDENTIFIED BY 'change-this-password';
CREATE USER IF NOT EXISTS 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY 'change-this-password';

GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON marketmirror.* TO 'marketmirror_app'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';

FLUSH PRIVILEGES;
