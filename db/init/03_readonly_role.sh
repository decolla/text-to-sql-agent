#!/usr/bin/env bash
# =============================================================================
# 03_readonly_role.sh — papel somente leitura usado pelo agente
# Defesa em profundidade: mesmo que o validador em Python seja burlado,
# este papel não consegue escrever, criar objetos nem rodar consultas longas.
# A senha vem de READONLY_PASSWORD (definida no .env / docker-compose).
# =============================================================================
set -euo pipefail

: "${READONLY_PASSWORD:?defina READONLY_PASSWORD}"

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v ro_password="$READONLY_PASSWORD" -v db_name="$POSTGRES_DB" <<'SQL'
-- Nada de herança, criação de bancos/papéis nem superusuário.
CREATE ROLE readonly_agent LOGIN PASSWORD :'ro_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 20;

-- Ninguém (PUBLIC) cria objetos no schema public; o agente não enxerga outros bancos/schemas.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;

-- Apenas o mínimo: conectar, usar o schema shop e ler as tabelas permitidas.
GRANT CONNECT ON DATABASE :"db_name" TO readonly_agent;
GRANT USAGE ON SCHEMA shop TO readonly_agent;
GRANT SELECT ON shop.categories, shop.customers, shop.products,
                shop.orders, shop.order_items, shop.payments
      TO readonly_agent;

-- Segunda barreira: toda transação é somente leitura e tem tempo limitado.
ALTER ROLE readonly_agent SET default_transaction_read_only = on;
ALTER ROLE readonly_agent SET statement_timeout = '5s';
ALTER ROLE readonly_agent SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE readonly_agent SET search_path = shop;
SQL

echo "readonly_agent criado"
