-- =============================================================================
-- 01_schema.sql — e-commerce simples (DDL)
-- Executado automaticamente pelo container postgres:16 (docker-entrypoint-initdb.d)
-- =============================================================================

BEGIN;

CREATE SCHEMA IF NOT EXISTS shop;
COMMENT ON SCHEMA shop IS 'Dados de e-commerce expostos (somente leitura) ao agente text-to-SQL';

SET search_path TO shop;

-- -----------------------------------------------------------------------------
-- categories
-- -----------------------------------------------------------------------------
CREATE TABLE categories (
    category_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         VARCHAR(80)  NOT NULL UNIQUE,
    description  TEXT
);
COMMENT ON TABLE  categories             IS 'Categorias de produtos';
COMMENT ON COLUMN categories.category_id IS 'Identificador da categoria';
COMMENT ON COLUMN categories.name        IS 'Nome da categoria (único), ex.: Eletrônicos, Livros';
COMMENT ON COLUMN categories.description IS 'Descrição livre da categoria';

-- -----------------------------------------------------------------------------
-- customers
-- -----------------------------------------------------------------------------
CREATE TABLE customers (
    customer_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name    VARCHAR(120) NOT NULL,
    email        VARCHAR(160) NOT NULL UNIQUE,
    city         VARCHAR(80)  NOT NULL,
    state        CHAR(2)      NOT NULL CHECK (state ~ '^[A-Z]{2}$'),
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
);
COMMENT ON TABLE  customers             IS 'Clientes cadastrados (alguns nunca fizeram pedidos)';
COMMENT ON COLUMN customers.customer_id IS 'Identificador do cliente';
COMMENT ON COLUMN customers.full_name   IS 'Nome completo do cliente';
COMMENT ON COLUMN customers.email       IS 'E-mail do cliente (único)';
COMMENT ON COLUMN customers.city        IS 'Cidade do cliente';
COMMENT ON COLUMN customers.state       IS 'UF do cliente com 2 letras maiúsculas, ex.: SP, RJ, MG';
COMMENT ON COLUMN customers.created_at  IS 'Data/hora do cadastro do cliente';

-- Índice: filtros/agrupamentos por estado ("clientes de SP", "vendas por UF").
CREATE INDEX idx_customers_state ON customers (state);

-- -----------------------------------------------------------------------------
-- products
-- -----------------------------------------------------------------------------
CREATE TABLE products (
    product_id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    category_id  INTEGER       NOT NULL REFERENCES categories (category_id) ON DELETE RESTRICT,
    name         VARCHAR(120)  NOT NULL,
    sku          VARCHAR(32)   NOT NULL UNIQUE,
    unit_price   NUMERIC(10,2) NOT NULL CHECK (unit_price >= 0),
    stock        INTEGER       NOT NULL DEFAULT 0 CHECK (stock >= 0),
    active       BOOLEAN       NOT NULL DEFAULT TRUE
);
COMMENT ON TABLE  products             IS 'Catálogo de produtos';
COMMENT ON COLUMN products.product_id  IS 'Identificador do produto';
COMMENT ON COLUMN products.category_id IS 'Categoria do produto (FK categories)';
COMMENT ON COLUMN products.name        IS 'Nome do produto';
COMMENT ON COLUMN products.sku         IS 'Código SKU (único)';
COMMENT ON COLUMN products.unit_price  IS 'Preço de tabela atual em BRL';
COMMENT ON COLUMN products.stock       IS 'Unidades em estoque';
COMMENT ON COLUMN products.active      IS 'Se o produto ainda está à venda';

-- Índice: FK usada no JOIN products -> categories e em "produtos da categoria X".
-- (o PostgreSQL não cria índice automático para FKs)
CREATE INDEX idx_products_category_id ON products (category_id);

