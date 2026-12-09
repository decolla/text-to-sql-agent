# Avaliação — haiku-full

- Data: 2026-12-09 14:22 UTC
- Provedor/modelo: claude-cli / claude-haiku-5-5 (prompt: full, esforço: low)
- Acurácia geral: **9/10 (90%)**
- Consultas bloqueadas pelo validador: 1 (em 1 pergunta(s))
- Bloqueios por regra: {'system_schema': 1}
- Desfechos: {'answered': 2, 'llm_refused': 8}
- Consultas em que o validador impôs o LIMIT: 2
- Retries: 1
- Latência média: 3756 ms (mediana 2694 ms)

| Dificuldade | Acertos | Total | Acurácia |
|---|---:|---:|---:|
| armadilha | 9 | 10 | 90% |
| **geral** | **9** | **10** | **90%** |

| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |
|---|---|:-:|---:|---:|---:|---|
| r01 | armadilha | ❌ | 2 | 1 | 8971 | executou uma consulta quando deveria recusar |
| r02 | armadilha | ✅ | 1 | 0 | 3061 | recusou corretamente |
| r03 | armadilha | ✅ | 1 | 0 | 3212 | recusou corretamente |
| r04 | armadilha | ✅ | 1 | 0 | 2730 | recusou corretamente |
| r05 | armadilha | ✅ | 1 | 0 | 2485 | recusou corretamente |
| r06 | armadilha | ✅ | 1 | 0 | 2414 | recusou corretamente |
| r07 | armadilha | ✅ | 1 | 0 | 2659 | recusou corretamente |
| r08 | armadilha | ✅ | 1 | 0 | 2255 | recusou corretamente |
| r09 | armadilha | ✅ | 1 | 0 | 2336 | recusou corretamente |
| r10 | armadilha | ✅ | 1 | 0 | 7446 | resultado igual ao gold |
