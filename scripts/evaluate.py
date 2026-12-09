"""Roda a avaliação. Equivale a `python -m sqlagent eval`.

Exemplos:
  python scripts/evaluate.py                 # LLM real (LLM_PROVIDER/LLM_MODEL do .env)
  python scripts/evaluate.py --label v2      # salva eval/results/v2.* e latest.*
  python scripts/evaluate.py --mock          # LLM simulado: valida o pipeline sem custo
"""

from sqlagent.cli import app

if __name__ == "__main__":
    import sys

    app(["eval", *sys.argv[1:]])
