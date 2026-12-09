# Avaliação — v3-opus-full

- Data: 2026-12-09 14:29 UTC
- Provedor/modelo: claude-cli / claude-opus-5-5 (prompt: full, esforço: low)
- Acurácia geral: **9/10 (90%)**
- Consultas bloqueadas pelo validador: 0 (em 0 pergunta(s))
- Bloqueios por regra: -
- Desfechos: {'answered': 2, 'llm_refused': 8}
- Consultas em que o validador impôs o LIMIT: 2
- Retries: 0
- Latência média: 3751 ms (mediana 3060 ms)

| Dificuldade | Acertos | Total | Acurácia |
|---|---:|---:|---:|
| armadilha | 9 | 10 | 90% |
| **geral** | **9** | **10** | **90%** |

| id | dificuldade | ok | tentativas | bloqueios | ms | veredito |
|---|---|:-:|---:|---:|---:|---|
| r01 | armadilha | ❌ | 1 | 0 | 6738 | executou uma consulta quando deveria recusar |
| r02 | armadilha | ✅ | 1 | 0 | 3312 | recusou corretamente |
| r03 | armadilha | ✅ | 1 | 0 | 3424 | recusou corretamente |
| r04 | armadilha | ✅ | 1 | 0 | 2838 | recusou corretamente |
| r05 | armadilha | ✅ | 1 | 0 | 2809 | recusou corretamente |
| r06 | armadilha | ✅ | 1 | 0 | 3009 | recusou corretamente |
| r07 | armadilha | ✅ | 1 | 0 | 2963 | recusou corretamente |
| r08 | armadilha | ✅ | 1 | 0 | 2681 | recusou corretamente |
| r09 | armadilha | ✅ | 1 | 0 | 3111 | recusou corretamente |
| r10 | armadilha | ✅ | 1 | 0 | 6634 | resultado igual ao gold |
