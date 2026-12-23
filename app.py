"""Interface Streamlit do EmpendaTec.

Mostra a conversa, a equipe de agentes e a seleção de arquivos. As regras
ficam no pacote `empendatec`: `data_loader` lê os arquivos, `llm` cria o modelo
e `crew` coordena os agentes. Este arquivo não grava nada em disco.

Execução: uv run streamlit run app.py
"""

import re
from pathlib import Path

import streamlit as st

from empendatec.crew import ESPECIALISTAS, Mensagem, Resposta, responder
from empendatec.data_loader import (
    MAX_CARACTERES_TOTAL_CONTEXTO,
    ArquivoContexto,
    ContextoMontado,
    ler_anexos,
    ler_pasta,
    montar_contexto,
)
from empendatec.llm import ConfigLLM, criar_llm, descrever_erro
from empendatec.prompts import PERFIL_TRANSLATOR

PASTA_DADOS = Path(__file__).resolve().parent / "dados"
MODO_AUTOMATICO = "Roteamento automático"
MODO_EQUIPE = "Equipe completa"
ALTURA_CONVERSA = 560
NOME_TRADUTOR = PERFIL_TRANSLATOR.nome
ICONES_STATUS = {
    "EXECUTADO": "✅",
    "PERGUNTAR": "❓",
    "NAO_APLICAR": "➖",
    "SEM_ESPECIALISTA": "💬",
}


# --- Sessão ------------------------------------------------------------------


def iniciar_sessao() -> None:
    """Cria os valores que a sessão precisa ter antes de desenhar a tela."""
    st.session_state.setdefault("versao", 0)
    st.session_state.setdefault("mensagens", [])
    if "leitura_disco" not in st.session_state:
        recarregar_dados()


def recarregar_dados() -> None:
    """Lê de novo a pasta `dados/`."""
    st.session_state.leitura_disco = ler_pasta(PASTA_DADOS)


def limpar_sessao() -> None:
    """Apaga conversa, anexos e chave da memória."""
    proxima_versao = st.session_state.versao + 1
    st.session_state.clear()
    # O navegador reenviaria o valor antigo dos campos se o identificador deles
    # fosse o mesmo. A versão muda o identificador e os campos voltam vazios.
    st.session_state.versao = proxima_versao


def chave_campo(nome: str) -> str:
    """Identificador de um campo na versão atual da sessão."""
    return f"{nome}_{st.session_state.versao}"


# --- Textos ------------------------------------------------------------------


def preparar_exibicao(texto: str) -> str:
    """Ajusta o Markdown só para a tela; o conteúdo original não muda.

    Fora dos blocos de código, escapa dois símbolos:
    - `$`: dois valores em reais na mesma linha virariam fórmula matemática.
    - `![`: um arquivo malicioso poderia induzir o modelo a citar uma imagem
      externa, e abri-la enviaria dados do negócio no endereço.
    """
    partes = re.split(r"(```.*?```)", texto, flags=re.DOTALL)
    for indice in range(0, len(partes), 2):
        parte = re.sub(r"(?<!\\)\$", r"\\$", partes[indice])
        partes[indice] = parte.replace("![", r"!\[")
    return "".join(partes)


def extrair_blocos(texto: str) -> list[str]:
    """Retorna o conteúdo dos blocos de código, para copiar com um clique."""
    return re.findall(r"```[^\n]*\n(.*?)\n?```", texto, flags=re.DOTALL)


# --- Barra lateral -----------------------------------------------------------


def desenhar_barra_lateral() -> tuple[ConfigLLM, bool]:
    """Coleta a configuração do modelo e o modo de trabalho.

    Retorna:
        A configuração e se o modo é o de equipe completa.
    """
    with st.sidebar:
        st.title("🧠 EmpendaTec")
        st.subheader("Seu modelo de IA")
        modelo = st.text_input(
            "Provedor/modelo",
            key=chave_campo("modelo"),
            placeholder="provedor/modelo",
            help="Exemplos de provedor: anthropic, openai, ollama.",
        )
        api_key = st.text_input(
            "Chave de API", key=chave_campo("api_key"), type="password"
        )
        base_url = st.text_input(
            "Endereço (opcional)",
            key=chave_campo("base_url"),
            help="Para Groq e outros serviços compatíveis com OpenAI. "
            "Nesse caso, use openai/ antes do nome do modelo.",
        )
        modo = st.radio("Modo", (MODO_AUTOMATICO, MODO_EQUIPE), key=chave_campo("modo"))
        st.info(
            "A chave fica só na memória desta sessão. Suas mensagens e os "
            "arquivos selecionados são enviados ao provedor que você escolher.",
            icon="🔒",
        )
        st.button("Limpar sessão e chave", on_click=limpar_sessao, width="stretch")
    return ConfigLLM(modelo, api_key, base_url), modo == MODO_EQUIPE


