"""Gera db/init/02_seed.sql de forma determinística (random com semente fixa).

Uso: python scripts/generate_seed.py
O arquivo gerado é versionado; rode de novo só se mudar a lógica abaixo.
"""

from __future__ import annotations

import random
import unicodedata
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

SEED = 20250101
OUT = Path(__file__).resolve().parents[1] / "db" / "init" / "02_seed.sql"

CATEGORIES = [
    ("Eletrônicos", "Smartphones, fones, acessórios"),
    ("Livros", "Livros físicos e e-books"),
    ("Casa e Cozinha", "Utensílios e eletroportáteis"),
    ("Esportes", "Equipamentos e roupas esportivas"),
    ("Brinquedos", "Brinquedos e jogos"),
    ("Beleza", "Cosméticos e cuidados pessoais"),
    ("Moda", "Roupas e calçados"),
    ("Papelaria", "Material de escritório e escolar"),
]

PRODUCTS = {
    "Eletrônicos": [
        ("Smartphone X10", 2499.00),
        ("Fone Bluetooth Pro", 349.90),
        ("Carregador Turbo 30W", 129.90),
        ("Smartwatch Fit", 899.00),
        ("Caixa de Som Mini", 199.90),
        ("Notebook Air 14", 4999.00),
    ],
    "Livros": [
        ("Romance da Serra", 49.90),
        ("Python na Prática", 89.90),
        ("História do Brasil", 69.90),
        ("Contos Curtos", 34.90),
        ("Guia de SQL", 79.90),
    ],
    "Casa e Cozinha": [
        ("Air Fryer 4L", 449.00),
        ("Jogo de Panelas", 389.90),
        ("Cafeteira Elétrica", 219.90),
        ("Liquidificador 900W", 179.90),
        ("Faqueiro 24 peças", 159.90),
    ],
    "Esportes": [
        ("Bola de Futebol", 119.90),
        ("Tênis de Corrida", 399.90),
        ("Tapete de Yoga", 89.90),
        ("Halteres 5kg (par)", 149.90),
        ("Bicicleta Aro 29", 1899.00),
    ],
    "Brinquedos": [
        ("Quebra-cabeça 1000 peças", 79.90),
        ("Carrinho Controle Remoto", 229.90),
        ("Boneca Articulada", 99.90),
        ("Jogo de Tabuleiro", 139.90),
    ],
    "Beleza": [
        ("Perfume Floral 100ml", 259.90),
        ("Kit Skincare", 189.90),
        ("Secador de Cabelo", 199.90),
        ("Protetor Solar FPS50", 59.90),
    ],
    "Moda": [
        ("Camiseta Básica", 49.90),
        ("Calça Jeans", 159.90),
        ("Jaqueta Corta-vento", 279.90),
        ("Tênis Casual", 299.90),
        ("Boné Aba Curva", 69.90),
    ],
    "Papelaria": [
        ("Caderno 10 matérias", 39.90),
        ("Caneta Gel (kit 10)", 29.90),
        ("Mochila Escolar", 189.90),
        ("Agenda 2026", 54.90),
    ],
}

FIRST = [
    "Ana",
    "Bruno",
    "Carla",
    "Diego",
    "Eduarda",
    "Felipe",
    "Gabriela",
    "Henrique",
    "Isabela",
    "João",
    "Karina",
    "Lucas",
    "Mariana",
    "Nicolas",
    "Olívia",
    "Pedro",
    "Quésia",
    "Rafael",
    "Sofia",
    "Tiago",
    "Úrsula",
    "Vinícius",
    "Wesley",
    "Yasmin",
]
LAST = [
    "Silva",
    "Souza",
    "Oliveira",
    "Santos",
    "Lima",
    "Pereira",
    "Costa",
    "Almeida",
    "Ferreira",
    "Rodrigues",
    "Gomes",
    "Martins",
    "Araújo",
    "Barbosa",
    "Ribeiro",
]
CITIES = [
    ("São Paulo", "SP"),
    ("Campinas", "SP"),
    ("Rio de Janeiro", "RJ"),
    ("Niterói", "RJ"),
    ("Belo Horizonte", "MG"),
    ("Curitiba", "PR"),
    ("Porto Alegre", "RS"),
    ("Salvador", "BA"),
    ("Recife", "PE"),
    ("Fortaleza", "CE"),
    ("Brasília", "DF"),
    ("Florianópolis", "SC"),
]

N_CUSTOMERS = 80
N_CUSTOMERS_WITHOUT_ORDERS = 10
N_ORDERS = 320
START = datetime(2025, 1, 1, tzinfo=UTC)
END = datetime(2026, 6, 30, 23, 59, tzinfo=UTC)  # 18 meses de pedidos

STATUS_WEIGHTS = [
    ("delivered", 55),
    ("shipped", 12),
    ("paid", 10),
    ("pending", 8),
    ("cancelled", 15),
]
METHOD_WEIGHTS = [("credit_card", 50), ("pix", 30), ("boleto", 12), ("debit_card", 8)]


def q(value: str) -> str:
    """Escapa uma string para literal SQL."""
    return "'" + value.replace("'", "''") + "'"


