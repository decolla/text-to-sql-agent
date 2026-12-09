# Diagrama entidade-relacionamento

Gerado por `scripts/er_diagram.py` a partir de `db/init/01_schema.sql` (o teste `tests/test_er_diagram.py` falha se este arquivo ficar desatualizado).

Todas as tabelas ficam no schema `shop`.

```mermaid
erDiagram
    categories ||--o{ products : "category_id"
    customers ||--o{ orders : "customer_id"
    orders ||--o{ order_items : "order_id"
    products ||--o{ order_items : "product_id"
    orders ||--o{ payments : "order_id"
    categories {
        integer category_id PK
        varchar name UK
        text description
    }
    customers {
        integer customer_id PK
        varchar full_name
        varchar email UK
        varchar city
        char state
        timestamptz created_at
    }
    products {
        integer product_id PK
        integer category_id FK
        varchar name
        varchar sku UK
        numeric unit_price
        integer stock
        boolean active
    }
    orders {
        integer order_id PK
        integer customer_id FK
        varchar status
        timestamptz ordered_at
        numeric shipping_fee
    }
    order_items {
        integer order_item_id PK
        integer order_id FK
        integer product_id FK
        integer quantity
        numeric unit_price
    }
    payments {
        integer payment_id PK
        integer order_id FK
        varchar method
        numeric amount
        timestamptz paid_at
    }
```

## Chaves estrangeiras

| Coluna | Referencia | ON DELETE |
|---|---|---|
| `products.category_id` | `categories.category_id` | RESTRICT |
| `orders.customer_id` | `customers.customer_id` | RESTRICT |
| `order_items.order_id` | `orders.order_id` | CASCADE |
| `order_items.product_id` | `products.product_id` | RESTRICT |
| `payments.order_id` | `orders.order_id` | CASCADE |

## Unicidade composta

- `order_items` (order_id, product_id)