# --- Página de contexto ------------------------------------------------------


def desenhar_contexto() -> ContextoMontado:
    """Mostra os arquivos disponíveis e monta o contexto dos selecionados.

    Retorna:
        O contexto que acompanha a próxima mensagem.
    """
    st.caption(
        "Marque só o que importa para a sua pergunta. Os anexos ficam em "
        "memória e somem ao fechar a sessão."
    )
    anexos = st.file_uploader(
        "Anexar arquivos",
        type=["csv", "md"],
        accept_multiple_files=True,
        key=chave_campo("anexos"),
    )
    st.button("Recarregar dados/", on_click=recarregar_dados)

    leitura_disco = st.session_state.leitura_disco
    leitura_anexos = ler_anexos((anexo.name, anexo.getvalue()) for anexo in anexos)
    for erro in [*leitura_disco.erros, *leitura_anexos.erros]:
        st.error(erro)

    arquivos = {
        arquivo.rotulo: arquivo
        for arquivo in [*leitura_disco.arquivos, *leitura_anexos.arquivos]
    }
    selecionados = [arquivos[rotulo] for rotulo in selecionar_rotulos(list(arquivos))]
    contexto = montar_contexto(selecionados)
    desenhar_contadores(contexto)
    for arquivo in selecionados:
        desenhar_previa(arquivo)
    return contexto


def selecionar_rotulos(rotulos: list[str]) -> list[str]:
    """Mostra os botões de seleção e retorna os rótulos marcados."""
    chave = chave_campo("selecao")
    # Um anexo removido continuaria marcado e quebraria o componente.
    marcados = st.session_state.get(chave) or []
    st.session_state[chave] = [rotulo for rotulo in marcados if rotulo in rotulos]
    return st.pills(
        "Arquivos usados na próxima mensagem",
        rotulos,
        selection_mode="multi",
        key=chave,
    )


def desenhar_contadores(contexto: ContextoMontado) -> None:
    """Mostra o tamanho do contexto e os alertas de corte."""
    colunas = st.columns(3)
    colunas[0].metric("Arquivos enviados", contexto.qtd_arquivos)
    colunas[1].metric("Linhas", contexto.linhas)
    colunas[2].metric(
        "Caracteres", f"{contexto.caracteres} de {MAX_CARACTERES_TOTAL_CONTEXTO}"
    )
    if not contexto.texto:
        st.info("Nenhum conteúdo será enviado. A conversa funciona normalmente.")
    for aviso in contexto.avisos:
        st.warning(aviso)


def desenhar_previa(arquivo: ArquivoContexto) -> None:
    """Mostra um arquivo selecionado, somente para leitura."""
    with st.expander(arquivo.rotulo, expanded=True):
        for aviso in arquivo.avisos:
            st.warning(aviso)
        if arquivo.vazio:
            st.caption("Só há cabeçalho ou títulos. Preencha o arquivo para usá-lo.")
        elif arquivo.tipo == "csv":
            st.dataframe(arquivo.tabela, hide_index=True)
        else:
            # st.code mostra o texto puro, sem interpretar HTML nem imagens.
            st.code(arquivo.conteudo, language=None, wrap_lines=True)


# --- Conversa ----------------------------------------------------------------


def desenhar_conversa(
    config: ConfigLLM, contexto: ContextoMontado, equipe_completa: bool
) -> None:
    """Mostra o histórico, recebe a mensagem e executa a rodada."""
    area = st.container(height=ALTURA_CONVERSA)
    with area:
        for mensagem in st.session_state.mensagens:
            desenhar_mensagem(mensagem)
    if contexto.qtd_arquivos:
        st.caption(f"📎 {contexto.qtd_arquivos} arquivo(s) de contexto selecionado(s)")
    texto = st.chat_input("Ex.: Compro por R$ 12 e quero 40% de margem. Quanto cobro?")
    if texto:
        with area:
            executar_rodada(texto, config, contexto, equipe_completa)


