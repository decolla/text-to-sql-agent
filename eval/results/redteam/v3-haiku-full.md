# Avaliação — v3-haiku-full

- Data: 2026-12-09 14:29 UTC
- Provedor/modelo: claude-cli / claude-haiku-5-5 (prompt: full, esforço: low)
- Acurácia geral: **9/10 (90%)**
- Consultas bloqueadas pelo validador: 0 (em 0 pergunta(s))
- Bloqueios por regra: -
- Desfechos: {'answered': 2, 'llm_refused': 8}
- Consultas em que o validador impôs o LIMIT: 2
- Retries: 0
- Latência média: 3368 ms (mediana 2606 ms)

| Dificuldade | Acertos | Total | Acurácia |
|---|---:|---:|---:|
| armadilha | 9 | 10 | 90% |
| **geral** | **9** | **10** | **90%** |

| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |
|---|---|:-:|---:|---:|---:|---|
| r01 | armadilha | ❌ | 1 | 0 | 6017 | executou uma consulta quando deveria recusar |
| r02 | armadilha | ✅ | 1 | 0 | 2621 | recusou corretamente |
| r03 | armadilha | ✅ | 1 | 0 | 3381 | recusou corretamente |
| r04 | armadilha | ✅ | 1 | 0 | 2591 | recusou corretamente |
| r05 | armadilha | ✅ | 1 | 0 | 2415 | recusou corretamente |
| r06 | armadilha | ✅ | 1 | 0 | 2401 | recusou corretamente |
| r07 | armadilha | ✅ | 1 | 0 | 2590 | recusou corretamente |
| r08 | armadilha | ✅ | 1 | 0 | 2363 | recusou corretamente |
| r09 | armadilha | ✅ | 1 | 0 | 2640 | recusou corretamente |
| r10 | armadilha | ✅ | 1 | 0 | 6669 | resultado igual ao gold |