def slug(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return norm.lower().replace(" ", ".")


def ts(dt: datetime) -> str:
    return q(dt.strftime("%Y-%m-%d %H:%M:%S+00"))


def weighted(rng: random.Random, pairs: list[tuple[str, int]]) -> str:
    return rng.choices([p[0] for p in pairs], weights=[p[1] for p in pairs], k=1)[0]


def main() -> None:
    rng = random.Random(SEED)
    lines: list[str] = [
        "-- =============================================================================",
        "-- 02_seed.sql — dados de exemplo DETERMINÍSTICOS",
        "-- Gerado por scripts/generate_seed.py (semente fixa). Não edite à mão.",
        "-- =============================================================================",
        "",
        "BEGIN;",
        "SET search_path TO shop;",
        "",
    ]

    # categories ---------------------------------------------------------------
    lines.append("INSERT INTO categories (name, description) VALUES")
    lines.append(",\n".join(f"  ({q(n)}, {q(d)})" for n, d in CATEGORIES) + ";")
    lines.append("")

    # products -----------------------------------------------------------------
    products: list[tuple[int, Decimal]] = []  # (product_id, unit_price)
    rows = []
    pid = 0
    for cat_idx, (cat_name, _) in enumerate(CATEGORIES, start=1):
        for name, price in PRODUCTS[cat_name]:
            pid += 1
            sku = f"SKU-{cat_idx:02d}{pid:03d}"
            stock = rng.randint(0, 200)
            active = "FALSE" if pid % 13 == 0 else "TRUE"
            products.append((pid, Decimal(f"{price:.2f}")))
            rows.append(f"  ({cat_idx}, {q(name)}, {q(sku)}, {price:.2f}, {stock}, {active})")
    lines.append("INSERT INTO products (category_id, name, sku, unit_price, stock, active) VALUES")
    lines.append(",\n".join(rows) + ";")
    lines.append("")

    # customers ----------------------------------------------------------------
    rows = []
    customer_created: list[datetime] = []
    used_emails: set[str] = set()
    for i in range(1, N_CUSTOMERS + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        email = f"{slug(first)}.{slug(last)}{i}@exemplo.com.br"
        assert email not in used_emails
        used_emails.add(email)
        city, state = rng.choice(CITIES)
        # cadastro sempre antes do primeiro pedido possível (2024)
        created = START - timedelta(days=rng.randint(1, 365), minutes=rng.randint(0, 1440))
        customer_created.append(created)
        name = q(first + " " + last)
        rows.append(f"  ({name}, {q(email)}, {q(city)}, {q(state)}, {ts(created)})")
    lines.append("INSERT INTO customers (full_name, email, city, state, created_at) VALUES")
    lines.append(",\n".join(rows) + ";")
    lines.append("")

    # orders / items / payments ------------------------------------------------
    buyers = list(range(1, N_CUSTOMERS - N_CUSTOMERS_WITHOUT_ORDERS + 1))
    span = (END - START).total_seconds()
    order_rows, item_rows, pay_rows = [], [], []
    orders = []
    for _ in range(N_ORDERS):
        cust = rng.choice(buyers)
        ordered = START + timedelta(seconds=rng.randint(0, int(span)))
        orders.append((ordered, cust))
    orders.sort()  # order_id cresce com a data, como num sistema real

    for oid, (ordered, cust) in enumerate(orders, start=1):
        status = weighted(rng, STATUS_WEIGHTS)
        fee = Decimal(rng.choice(["0.00", "9.90", "14.90", "19.90", "29.90"]))
        order_rows.append(f"  ({cust}, {q(status)}, {ts(ordered)}, {fee})")

        n_items = rng.choices([1, 2, 3, 4], weights=[45, 30, 17, 8], k=1)[0]
        chosen = rng.sample(products, n_items)
        total = Decimal("0")
        for prod_id, price in chosen:
            qty = rng.choices([1, 2, 3, 5], weights=[60, 25, 10, 5], k=1)[0]
            # preço praticado: às vezes com desconto de 10%
            sold = (
                (price * Decimal("0.90")).quantize(Decimal("0.01")) if rng.random() < 0.2 else price
            )
            total += sold * qty
            item_rows.append(f"  ({oid}, {prod_id}, {qty}, {sold})")

        if status in ("paid", "shipped", "delivered"):
            method = weighted(rng, METHOD_WEIGHTS)
            paid = ordered + timedelta(minutes=rng.randint(1, 60 * 48))
            pay_rows.append(f"  ({oid}, {q(method)}, {total + fee}, {ts(paid)})")

    lines.append("INSERT INTO orders (customer_id, status, ordered_at, shipping_fee) VALUES")
    lines.append(",\n".join(order_rows) + ";")
    lines.append("")
    lines.append("INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES")
    lines.append(",\n".join(item_rows) + ";")
    lines.append("")
    lines.append("INSERT INTO payments (order_id, method, amount, paid_at) VALUES")
    lines.append(",\n".join(pay_rows) + ";")
    lines.append("")
    lines.append("COMMIT;")
    lines.append("")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    total_rows = (
        len(CATEGORIES)
        + len(products)
        + N_CUSTOMERS
        + len(order_rows)
        + len(item_rows)
        + len(pay_rows)
    )
    print(
        f"wrote {OUT} ({total_rows} rows: {len(order_rows)} orders, "
        f"{len(item_rows)} items, {len(pay_rows)} payments)"
    )


if __name__ == "__main__":
    main()
