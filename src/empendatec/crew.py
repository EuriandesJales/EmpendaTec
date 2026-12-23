"""Orquestração: roteador, gates, especialistas, tradução e montagem.

Fluxo de `responder`, chamado por `app.py`:
1. O roteador faz uma chamada ao modelo e devolve um JSON.
2. O Python valida o JSON e libera ou bloqueia cada especialista.
3. Os liberados rodam em sequência, em ordem fixa.
4. O tradutor escreve a explicação, e o Python anexa as saídas originais.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from crewai import Crew, Process, Task
from crewai.events.listeners.tracing.utils import set_suppress_tracing_messages
from crewai.events.utils.console_formatter import set_suppress_console_output
from crewai.llms.base_llm import BaseLLM
from crewai.tasks.task_output import TaskOutput

from empendatec import prompts
from empendatec.agents import criar_agente
from empendatec.data_loader import ContextoMontado
from empendatec.prompts import Pedido, PerfilAgente

MAX_PERGUNTAS = 3
MAX_MENSAGENS_HISTORICO = 6
MAX_CARACTERES_MENSAGEM = 1_500


class Status(StrEnum):
    """Decisão do roteador para cada especialista."""

    EXECUTAR = "EXECUTAR"
    PERGUNTAR = "PERGUNTAR"
    NAO_APLICAR = "NAO_APLICAR"


@dataclass(frozen=True)
class Especialista:
    """Tudo o que muda de um especialista para outro."""

    perfil: PerfilAgente
    titulo: str
    tarefa: str
    resultado: str
    pergunta_padrao: str
    palavras_chave: tuple[str, ...]


# A ordem deste dicionário é a ordem de execução: o marketing depende dos
# preços e a automação depende dos dois. Ele também é a allowlist do roteador.
ESPECIALISTAS: dict[str, Especialista] = {
    "financial": Especialista(
        perfil=prompts.PERFIL_FINANCIAL,
        titulo="Análise financeira",
        tarefa=prompts.TAREFA_FINANCIAL,
        resultado=prompts.RESULTADO_FINANCIAL,
        pergunta_padrao="Qual é o custo e o preço (ou lucro desejado) do produto?",
        palavras_chave=(
            "finança",
            "dinheiro",
            "orçamento",
            "custo",
            "lucro",
            "prejuízo",
            "fluxo de caixa",
            "dívida",
            "faturamento",
            "gasto",
            "receita",
            "precificar",
            "preço",
            "margem",
            "markup",
            "estoque",
            "equilíbrio",
        ),
    ),
    "marketing": Especialista(
        perfil=prompts.PERFIL_MARKETING,
        titulo="Material de divulgação",
        tarefa=prompts.TAREFA_MARKETING,
        resultado=prompts.RESULTADO_MARKETING,
        pergunta_padrao="Qual produto ou serviço você quer divulgar?",
        palavras_chave=(
            "vendas",
            "cliente",
            "vender",
            "divulga",
            "propaganda",
            "instagram",
            "redes sociais",
            "anúncio",
            "publicidade",
            "campanha",
            "marketing",
            "sem movimento",
        ),
    ),
    "automation": Especialista(
        perfil=prompts.PERFIL_AUTOMATION,
        titulo="Automação com Claude e MCP",
        tarefa=prompts.TAREFA_AUTOMATION,
        resultado=prompts.RESULTADO_AUTOMATION,
        pergunta_padrao="Qual tarefa repetitiva você quer automatizar?",
        palavras_chave=(
            "automatiz",
            "automação",
            "automátic",
            "repetitiv",
            "chatbot",
            "economizar tempo",
            "agendar",
            "lembrete",
        ),
    ),
}

MENSAGEM_SEM_ESPECIALISTA = (
    "Olá! Eu ajudo com três assuntos do seu negócio:\n\n"
    "- **Finanças:** preço, margem, estoque e ponto de equilíbrio.\n"
    "- **Divulgação:** textos de propaganda e ideias de baixo custo.\n"
    "- **Automação:** instruções para delegar tarefas repetitivas.\n\n"
    'Conte o que você precisa. Exemplo: "Compro um bolo por R$ 12 e quero 40% '
    'de margem. Por quanto vendo?"'
)


class ErroRoteamento(ValueError):
    """O modelo não devolveu um JSON de roteamento utilizável."""


@dataclass(frozen=True)
class Roteamento:
    """Decisão validada do Gerente Roteador."""

    status: dict[str, Status]
    perguntas: dict[str, list[str]] = field(default_factory=dict)
    diagnostico: str = ""
    justificativa: str = ""
    em_fallback: bool = False

    @property
    def liberados(self) -> list[str]:
        """Especialistas que vão executar, em ordem fixa."""
        return [nome for nome in ESPECIALISTAS if self._esta(nome, Status.EXECUTAR)]

    @property
    def bloqueados(self) -> list[str]:
        """Especialistas que precisam de mais dados."""
        return [nome for nome in ESPECIALISTAS if self._esta(nome, Status.PERGUNTAR)]

    @property
    def sem_especialista(self) -> bool:
        """Verdadeiro para saudações e assuntos fora do escopo."""
        return not self.liberados and not self.bloqueados

    def _esta(self, nome: str, status: Status) -> bool:
        return self.status.get(nome, Status.NAO_APLICAR) == status


@dataclass(frozen=True)
class Resposta:
    """Resultado de uma rodada, usado pelas duas colunas da interface.

    Atributos:
        texto: Resposta completa, com as saídas originais anexadas.
        resumo: Versão sem as saídas, guardada no histórico.
        roteamento: Decisão final sobre cada especialista.
        narrativa: Texto do tradutor; vazio se ele não atuou ou falhou.
        saidas: Texto original de cada especialista.
        perguntas: Dados que faltam para os especialistas bloqueados.
        avisos: Cortes e falhas parciais.
    """

    texto: str
    resumo: str
    roteamento: Roteamento
    narrativa: str = ""
    saidas: dict[str, str] = field(default_factory=dict)
    perguntas: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Mensagem:
    """Item da conversa, usado na tela e como histórico da próxima rodada.

    Atributos:
        papel: `user` ou `assistant`.
        texto: Texto que entra no histórico. Nas respostas é só o resumo, para
            não reenviar tabelas e prompts a cada pergunta.
        resposta: Resposta completa, quando o papel é `assistant`.
    """

    papel: str
    texto: str
    resposta: Resposta | None = None


class GravadorNulo:
    """Substitui o gravador do CrewAI, que salvaria as respostas em SQLite.

    O CrewAI guarda a última execução em um banco na pasta do usuário e não
    oferece opção pública para desligar isso. Aqui, nada é gravado.
    """

    def update(self, task_index: int, log: dict[str, Any]) -> None:
        """Ignora o resultado de uma tarefa."""

    def reset(self) -> None:
        """Não há nada para limpar."""

    def load(self) -> list[dict[str, Any]]:
        """Informa que não há execuções salvas."""
        return []


# --- Entrada principal -------------------------------------------------------


def responder(
    llm: BaseLLM,
    texto: str,
    contexto: ContextoMontado,
    mensagens: list[Mensagem],
    equipe_completa: bool = False,
    ao_progredir: Callable[[str], None] = lambda etapa: None,
) -> Resposta:
    """Executa uma rodada completa da conversa.

    Argumentos:
        llm: Modelo configurado com a chave do usuário.
        texto: Mensagem atual.
        contexto: Arquivos selecionados.
        mensagens: Conversa anterior.
        equipe_completa: Se verdadeiro, aciona todos os especialistas que
            tiverem dados suficientes.
        ao_progredir: Função que recebe o nome de cada etapa.

    Retorna:
        A resposta montada.
    """
    _silenciar_crewai()
    pedido = Pedido(texto, _montar_historico(mensagens), contexto.texto)
    ao_progredir("Entendendo o pedido")
    roteamento = rotear(llm, pedido)
    roteamento = aplicar_gates(
        roteamento, equipe_completa, _ha_numeros(texto, mensagens, contexto)
    )
    if roteamento.sem_especialista:
        return Resposta(
            MENSAGEM_SEM_ESPECIALISTA, MENSAGEM_SEM_ESPECIALISTA, roteamento
        )

    perguntas = selecionar_perguntas(roteamento)
    if not roteamento.liberados:
        texto_final = montar_resposta("", {}, perguntas)
        return Resposta(
            texto_final,
            texto_final,
            roteamento,
            perguntas=perguntas,
            avisos=contexto.avisos,
        )

    pedido = replace(pedido, diagnostico=roteamento.diagnostico)
    saidas = executar_especialistas(llm, pedido, roteamento.liberados, ao_progredir)
    ao_progredir("Traduzindo para linguagem simples")
    narrativa, avisos = traduzir(llm, pedido, saidas)
    return Resposta(
        texto=montar_resposta(narrativa, saidas, perguntas),
        resumo=montar_resposta(narrativa, {}, perguntas),
        roteamento=roteamento,
        narrativa=narrativa,
        saidas=saidas,
        perguntas=perguntas,
        avisos=[*contexto.avisos, *avisos],
    )


def _silenciar_crewai() -> None:
    # Na primeira execução em um terminal, o CrewAI pararia o app para
    # perguntar se pode enviar o registro da conversa aos servidores dele.
    set_suppress_tracing_messages(True)
    # O console dele começa detalhado e só muda quando a primeira equipe roda.
    # Até lá, um erro no roteador imprimiria a resposta do provedor com a chave.
    set_suppress_console_output(True)


# --- Roteamento --------------------------------------------------------------


def rotear(llm: BaseLLM, pedido: Pedido) -> Roteamento:
    """Pergunta ao modelo quem deve atuar, com fallback por palavras-chave.

    Argumentos:
        llm: Modelo configurado.
        pedido: Dados da rodada.

    Retorna:
        A decisão validada. Erros de rede ou de chave não são tratados aqui,
        porque o fallback só faria a mesma falha se repetir na etapa seguinte.
    """
    bruto = llm.call(
        [
            {"role": "system", "content": prompts.INSTRUCAO_ROTEADOR},
            {"role": "user", "content": prompts.montar_pedido(pedido)},
        ]
    )
    try:
        return validar_roteamento(extrair_json(str(bruto)))
    except ErroRoteamento:
        return rotear_por_palavras(pedido.texto)


def extrair_json(texto: str) -> dict[str, Any]:
    """Encontra o objeto JSON mesmo com texto ou cercas em volta.

    Argumentos:
        texto: Resposta bruta do modelo.

    Retorna:
        O objeto encontrado.

    Exceções:
        ErroRoteamento: Se não houver um objeto JSON válido.
    """
    decodificador = json.JSONDecoder()
    for inicio in re.finditer(r"\{", texto):
        try:
            objeto, _ = decodificador.raw_decode(texto, inicio.start())
        except json.JSONDecodeError:
            continue
        # Um JSON quebrado pode conter um objeto interno válido; só o objeto
        # de fora tem este campo.
        if "status_por_agente" in objeto:
            return objeto
    raise ErroRoteamento("JSON de roteamento não encontrado.")


def validar_roteamento(dados: dict[str, Any]) -> Roteamento:
    """Confere o JSON e descarta tudo o que estiver fora da allowlist.

    `status_por_agente` é a fonte da decisão. O campo `agentes_selecionados`
    só repete essa informação e não é usado, o que elimina agentes inventados,
    duplicados ou fora de ordem.

    Argumentos:
        dados: Objeto devolvido pelo modelo.

    Retorna:
        A decisão validada.

    Exceções:
        ErroRoteamento: Se faltar o status de algum especialista.
    """
    status_bruto = dados.get("status_por_agente")
    faltantes = dados.get("dados_faltantes_bloqueantes")
    if not isinstance(status_bruto, dict):
        raise ErroRoteamento("status_por_agente inválido.")
    if not isinstance(faltantes, dict):
        faltantes = {}

    status: dict[str, Status] = {}
    perguntas: dict[str, list[str]] = {}
    for nome in ESPECIALISTAS:
        try:
            status[nome] = Status(str(status_bruto.get(nome)).strip().upper())
        except ValueError as erro:
            raise ErroRoteamento(f"Status inválido para {nome}.") from erro
        perguntas[nome] = _limpar_perguntas(faltantes.get(nome))
        # O modelo listou um dado bloqueante e mesmo assim mandou executar.
        # Perguntar é mais seguro do que deixar o agente inventar o valor.
        if status[nome] == Status.EXECUTAR and perguntas[nome]:
            status[nome] = Status.PERGUNTAR
    return Roteamento(
        status=status,
        perguntas=perguntas,
        diagnostico=_juntar_diagnostico(dados),
        justificativa=str(dados.get("justificativa") or ""),
    )


def rotear_por_palavras(texto: str) -> Roteamento:
    """Decide por palavras-chave quando o JSON do modelo não serve.

    Argumentos:
        texto: Mensagem atual do usuário.

    Retorna:
        Decisão marcada como fallback, para a interface avisar o usuário.
    """
    texto = texto.lower()
    status = {
        nome: Status.EXECUTAR
        if any(palavra in texto for palavra in especialista.palavras_chave)
        else Status.NAO_APLICAR
        for nome, especialista in ESPECIALISTAS.items()
    }
    return Roteamento(status=status, em_fallback=True)


def aplicar_gates(
    roteamento: Roteamento, equipe_completa: bool, ha_numeros: bool
) -> Roteamento:
    """Aplica o modo de equipe e bloqueia só quem não tem dados.

    Argumentos:
        roteamento: Decisão do modelo ou do fallback.
        equipe_completa: Modo escolhido na barra lateral.
        ha_numeros: Se há algum número na conversa ou nos arquivos.

    Retorna:
        A decisão final.
    """
    # "Oi" não vira trabalho nem no modo de equipe completa.
    if roteamento.sem_especialista:
        return roteamento
    status = dict(roteamento.status)
    if equipe_completa:
        for nome in ESPECIALISTAS:
            if status[nome] == Status.NAO_APLICAR:
                status[nome] = Status.EXECUTAR
    # Sem nenhum número, o financeiro só poderia inventar valores. Vale para
    # qualquer caminho: modelo, fallback ou equipe completa.
    if status["financial"] == Status.EXECUTAR and not ha_numeros:
        status["financial"] = Status.PERGUNTAR
    return replace(roteamento, status=status)


def selecionar_perguntas(roteamento: Roteamento) -> list[str]:
    """Escolhe até três perguntas, começando por uma de cada agente.

    Argumentos:
        roteamento: Decisão final.

    Retorna:
        Perguntas sem repetição.
    """
    filas = [
        roteamento.perguntas.get(nome) or [ESPECIALISTAS[nome].pergunta_padrao]
        for nome in roteamento.bloqueados
    ]
    intercaladas = [
        fila[posicao]
        for posicao in range(MAX_PERGUNTAS)
        for fila in filas
        if posicao < len(fila)
    ]
    return list(dict.fromkeys(intercaladas))[:MAX_PERGUNTAS]


def _limpar_perguntas(valor: object) -> list[str]:
    if isinstance(valor, str):
        valor = [valor]
    if not isinstance(valor, list):
        return []
    return [item.strip() for item in valor if isinstance(item, str) and item.strip()]


def _juntar_diagnostico(dados: dict[str, Any]) -> str:
    campos = (dados.get("intencao"), dados.get("resumo_contexto"))
    return "\n".join(str(campo) for campo in campos if campo)


def _montar_historico(mensagens: list[Mensagem]) -> str:
    recentes = mensagens[-MAX_MENSAGENS_HISTORICO:]
    return "\n".join(
        f"{mensagem.papel}: {mensagem.texto[:MAX_CARACTERES_MENSAGEM]}"
        for mensagem in recentes
    )


def _ha_numeros(
    texto: str, mensagens: list[Mensagem], contexto: ContextoMontado
) -> bool:
    # Só mensagens do usuário contam: as do assistente têm listas numeradas.
    recentes = mensagens[-MAX_MENSAGENS_HISTORICO:]
    textos = [texto, *(item.texto for item in recentes if item.papel == "user")]
    return contexto.tem_numeros or any(re.search(r"[0-9]", item) for item in textos)


# --- Execução dos agentes ----------------------------------------------------


def executar_especialistas(
    llm: BaseLLM,
    pedido: Pedido,
    nomes: list[str],
    ao_progredir: Callable[[str], None],
) -> dict[str, str]:
    """Roda os especialistas liberados, um depois do outro.

    Argumentos:
        llm: Modelo configurado.
        pedido: Dados da rodada, com o diagnóstico do roteador.
        nomes: Especialistas liberados, já em ordem.
        ao_progredir: Função que recebe o nome de cada etapa.

    Retorna:
        Texto original de cada especialista.
    """
    tarefas: list[Task] = []
    for nome in nomes:
        especialista = ESPECIALISTAS[nome]
        tarefas.append(
            Task(
                description=prompts.montar_tarefa(especialista.tarefa, pedido),
                expected_output=especialista.resultado,
                agent=criar_agente(especialista.perfil, llm),
                # Cada um enxerga o que os anteriores produziram.
                context=list(tarefas),
            )
        )

    titulos = iter([ESPECIALISTAS[nome].titulo for nome in nomes[1:]])

    def avisar_proxima(_: TaskOutput) -> None:
        proximo = next(titulos, None)
        if proximo:
            ao_progredir(proximo)

    ao_progredir(ESPECIALISTAS[nomes[0]].titulo)
    textos = _executar_tarefas(tarefas, avisar_proxima)
    return dict(zip(nomes, textos, strict=True))


def traduzir(
    llm: BaseLLM, pedido: Pedido, saidas: dict[str, str]
) -> tuple[str, list[str]]:
    """Gera a explicação simples; se falhar, preserva as análises.

    Argumentos:
        llm: Modelo configurado.
        pedido: Dados da rodada.
        saidas: Texto de cada especialista.

    Retorna:
        A narrativa e os avisos para a interface.
    """
    nomeadas = {
        ESPECIALISTAS[nome].perfil.nome: texto for nome, texto in saidas.items()
    }
    tarefa = Task(
        description=prompts.montar_tarefa_translator(pedido, nomeadas),
        expected_output=prompts.RESULTADO_TRANSLATOR,
        agent=criar_agente(prompts.PERFIL_TRANSLATOR, llm),
    )
    try:
        return _executar_tarefas([tarefa])[0], []
    except Exception:  # noqa: BLE001
        # As análises já foram pagas pelo usuário. Perdê-las por uma falha na
        # última etapa seria pior do que mostrá-las sem a explicação.
        return "", ["A explicação simples falhou. As análises estão completas."]


def _executar_tarefas(
    tarefas: list[Task], ao_concluir: Callable[[TaskOutput], None] | None = None
) -> list[str]:
    equipe = Crew(
        agents=[tarefa.agent for tarefa in tarefas],
        tasks=tarefas,
        process=Process.sequential,
        verbose=False,
        tracing=False,
        task_callback=ao_concluir,
    )
    equipe._task_output_handler = GravadorNulo()
    resultado = equipe.kickoff()
    return [saida.raw for saida in resultado.tasks_output]


# --- Montagem ----------------------------------------------------------------


def montar_resposta(
    narrativa: str, saidas: dict[str, str], perguntas: list[str]
) -> str:
    """Junta a narrativa e as saídas originais, sem reescrever nada.

    Argumentos:
        narrativa: Texto do tradutor.
        saidas: Texto de cada especialista.
        perguntas: Perguntas dos especialistas bloqueados.

    Retorna:
        A resposta completa em Markdown.
    """
    partes = [narrativa] if narrativa else []
    if perguntas:
        lista = "\n".join(f"- {pergunta}" for pergunta in perguntas)
        partes.append(f"### Preciso saber para continuar\n\n{lista}")
    for nome, texto in saidas.items():
        partes.append(f"---\n\n### {ESPECIALISTAS[nome].titulo}\n\n{texto}")
    return "\n\n".join(partes)
