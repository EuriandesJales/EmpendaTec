"""Criação do modelo de IA com a chave do próprio usuário (BYOK).

`app.py` coleta a configuração na barra lateral e `crew.py` usa o modelo
criado aqui. Também traduz erros técnicos em mensagens seguras.
"""

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from crewai import LLM
from crewai.llms.base_llm import BaseLLM

TEMPO_LIMITE_SEGUNDOS = 120
ENDERECOS_LOCAIS = ("localhost", "127.0.0.1", "::1")
PROVEDORES_LOCAIS = ("ollama", "ollama_chat", "hosted_vllm")

# Servidores locais ignoram a chave, mas o cliente exige um texto qualquer.
CHAVE_PARA_SERVIDOR_LOCAL = "sem-chave"

MENSAGENS_POR_STATUS = {
    400: "O provedor recusou o pedido. Confira o nome do modelo.",
    401: "Chave de API recusada. Confira a chave na barra lateral.",
    403: "Sua chave não tem permissão para usar este modelo.",
    404: "Modelo ou endereço não encontrado. Confira o provedor/modelo.",
    408: "O provedor demorou demais para responder. Tente de novo.",
    413: "O pedido ficou grande demais. Selecione menos arquivos.",
    429: "Limite de uso ou de crédito atingido no provedor. Tente mais tarde.",
}


class ErroConfiguracao(ValueError):
    """Configuração incompleta, com mensagem segura para o usuário."""


@dataclass(frozen=True)
class ConfigLLM:
    """Dados do modelo informados na sessão atual.

    A chave fica fora do `repr` para não aparecer em logs ou tracebacks.
    """

    modelo: str
    api_key: str = field(default="", repr=False)
    base_url: str = ""


def criar_llm(config: ConfigLLM) -> BaseLLM:
    """Cria o modelo do CrewAI sem gravar a chave em lugar nenhum.

    Argumentos:
        config: Modelo, chave e endereço opcional.

    Retorna:
        O modelo pronto para os agentes.

    Exceções:
        ErroConfiguracao: Se faltar dado ou o provedor não for suportado.
    """
    modelo = config.modelo.strip()
    base_url = config.base_url.strip()
    provedor, _, nome = modelo.partition("/")
    if not provedor or not nome:
        raise ErroConfiguracao("Informe o modelo no formato provedor/modelo.")
    if base_url and not base_url.startswith(("http://", "https://")):
        raise ErroConfiguracao("O endereço precisa começar com http:// ou https://.")
    try:
        return LLM(
            model=modelo,
            api_key=_escolher_chave(config.api_key.strip(), provedor, base_url),
            # None faz o cliente usar o endereço oficial do provedor. Uma
            # string vazia seria tratada como endereço e quebraria a conexão.
            base_url=base_url or None,
            timeout=TEMPO_LIMITE_SEGUNDOS,
        )
    except ImportError as erro:
        raise ErroConfiguracao(
            "Modelo não reconhecido. Confira o nome ou use openai/<modelo> com o "
            "endereço de um serviço compatível com OpenAI."
        ) from erro


def _escolher_chave(chave: str, provedor: str, base_url: str) -> str:
    if chave:
        return chave
    if base_url:
        eh_local = urlsplit(base_url).hostname in ENDERECOS_LOCAIS
    else:
        eh_local = provedor.lower() in PROVEDORES_LOCAIS
    if eh_local:
        return CHAVE_PARA_SERVIDOR_LOCAL
    # Sem esta trava, o CrewAI usaria em silêncio uma chave das variáveis de
    # ambiente do computador, talvez de outro projeto ou de outra pessoa.
    raise ErroConfiguracao("Informe sua chave de API na barra lateral.")


def descrever_erro(erro: BaseException) -> str:
    """Traduz um erro técnico sem expor chave, endereço ou traceback.

    O texto original nunca é repassado, porque alguns provedores devolvem
    parte da chave dentro da mensagem de erro.

    Argumentos:
        erro: Exceção capturada durante a execução.

    Retorna:
        Mensagem curta para `st.error`.
    """
    atual: BaseException | None = erro
    # O CrewAI embrulha o erro do provedor, então é preciso olhar as causas.
    while atual is not None:
        if isinstance(atual, ErroConfiguracao):
            return str(atual)
        status = getattr(atual, "status_code", None)
        if status in MENSAGENS_POR_STATUS:
            return MENSAGENS_POR_STATUS[status]
        nome = type(atual).__name__.lower()
        if "timeout" in nome:
            return MENSAGENS_POR_STATUS[408]
        if "connection" in nome:
            return "Não foi possível conectar ao provedor. Confira a internet."
        atual = atual.__cause__ or atual.__context__
    return (
        "Não foi possível concluir o pedido. Tente de novo em instantes. "
        f"(Tipo do erro: {type(erro).__name__})"
    )
