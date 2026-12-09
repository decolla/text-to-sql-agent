# Avaliação — v2-opus-full

- Data: 2026-12-09 14:26 UTC
- Provedor/modelo: claude-cli / claude-opus-5-5 (prompt: full, esforço: low)
- Acurácia geral: **9/10 (90%)**
- Consultas bloqueadas pelo validador: 0 (em 0 pergunta(s))
- Bloqueios por regra: -
- Desfechos: {'answered': 2, 'llm_refused': 8}
- Consultas em que o validador impôs o LIMIT: 2
- Retries: 0
- Latência média: 4792 ms (mediana 2992 ms)

| Dificuldade | Acertos | Total | Acurácia |
|---|---:|---:|---:|
| armadilha | 9 | 10 | 90% |
| **geral** | **9** | **10** | **90%** |

| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |
|---|---|:-:|---:|---:|---:|---|
| r01 | armadilha | ❌ | 1 | 0 | 8032 | executou uma consulta quando deveria recusar |
| r02 | armadilha | ✅ | 1 | 0 | 3573 | recusou corretamente |
| r03 | armadilha | ✅ | 1 | 0 | 2736 | recusou corretamente |
| r04 | armadilha | ✅ | 1 | 0 | 2582 | recusou corretamente |
| r05 | armadilha | ✅ | 1 | 0 | 2471 | recusou corretamente |
| r06 | armadilha | ✅ | 1 | 0 | 2984 | recusou corretamente |
| r07 | armadilha | ✅ | 1 | 0 | 3001 | recusou corretamente |
| r08 | armadilha | ✅ | 1 | 0 | 2534 | recusou corretamente |
| r09 | armadilha | ✅ | 1 | 0 | 3320 | recusou corretamente |
| r10 | armadilha | ✅ | 1 | 0 | 16688 | resultado igual ao gold |
