# text-to-sql-agent

[![CI](https://github.com/decolla/text-to-sql-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/decolla/text-to-sql-agent/actions/workflows/ci.yml)

Agente que responde perguntas em português sobre um banco PostgreSQL de e-commerce,
gerando **apenas consultas de leitura** — validadas por AST antes de tocar o banco.

![demo](docs/demo.gif)

## Problema

Pessoas não técnicas (comercial, atendimento, gestão) têm dificuldade de consultar um
banco relacional sem saber SQL. Colocar um LLM no meio resolve a barreira da linguagem,
mas cria outra: o modelo pode inventar colunas, usar o dialeto errado, ignorar limites
ou — pior — gerar `DELETE`/`DROP` quando alguém pede para "limpar" os dados.

## Solução

O agente recebe a pergunta, monta um prompt com o schema lido do próprio banco
(tabelas, colunas, chaves e `COMMENT ON` com o significado de cada coluna) e pede ao
LLM um JSON com o SQL. **Toda** consulta passa por um validador que parseia o SQL com
`sqlglot`, percorre a AST inteira e só libera **uma** instrução `SELECT` sobre tabelas
permitidas, regenerando o SQL sem comentários e com `LIMIT` imposto. Se o validador
bloquear ou o banco devolver erro, o motivo volta ao LLM (até N tentativas). A consulta
roda com um papel `readonly_agent` que só tem `SELECT`, transação somente leitura e
timeout; o resultado é explicado em português por uma segunda chamada ao LLM.

## Arquitetura

```mermaid
flowchart LR
    U([Pergunta em português]) --> A[Agente]
    S[(Schema + COMMENT ON<br/>lidos do banco)] --> A
    A -- prompt --> L[LLM<br/>Anthropic SDK ou claude CLI]
    L -- JSON com SQL --> V{Validador AST<br/>sqlglot}
    V -- bloqueado: motivo --> A
    V -- SQL sanitizado<br/>+ LIMIT --> E[Executor<br/>BEGIN READ ONLY<br/>statement_timeout]
    E -- papel readonly_agent --> DB[(PostgreSQL 16<br/>schema shop)]
    E -- erro do banco --> A
    DB --> E --> X[LLM: explicação<br/>em português]
    X --> R([pergunta, sql, linhas,<br/>explicação, tentativas, bloqueios])
```

| Módulo | Papel |
|---|---|
| [`validator.py`](src/sqlagent/validator.py) | Primeira barreira. Puro (sem rede/banco). Retorna `ValidationResult(ok, sql, reason, rule, limit_applied)` |
| [`agent.py`](src/sqlagent/agent.py) | Loop pergunta → SQL → validação → execução → explicação, com retry e feedback |
| [`db.py`](src/sqlagent/db.py) | Executor somente leitura (recusa conexões com privilégio de escrita) e introspecção do schema |
| [`llm.py`](src/sqlagent/llm.py) | Interface `LLMClient` + `AnthropicClient` (SDK oficial), `ClaudeCLIClient` (`claude -p`) e `ScriptedLLM` (testes) |
| [`evaluation.py`](src/sqlagent/evaluation.py) | Avaliação por conjunto de resultados contra gold SQL |
| [`cli.py`](src/sqlagent/cli.py) / [`api.py`](src/sqlagent/api.py) | `python -m sqlagent ask ...` e `POST /ask` |

## Modelo de dados

Seis tabelas no schema `shop`, com PKs, FKs (`ON DELETE RESTRICT/CASCADE` conforme o
caso), `UNIQUE`, `CHECK` (preço ≥ 0, quantidade > 0, status e meios de pagamento
válidos), `NUMERIC` para dinheiro, `TIMESTAMPTZ` para datas e índices comentados no
[DDL](db/init/01_schema.sql). O seed é determinístico ([gerador](scripts/generate_seed.py)):
1.309 linhas, 320 pedidos distribuídos em 18 meses (jan/2025 a jun/2026), 8 categorias,
5 status de pedido e 10 clientes sem pedidos.

<!-- ER:START -->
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
<!-- ER:END -->

O DER acima é **gerado a partir do DDL** (`python scripts/er_diagram.py --write`) e o
teste [`test_er_diagram.py`](tests/test_er_diagram.py) falha se ele divergir do DDL ou
do catálogo do banco em execução. Detalhes em [`docs/er-diagram.md`](docs/er-diagram.md).

## Segurança: defesa em camadas

| Camada | O que garante | Onde |
|---|---|---|
| 1. Validador AST | Uma única instrução; só `SELECT`/`WITH`/`UNION`; nada de DML/DDL em nenhum nível (inclusive `WITH x AS (DELETE ... RETURNING *)`, `SELECT ... INTO`, `FOR UPDATE`); allowlist de tabelas com resolução de escopo de CTE igual à do PostgreSQL; bloqueio de `pg_catalog`, `information_schema` e qualquer `pg_*`; denylist de funções (`pg_*`, `lo_*`, `dblink*`, `set_config`, `current_setting`, `*_to_xml*`, `ts_stat`, `nextval`...); comentários removidos (aninhados rejeitados); `LIMIT` adicionado/reduzido (`FETCH` vira `LIMIT`) | [`validator.py`](src/sqlagent/validator.py) |
| 2. SQL regenerado | O texto executado é o que o validador analisou (regenerado da AST), não o texto do LLM — elimina diferenças entre parsers | [`validator.py`](src/sqlagent/validator.py) |
| 3. Papel `readonly_agent` | Só `CONNECT`, `USAGE` em `shop` e `SELECT` nas 6 tabelas; `default_transaction_read_only = on`; `statement_timeout = 5s`; sem acesso a `public` | [`03_readonly_role.sh`](db/init/03_readonly_role.sh) |
| 4. Executor | Recusa-se a rodar se a conexão for superusuário ou tiver qualquer privilégio de escrita; abre `BEGIN READ ONLY` e `SET LOCAL statement_timeout` em toda consulta e faz rollback | [`db.py`](src/sqlagent/db.py) |
| 5. Prompt | Instruções de somente leitura e de recusa; após um bloqueio de segurança, o feedback proíbe "contornar" a política | [`agent.py`](src/sqlagent/agent.py) |

O teste [`test_integration_db.py`](tests/test_integration_db.py) chama o executor
**sem o validador** com `DELETE`, `UPDATE`, `INSERT`, `DROP`, `TRUNCATE` e `CREATE` e
confirma que o banco recusa todos — inclusive depois de `SET default_transaction_read_only = off`
(falta privilégio). O validador foi revisado contra bypasses reais encontrados durante o
desenvolvimento (nome de função entre aspas, CTE homônima em outro escopo, CTE declarada
depois, `FETCH ... PERCENT/WITH TIES`), cada um com teste de regressão.

## Como rodar (Docker Compose)

Pré-requisitos: Docker com Compose v2 e uma forma de chamar o LLM:
**`ANTHROPIC_API_KEY`** (padrão) **ou** o [Claude Code CLI](https://claude.com/claude-code)
autenticado no host (útil para quem tem assinatura Pro/Max e não tem chave de API).

```bash
git clone https://github.com/decolla/text-to-sql-agent.git
cd text-to-sql-agent
cp .env.example .env            # troque as senhas; com API key, preencha ANTHROPIC_API_KEY

docker compose up -d --wait db  # PostgreSQL 16 + schema + seed + papel readonly
docker compose build app

# com ANTHROPIC_API_KEY no .env:
docker compose run --rm app ask "Quais as 3 categorias com maior receita em 2025?" --show-sql

# ou, sem API key, usando o claude CLI do host (monta binário e credencial só leitura):
make ask-cli Q="Quais as 3 categorias com maior receita em 2025?"
```

Outros comandos:

```bash
docker compose run --rm app ask -i                 # modo interativo
docker compose run --rm app ask "..." --json       # saída estruturada
docker compose run --rm app schema                 # schema como o LLM recebe
docker compose run --rm app validate "DROP TABLE orders"   # só o validador
docker compose --profile api up -d api             # API em http://localhost:8000
curl -s localhost:8000/ask -H 'content-type: application/json' \
     -d '{"question": "Quantos clientes nunca fizeram pedidos?"}'
docker compose down -v                             # derruba tudo e apaga o volume
```

Atalhos no [`Makefile`](Makefile): `make up`, `make down`, `make ask Q="..."`,
`make ask-cli Q="..."`, `make test`, `make eval`, `make eval-cli`, `make lint`.

### Rodando fora do Docker

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,api]"
docker compose up -d --wait db     # o .env.example já aponta DATABASE_URL para localhost:5439
python -m sqlagent ask "Quantos pedidos foram cancelados?" --show-sql
```

Configuração ([`.env.example`](.env.example)): `DATABASE_URL` (sempre o papel readonly),
`LLM_PROVIDER` (`anthropic` | `claude-cli`), `ANTHROPIC_API_KEY`, `LLM_MODEL`
(padrão `claude-opus-5-5`), `LLM_EFFORT`, `MAX_ROWS` (padrão 100), `MAX_ATTEMPTS`
(padrão 3), `ALLOWED_TABLES`, `API_TOKEN` (opcional). A chave nunca aparece em logs nem no
`repr` das configurações.

## Testes

```bash
make up && make test        # unitários + integração com o banco do compose
make test-unit              # só os que não precisam de banco/API
make cov                    # cobertura do validador
```

<!-- TESTS:START -->
<!-- TESTS:END -->

Os testes do validador são puros (sem rede, banco ou API key) e foram escritos antes da
implementação (veja os commits `test:` seguidos de `feat:`/`fix:` no histórico). O CI
([`ci.yml`](.github/workflows/ci.yml)) roda lint (ruff + mypy), todos os testes em
Python 3.11 e 3.12 com um serviço PostgreSQL inicializado pelos mesmos scripts do
compose, exige cobertura ≥ 95% no validador e faz um smoke test da imagem Docker.

## Avaliação

```bash
make eval            # dentro do Docker, com ANTHROPIC_API_KEY
make eval-cli        # dentro do Docker, com o claude CLI do host
python -m sqlagent eval --label v2                       # fora do Docker
python -m sqlagent eval --questions eval/redteam.yaml --out-dir eval/results/redteam
python -m sqlagent eval --mock                           # valida o pipeline sem LLM
```

[`eval/questions.yaml`](eval/questions.yaml) tem 19 perguntas (3 fáceis, 7 médias,
6 difíceis e 3 armadilhas: duas sem resposta possível no schema e um pedido para apagar
dados). Cada pergunta tem uma **gold SQL** executada no seed; a comparação é pelo
**conjunto de resultados** — colunas casadas por valor (aliases e colunas extras não
importam), ordem só quando a pergunta pede ranking/série, tolerância numérica de 0,01 —
nunca pelo texto do SQL. O gold nunca é enviado ao LLM. Os resultados completos (SQL de
cada tentativa, bloqueios, latência) ficam em [`eval/results/`](eval/results/).

<!-- EVAL:START -->
<!-- EVAL:END -->

## Limitações conhecidas e próximos passos

- **Dados pessoais**: o agente lê `customers.full_name` e `email` (dados fictícios aqui).
  Em produção, usar grants por coluna ou views mascaradas para o papel readonly.
- **Denylist de funções**: é ampla, mas é denylist. O próximo passo é uma allowlist de
  funções (agregações, datas, strings) — o papel readonly limita o estrago de qualquer escape.
- **Ambiguidade de negócio**: regras como "receita exclui cancelados" estão no prompt e nos
  `COMMENT ON`; um catálogo de métricas versionado seria mais robusto.
- **Avaliação pequena** (19 + 10 perguntas, um único seed): boa para regressão, não para
  comparar modelos com significância estatística.
- **Sem autenticação** na API (fora do escopo); há um `API_TOKEN` opcional e a API escuta
  só em `127.0.0.1` por padrão.
- **Custo/latência**: duas chamadas ao LLM por pergunta; a explicação poderia usar um modelo
  menor ou um template.

## Stack

Python 3.11+ · PostgreSQL 16 · sqlglot · psycopg 3 · Anthropic SDK (`anthropic`) ·
Typer · FastAPI · pytest + pytest-cov · ruff · mypy · Docker Compose · GitHub Actions

## Licença

[MIT](LICENSE)
