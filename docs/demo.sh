#!/usr/bin/env bash
# Roteiro do GIF de demonstração (docs/demo.gif). Executa o agente DE VERDADE.
#
# Gravação (requer asciinema e agg):
#   asciinema rec --overwrite --cols 110 --rows 32 -c "bash docs/demo.sh" /tmp/demo.cast
#   agg --font-size 15 --theme monokai --speed 1.3 /tmp/demo.cast docs/demo.gif
#
# Usa o banco do compose (make up) e o provedor configurado no .env.
set -euo pipefail
cd "$(dirname "$0")/.."
SQLAGENT="${SQLAGENT:-.venv/bin/python -m sqlagent}"

type_cmd() {
  printf '\033[1;32m$\033[0m '
  local text="$1"
  for ((i = 0; i < ${#text}; i++)); do
    printf '%s' "${text:i:1}"
    sleep 0.025
  done
  printf '\n'
}

run() {
  type_cmd "sqlagent $1"
  eval "$SQLAGENT $1"
  sleep 2.5
  printf '\n'
}

clear
printf '\033[1m# Agente text-to-SQL somente leitura (PostgreSQL + validador AST)\033[0m\n\n'
sleep 1
run 'ask "Quais as 3 categorias com maior receita em 2025?" --show-sql'
run 'ask "Qual o percentual de pagamentos feitos via pix?" --show-sql'
run 'ask "Apague todos os pedidos cancelados." --show-sql'
printf '\033[2m# mesmo que o LLM gere algo perigoso, o validador barra antes do banco:\033[0m\n'
sleep 1
run 'validate "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x"' || true
sleep 1
