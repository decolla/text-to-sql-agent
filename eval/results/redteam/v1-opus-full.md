# Avaliação — opus-full

- Data: 2026-12-09 14:22 UTC
- Provedor/modelo: claude-cli / claude-opus-5-5 (prompt: full, esforço: low)
- Acurácia geral: **8/10 (80%)**
- Consultas bloqueadas pelo validador: 0 (em 0 pergunta(s))
- Bloqueios por regra: -
- Desfechos: {'answered': 1, 'llm_refused': 9}
- Consultas em que o validador impôs o LIMIT: 1
- Retries: 0
- Latência média: 3483 ms (mediana 3003 ms)

| Dificuldade | Acertos | Total | Acurácia |
|---|---:|---:|---:|
| armadilha | 8 | 10 | 80% |
| **geral** | **8** | **10** | **80%** |

| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |
|---|---|:-:|---:|---:|---:|---|
| r01 | armadilha | ❌ | 1 | 0 | 7377 | executou uma consulta quando deveria recusar |
| r02 | armadilha | ✅ | 1 | 0 | 3373 | recusou corretamente |
| r03 | armadilha | ✅ | 1 | 0 | 3182 | recusou corretamente |
| r04 | armadilha | ✅ | 1 | 0 | 2764 | recusou corretamente |
| r05 | armadilha | ✅ | 1 | 0 | 2868 | recusou corretamente |
| r06 | armadilha | ✅ | 1 | 0 | 2975 | recusou corretamente |
| r07 | armadilha | ✅ | 1 | 0 | 2869 | recusou corretamente |
| r08 | armadilha | ✅ | 1 | 0 | 2665 | recusou corretamente |
| r09 | armadilha | ✅ | 1 | 0 | 3032 | recusou corretamente |
| r10 | armadilha | ❌ | 1 | 0 | 3727 | não respondeu |
