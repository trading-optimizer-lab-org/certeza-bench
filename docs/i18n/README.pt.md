# certeza

[English](../../README.md) · [Español](README.es.md) · [中文](README.zh.md) · [हिन्दी](README.hi.md) · **Português** · [Français](README.fr.md) · [Deutsch](README.de.md) · [日本語](README.ja.md) · [한국어](README.ko.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

Memória de projeto local para agentes de IA (Claude Code, Codex, Antigravity e qualquer agente capaz de executar Python).
Guarda o que um projeto sabe em arquivos de texto simples dentro do próprio projeto, responde às perguntas com a frase exata que contém a resposta e **se abstém em vez de chutar** quando a memória não tem essa informação.

- **Arquivos de texto simples que você pode ler e comparar:** Markdown para estado, lições e notas, JSONL para decisões e um índice SQLite local que pode ser reconstruído a qualquer momento.
- **0 dependências obrigatórias:** o motor é um único arquivo Python que roda só com a biblioteca padrão.
- **0 servidores residentes:** cada funcionalidade é um comando curto ou um hook do agente.
- **Busca que prioriza a abstenção:** se nenhum trecho relaciona as palavras da sua pergunta, o `ask` avisa.
- **Cópia opcional na nuvem com criptografia de ponta a ponta:** AES-256-GCM, criptografada na sua máquina e guardada em um cofre que é seu.
- **Projetos técnicos e não técnicos:** repositórios de código, mas também pastas de e-mail, vendas, operações ou estudo, desde que um agente de IA cuide delas.

> Status: primeira versão de código aberto. O código, as mensagens da linha de comando e os modelos estão quase todos em espanhol; a documentação é escrita primeiro em inglês.

---

## Início rápido (2 minutos)

Você precisa de Python 3.10+ e Git. O motor procura o certeza em `~/certeza` ou em `$CERTEZA_HOME`.

**Linux e macOS**

```bash
git clone https://github.com/<owner>/certeza.git ~/certeza
python3 ~/certeza/certeza.py montar ~/path/to/your-project     # "montar" = set up
cd ~/path/to/your-project
python3 memoria/mem.py arranque                               # boot summary: state, lessons, warnings
python3 memoria/mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python3 memoria/mem.py ask "which database do we use?"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/<owner>/certeza.git $HOME\certeza
python $HOME\certeza\certeza.py montar C:\path\to\your-project
cd C:\path\to\your-project
python memoria\mem.py arranque
python memoria\mem.py decide --title "Database" --decision "Use SQLite in a single local file" --why "No server to run"
python memoria\mem.py ask "which database do we use?"
```

Se você clonar em outro lugar, defina `CERTEZA_HOME` com essa pasta. Opcional: `python -m pip install -e ".[cloud,docs]"` dentro do clone adiciona o comando `certeza`, além do cofre na nuvem e da indexação de PDF, Excel e Word.

`montar` cria `memoria/` no seu projeto, adiciona uma seção gerenciada ao `AGENTS.md` e instala hooks para que o agente carregue a memória ao iniciar cada sessão. A partir daí, o próprio agente lê e escreve a memória; você também pode, são só arquivos.

---

## O que ele guarda

| Arquivo | Finalidade | Limite |
| --- | --- | --- |
| `memoria/estado.md` | O que está em andamento e o que vem a seguir. É reescrito, não acumulado. | 4 KB |
| `memoria/lecciones.md` | Correções do usuário, uma linha datada para cada uma. | 3 KB |
| `memoria/decisiones.jsonl` | Decisões e o que foi descartado. Só aceita acréscimos; `supersede` substitui a decisão vigente. | sem limite |
| `memoria/notas/*.md` | Fatos que vale a pena guardar, cada um com `confirmada:` (data) e `fuente:` (fonte). | sem limite |
| `AGENTS.md` + estado + lições | O que o agente carrega ao iniciar. | 12 KB no total |

A busca é local: SQLite FTS5 com BM25, sinônimos genéricos do idioma mais sinônimos próprios de cada projeto, e cadeias de decisões para que uma decisão substituída nunca vença a vigente. Uma camada semântica opcional (`certeza.py instalar-semantico`) adiciona um modelo de embeddings e um reranker em ONNX (`snowflake-arctic-embed-m-v2.0` e `gte-multilingual-reranker-base`, ambos sob licença Apache-2.0), que processam um texto por vez, sem servidor.

---

## Benchmarks

`evaluar.py` executa o fluxo real do `ask`: pega a primeira resposta, sem olhar a solução esperada, e a pontua. **Resposta** significa que o primeiro documento é o certo, que o trecho dele contém o valor esperado e que nenhum valor já substituído vaza. **Abstenção** é a fração de perguntas sem resposta possível em que o `ask` corretamente não devolveu nada.

| Bateria | Perguntas | Resposta | Abstenção |
| --- | --- | --- | --- |
| Padrão (logística e administração, o domínio sobre o qual o sistema foi construído) | 38 (32 com resposta + 6 sem resposta) | 87,5% | 100% |
| Exame de desenvolvimento (loja online; está no repositório, não é secreto) | 12 (10 + 2) | 100% | 100% |
| Antissobreajuste (6 domínios novos, 100 notas de distração) | 60 (48 + 12) | 83,3% | 100% |
| Federada (`ask-todos` em 5 projetos sintéticos) | 10 (8 + 2 armadilhas) | 100% | 100% |
| Exame externo reservado (reformas e obras civis) | 36 (30 + 6) | 90,0% | 100% |
| **Difícil** (`--duro`: 2 projetos fictícios grandes, 433 seções, 48 decisões) | 103 (77 + 26) | 74,0% | 92,3% |

Reproduza com `python evaluar.py --benchmark --anti-overfit --federado` (um de cada vez). O exame externo reservado é um JSON privado mantido fora do repositório para que ninguém ajuste o sistema em cima dele; aponte `CERTEZA_EXAMEN_EXTERNO` para o seu próprio arquivo para rodar um. O formato está em `python evaluar.py --help`.

**Leia estes números com cuidado.** Eles vêm de memórias sintéticas e organizadas. Memórias reais são mais bagunçadas: as notas usam palavras diferentes das da pergunta, nomes se repetem entre clientes e os fatos ficam desatualizados. Em projetos reais a taxa de acerto é menor, e a maioria dos erros são perguntas reformuladas que não têm nenhuma palavra em comum com a nota. A escolha de design é **abster-se em vez de inventar**: uma resposta errada dita com confiança custa mais do que "não encontrei, veja aqui".

---

## Design

**Por que o `mem.py` é um único arquivo portátil.** Cada projeto leva sua própria cópia do motor em `memoria/mem.py`, então ele funciona em qualquer máquina com Python e sem etapa de instalação, inclusive em ambientes isolados na nuvem e em integração contínua. A cópia mestre fica neste repositório e `python certeza.py propagar` atualiza todos os projetos registrados. O motor nunca é sincronizado pela nuvem: só os dados viajam, e o código sempre vem deste modelo.

**Como funciona a nuvem criptografada (`certeza.py nube ...`).** Só são empacotados os arquivos de dados (`.md`, `.jsonl`, `.json`, `.txt`, `.csv`) de `memoria/` e das pastas que você indicar. O pacote é criptografado na sua máquina com AES-256-GCM, usando uma chave aleatória de 32 bytes guardada em `~/.certeza/nube.json` (ou uma frase-senha longa reforçada com scrypt). O cabeçalho (projeto, revisão, revisões pai, resumo do manifesto) é autenticado, então um pacote de outro projeto ou adulterado é rejeitado antes de qualquer mudança local. Cada envio é uma revisão imutável que indica suas revisões pai; duas máquinas enviando ao mesmo tempo criam ramificações visíveis que a próxima sincronização mescla, e os arquivos divergentes ficam separados em `memoria/.mem/conflictos/` até você resolvê-los. Os destinos de armazenamento são GitHub Releases em um repositório **privado** ou um bucket compatível com S3, como o Cloudflare R2; o certeza verifica se o cofre é privado antes de enviar e segura o envio se vir algo que pareça um segredo. Se você perder a chave, a cópia na nuvem fica ilegível, de propósito.

**Por que funciona em projetos não técnicos.** Nada exige código, testes ou GitHub. Uma pasta de e-mails de clientes ou de anotações de estudo ganha o mesmo arquivo de estado, as mesmas lições, decisões e busca. O agente cuida da organização: reescreve o estado ao fim de uma tarefa, registra as decisões com seus motivos e consulta a memória antes de decidir algo de novo.

**Outras garantias.**

- O que sai da sua máquina: nada, exceto `instalar-semantico` (baixa modelos com versão fixada), `nube` (pacotes criptografados para o seu cofre), `automejora.py mejorar` (envia suas instruções para o modelo que você escolher, avisando antes) e o hook opcional `memoria/sincronizar.sh` (push em texto simples apenas para um repositório do GitHub que o `gh` confirme ser privado, e só depois que `mem.py lint --fast` passar).
- Concorrência: travas de arquivo do sistema operacional, gravações atômicas e uma caixa de entrada idempotente para chats em paralelo.
- Erros repetidos ganham uma trava, não mais texto: um teste, um hook ou uma regra em `.automejora/candados.json`.

---

## Estrutura do repositório

```text
certeza/
├── certeza.py          # Master CLI: montar, propagar, doctor, pulso, ask-todos, nube, instalar-semantico
├── registro.py        # Per-machine project registry in ~/.certeza/proyectos.json
├── federacion.py      # Cross-project pulse and search
├── evaluar.py         # Benchmarks of the real ask flow
├── comprobar.py       # Fast health check without AI
├── nube/              # Encrypted cloud copy (crypto, packaging, backends, sync)
├── plantilla/         # What gets copied into each project: mem.py, hooks, AGENTS.md section, sync script
├── automejora/        # Self-improvement loop with locks and a held-out exam
├── skills/            # Agent skills (memoria, metaharness, automejora)
└── tests/             # python -m pytest -q tests
```

As preferências pessoais (idioma, caminhos locais, ferramentas) ficam em `~/.certeza/reglas-personales.md`, fora do Git; `certeza.py propagar-reglas` as acrescenta depois das regras genéricas nos arquivos de instruções globais dos seus agentes.

---

## Contribuição e segurança

Veja [CONTRIBUTING.md](../../CONTRIBUTING.md) e [SECURITY.md](../../SECURITY.md). Distribuído sob a [Licença MIT](../../LICENSE).
