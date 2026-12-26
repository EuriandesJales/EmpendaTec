<img src="docs/imagens/banner.webp" alt="EmpendaTec" width="100%">

![Python](https://img.shields.io/badge/Python-211A3D?style=flat-square&logo=python&logoColor=FFD43B)
![CrewAI](https://img.shields.io/badge/CrewAI-211A3D?style=flat-square&logo=crewai&logoColor=FF5A50)
![Streamlit](https://img.shields.io/badge/Streamlit-211A3D?style=flat-square&logo=streamlit&logoColor=FF4B4B)
[![Licença MIT](https://img.shields.io/badge/Licença-MIT-A78BFA?style=flat-square&labelColor=211A3D)](LICENSE)

# EmpendaTec

Assistente com agentes de IA para o dia a dia de microempreendedores (MEI/ME).
Roda no seu computador, com a sua própria chave de IA, e responde sobre preço,
divulgação e tarefas repetitivas em linguagem simples.

## Origem

Nasceu como prova de conceito individual para a **Liga Jovem**, competição de
ensino técnico. Depois foi reestruturado para estudo e
portfólio. O projeto está em fase de arquivamento: funciona, mas não é um
produto com suporte.

## O que ele faz e o que não faz

| Faz | Não faz |
|:--|:--|
| Responde só com texto, que você copia e usa | Não salva, agenda, envia nem publica nada |
| Lê seus arquivos `.csv` e `.md` | Não altera seus arquivos e não usa banco de dados |
| Escreve um prompt de imagem | Não gera a imagem |
| Escreve um prompt para o Claude com MCP | Não se conecta a outros serviços |

As respostas vêm de um modelo de IA e podem conter erros. Confira as contas
antes de mudar um preço.

## Como executar

Você precisa do [uv](https://docs.astral.sh/uv/getting-started/installation/) e
de uma chave de API (ou do Ollama instalado). Depois de clonar o repositório,
rode dentro da pasta:

```bash
uv run streamlit run app.py
```

O `uv` cria o ambiente, instala as dependências e abre o app no navegador. A
primeira vez demora mais.

## Como escolher o modelo

Preencha a barra lateral. Use o nome do modelo como aparece na documentação do
seu provedor.

| Provedor | Provedor/modelo | Endereço |
|:--|:--|:--|
| Claude | `anthropic/<modelo>` | vazio |
| GPT | `openai/<modelo>` | vazio |
| Llama na Groq | `openai/<modelo>` | `https://api.groq.com/openai/v1` |
| Llama no seu computador | `ollama/<modelo>` | vazio (não precisa de chave) |
| Outro compatível com OpenAI | `openai/<modelo>` | endereço do serviço |

Cada pergunta faz de 1 a 5 chamadas ao modelo, cobradas pelo seu provedor.

## Seus dados

Os arquivos da pasta `dados/` vêm vazios. Preencha com um editor de texto ou de
planilhas e clique em **Recarregar dados/** na aba **Contexto**.

**`produtos.csv`**

| Coluna | O que colocar |
|:--|:--|
| `produto`, `categoria` | Texto livre |
| `qtd_estoque` | Quantidade |
| `preco_compra` | Custo de uma unidade, como `12,50` |
| `tipo_lucro` | `margem` ou `markup` |
| `lucro_pct` | Percentual, como `40` |

O app calcula preço de venda, lucro, margem, markup e valor do estoque a preço
de custo. Isso é feito em Python, sem IA:

- **Margem** é a parte da venda que sobra: `(venda - custo) / venda`.
- **Markup** é o quanto se soma ao custo: `(venda - custo) / custo`.

Um custo de R$ 10,00 com 50% de margem dá R$ 20,00. Com 50% de markup, dá
R$ 15,00.

**`custos_fixos.csv`** tem `item`, `valor_mensal`, `categoria` e `observacao`.

**`perfil_negocio.md`** tem seções para nome, segmento, cidade, público-alvo,
canais, tom de voz e ferramentas atuais. Números em `.md` não são calculados.

Você pode criar outros `.csv` e `.md` em `dados/` ou anexar arquivos na aba
**Contexto**. Os anexos ficam só na memória. Nos CSVs, prefira `;` como
separador. Um número como `1.500` é lido como mil e quinhentos.

### Seleção de arquivos

Só os arquivos marcados na aba **Contexto** são enviados ao modelo. `[DISCO]`
indica a pasta `dados/` e `[ANEXO]` indica um arquivo da sessão.

| Limite | Valor |
|:--|--:|
| Tamanho de cada arquivo | 1 MB |
| Linhas de cada CSV | 200 |
| Caracteres de cada arquivo | 12.000 |
| Caracteres somados por mensagem | 30.000 |

O app avisa quando algo é cortado.

## Privacidade

- **Se você preencher `dados/` e subir a sua cópia para o GitHub, use um
  repositório privado.** Os arquivos dessa pasta são versionados.
- A chave de API fica na memória da sessão e some ao clicar em **Limpar sessão e
  chave**. O app não lê `.env` para obter a chave.
- Suas mensagens e os arquivos marcados são enviados ao provedor que você
  escolher, e valem as regras de privacidade dele.
- O app só aceita acesso do próprio computador. As estatísticas de uso do CrewAI
  e do Streamlit estão desligadas.
- O CrewAI cria um arquivo de banco na pasta do seu usuário. O EmpendaTec impede
  que as conversas sejam gravadas nele, e o arquivo fica vazio.

## Os agentes

| Agente | Entrega |
|:--|:--|
| Gerente Roteador | Decide quem trabalha e quais dados faltam |
| `FinancialAgent` | Conta passo a passo, prova reversa e tabela |
| `MarketingAgent` | Texto de propaganda e prompt de imagem |
| `AutomationAgent` | Prompt para o Claude com MCP e guia de uso |
| `TranslatorAgent` | Explicação simples e 3 próximos passos |

O `TranslatorAgent` resolve o "Problema 8" da lista original do projeto:
traduzir a linguagem técnica para quem não é da área.

Cada especialista recebe um status:

- `EXECUTADO`: trabalhou na resposta.
- `PERGUNTAR`: falta um dado. Os outros continuam trabalhando.
- `NAO_APLICAR`: o pedido não precisa dele.
- `SEM_ESPECIALISTA`: a mensagem foi uma saudação ou fugiu do escopo.

Os números das análises trazem a origem: `[CALCULADO_CSV]`, `[TEXTO_MD]`,
`[INFORMADO]` ou `[ESTIMATIVA]`.

## Arquitetura

```mermaid
flowchart TD
    DISCO["dados/ (.csv e .md)"] --> SEL["Seleção do usuário"]
    ANEXO["Anexos em memória"] --> SEL
    SEL --> DL["data_loader.py: valida, calcula e limita"]
    MSG["Mensagem do usuário"] --> ROT["Gerente Roteador: 1 chamada, resposta em JSON"]
    DL --> ROT
    ROT --> VAL{"JSON válido?"}
    VAL -- "Não" --> FB["Fallback por palavras-chave, com selo na tela"]
    VAL -- "Sim" --> GATE["Gate por agente"]
    FB --> GATE
    GATE -- "Nenhum agente" --> DIR["Orientação curta, sem acionar agentes"]
    GATE -- "Falta dado" --> PERG["Até 3 perguntas"]
    GATE -- "Liberados" --> ESP["Financial, Marketing e Automation, nesta ordem"]
    ESP --> TR["TranslatorAgent: explicação e 3 passos"]
    ESP -. "saídas originais, sem alteração" .-> MONT["Montagem em Python"]
    TR --> MONT
    PERG --> MONT
    MONT --> UI["Tela: conversa e painel da equipe"]
    DIR --> UI
```

### Por onde ler o código

1. `app.py`: a tela. Comece por `main`.
2. `src/empendatec/crew.py`: o fluxo. Comece por `responder`.
3. `src/empendatec/prompts.py`: tudo o que é dito aos agentes.
4. `src/empendatec/data_loader.py`: leitura, cálculo e limites dos arquivos.
5. `src/empendatec/llm.py`: criação do modelo e mensagens de erro.
6. `src/empendatec/agents.py`: criação dos agentes.

`crew.py` substitui um atributo interno do CrewAI (veja `GravadorNulo`). Por
isso a versão é fixa no `pyproject.toml`. Ao atualizar, confira se o banco local
continua vazio.

## Verificações

Procurar segredos, com o [gitleaks](https://github.com/gitleaks/gitleaks)
instalado:

```bash
gitleaks detect --redact
```

Conferir o estilo do código:

```bash
uvx ruff check
```

## Licença

[MIT](LICENSE)