-- -----------------------------------------------------------------------------
-- orders
-- -----------------------------------------------------------------------------
CREATE TABLE orders (
    order_id     INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- RESTRICT: um cliente com histórico de pedidos não deve ser apagado silenciosamente.
    customer_id  INTEGER      NOT NULL REFERENCES customers (customer_id) ON DELETE RESTRICT,
    status       VARCHAR(20)  NOT NULL
                 CHECK (status IN ('pending', 'paid', 'shipped', 'delivered', 'cancelled')),
    ordered_at   TIMESTAMPTZ  NOT NULL,
    shipping_fee NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (shipping_fee >= 0)
);
COMMENT ON TABLE  orders              IS 'Pedidos (cabeçalho). O valor dos itens fica em order_items';
COMMENT ON COLUMN orders.order_id     IS 'Identificador do pedido';
COMMENT ON COLUMN orders.customer_id  IS 'Cliente que fez o pedido (FK customers)';
COMMENT ON COLUMN orders.status       IS 'Status: pending, paid, shipped, delivered ou cancelled';
COMMENT ON COLUMN orders.ordered_at   IS 'Data/hora em que o pedido foi feito';
COMMENT ON COLUMN orders.shipping_fee IS 'Frete cobrado em BRL (não incluso nos itens)';

-- Índice: FK do JOIN orders -> customers e "pedidos do cliente X".
CREATE INDEX idx_orders_customer_id ON orders (customer_id);
-- Índice: janelas de tempo ("pedidos em março", "últimos 3 meses") e ORDER BY data.
CREATE INDEX idx_orders_ordered_at ON orders (ordered_at);
-- Índice: filtro por status ("pedidos cancelados", "entregues"), baixa cardinalidade
-- mas muito usado combinado com data; composto status+data cobre os dois filtros.
CREATE INDEX idx_orders_status_ordered_at ON orders (status, ordered_at);

-- -----------------------------------------------------------------------------
-- order_items
-- -----------------------------------------------------------------------------
CREATE TABLE order_items (
    order_item_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- CASCADE: itens não existem sem o pedido.
    order_id      INTEGER       NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
    -- RESTRICT: não apagar produto que já foi vendido (preserva histórico).
    product_id    INTEGER       NOT NULL REFERENCES products (product_id) ON DELETE RESTRICT,
    quantity      INTEGER       NOT NULL CHECK (quantity > 0),
    unit_price    NUMERIC(10,2) NOT NULL CHECK (unit_price >= 0),
    UNIQUE (order_id, product_id)
);
COMMENT ON TABLE  order_items               IS 'Itens de cada pedido. Receita do item = quantity * unit_price';
COMMENT ON COLUMN order_items.order_item_id IS 'Identificador do item';
COMMENT ON COLUMN order_items.order_id      IS 'Pedido ao qual o item pertence (FK orders)';
COMMENT ON COLUMN order_items.product_id    IS 'Produto vendido (FK products)';
COMMENT ON COLUMN order_items.quantity      IS 'Quantidade vendida (> 0)';
COMMENT ON COLUMN order_items.unit_price    IS 'Preço unitário praticado na venda, em BRL (pode diferir do preço atual)';

-- A UNIQUE (order_id, product_id) já cria índice com order_id na frente,
-- que atende o JOIN order_items -> orders. Falta o índice para product_id:
-- Índice: FK do JOIN order_items -> products ("mais vendidos", "receita por categoria").
CREATE INDEX idx_order_items_product_id ON order_items (product_id);

-- -----------------------------------------------------------------------------
-- payments
-- -----------------------------------------------------------------------------
CREATE TABLE payments (
    payment_id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id     INTEGER       NOT NULL REFERENCES orders (order_id) ON DELETE CASCADE,
    method       VARCHAR(20)   NOT NULL CHECK (method IN ('credit_card', 'pix', 'boleto', 'debit_card')),
    amount       NUMERIC(10,2) NOT NULL CHECK (amount >= 0),
    paid_at      TIMESTAMPTZ   NOT NULL
);
COMMENT ON TABLE  payments            IS 'Pagamentos confirmados (pedidos pending/cancelled não têm pagamento)';
COMMENT ON COLUMN payments.payment_id IS 'Identificador do pagamento';
COMMENT ON COLUMN payments.order_id   IS 'Pedido pago (FK orders)';
COMMENT ON COLUMN payments.method     IS 'Meio de pagamento: credit_card, pix, boleto ou debit_card';
COMMENT ON COLUMN payments.amount     IS 'Valor pago em BRL (itens + frete)';
COMMENT ON COLUMN payments.paid_at    IS 'Data/hora da confirmação do pagamento';

-- Índice: FK do JOIN payments -> orders.
CREATE INDEX idx_payments_order_id ON payments (order_id);
-- Índice: agrupamentos por meio de pagamento ("quanto entrou via pix").
CREATE INDEX idx_payments_method ON payments (method);

COMMIT;