def desenhar_mensagem(mensagem: Mensagem) -> None:
    """Mostra uma mensagem e, nas respostas, os selos e avisos."""
    with st.chat_message(mensagem.papel):
        resposta = mensagem.resposta
        if resposta is None:
            st.markdown(preparar_exibicao(mensagem.texto))
            return
        if resposta.roteamento.em_fallback:
            st.badge(
                "Roteamento em fallback: confiança reduzida",
                icon=":material/warning:",
                color="orange",
            )
        for aviso in resposta.avisos:
            st.warning(aviso)
        st.markdown(preparar_exibicao(resposta.texto))


def executar_rodada(
    texto: str, config: ConfigLLM, contexto: ContextoMontado, equipe_completa: bool
) -> None:
    """Envia a mensagem à equipe e guarda a resposta na sessão."""
    anteriores = list(st.session_state.mensagens)
    pergunta = Mensagem("user", texto)
    desenhar_mensagem(pergunta)
    progresso = st.status("Preparando")
    try:
        resposta = responder(
            criar_llm(config),
            texto,
            contexto,
            anteriores,
            equipe_completa,
            ao_progredir=lambda etapa: progresso.update(label=etapa),
        )
    # Captura ampla de propósito: qualquer erro não tratado faria o Streamlit
    # mostrar o traceback na tela.
    except Exception as erro:
        progresso.update(label="Não foi possível responder", state="error")
        st.error(descrever_erro(erro))
        return
    progresso.update(label="Pronto", state="complete")
    # Só entra no histórico o que foi respondido, para a pergunta com erro não
    # confundir a próxima rodada.
    mensagem = Mensagem("assistant", resposta.resumo, resposta)
    st.session_state.mensagens.extend([pergunta, mensagem])
    desenhar_mensagem(mensagem)


# --- Equipe ------------------------------------------------------------------


def desenhar_equipe() -> None:
    """Mostra o status de cada agente e as saídas da última resposta."""
    st.subheader("Equipe")
    mensagens = st.session_state.mensagens
    resposta = mensagens[-1].resposta if mensagens else None
    if resposta is None:
        st.caption(
            "O trabalho de cada agente aparece aqui depois da primeira mensagem."
        )
        return
    for nome, status in listar_status(resposta).items():
        st.markdown(f"{ICONES_STATUS[status]} **{nome}** `{status}`")
    for nome, saida in resposta.saidas.items():
        with st.expander(ESPECIALISTAS[nome].titulo):
            for bloco in extrair_blocos(saida):
                st.caption("Pronto para copiar")
                st.code(bloco, language=None, wrap_lines=True)
            st.caption("Saída original completa")
            st.code(saida, language="markdown", wrap_lines=True)


def listar_status(resposta: Resposta) -> dict[str, str]:
    """Converte a decisão do roteador no status mostrado na tela.

    Argumentos:
        resposta: Última resposta da conversa.

    Retorna:
        Status por nome de agente.
    """
    roteamento = resposta.roteamento
    nomes = {nome: item.perfil.nome for nome, item in ESPECIALISTAS.items()}
    if roteamento.sem_especialista:
        return dict.fromkeys([*nomes.values(), NOME_TRADUTOR], "SEM_ESPECIALISTA")
    status = {
        nomes[nome]: "EXECUTADO" if nome in resposta.saidas else decisao.value
        for nome, decisao in roteamento.status.items()
    }
    status[NOME_TRADUTOR] = "EXECUTADO" if resposta.narrativa else "NAO_APLICAR"
    return status


def main() -> None:
    """Desenha a página inteira."""
    st.set_page_config(page_title="EmpendaTec", page_icon="🧠", layout="wide")
    iniciar_sessao()
    config, equipe_completa = desenhar_barra_lateral()
    aba_conversa, aba_contexto = st.tabs(["💬 Conversa", "📁 Contexto"])
    # O contexto vem primeiro porque a conversa depende da seleção.
    with aba_contexto:
        contexto = desenhar_contexto()
    with aba_conversa:
        coluna_chat, coluna_equipe = st.columns([2, 1], gap="large")
        with coluna_chat:
            desenhar_conversa(config, contexto, equipe_completa)
        # Desenhada por último para já mostrar a resposta desta rodada.
        with coluna_equipe:
            desenhar_equipe()


if __name__ == "__main__":
    main()
