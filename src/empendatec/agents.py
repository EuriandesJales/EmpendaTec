"""Criação dos agentes do CrewAI a partir dos perfis de `prompts.py`."""

from crewai import Agent
from crewai.llms.base_llm import BaseLLM

from empendatec.prompts import PerfilAgente

# Os agentes não usam ferramentas, então uma resposta por tarefa basta. O teto
# baixo evita que um modelo menor entre em repetição e gaste tokens.
MAX_ITERACOES = 3


def criar_agente(perfil: PerfilAgente, llm: BaseLLM) -> Agent:
    """Cria um agente sem ferramentas e sem delegação.

    Argumentos:
        perfil: Papel, objetivo e história do agente.
        llm: Modelo configurado com a chave do usuário.

    Retorna:
        O agente pronto para receber uma tarefa.
    """
    return Agent(
        role=perfil.papel,
        goal=perfil.objetivo,
        backstory=perfil.historia,
        llm=llm,
        # verbose=True imprimiria os dados do negócio no terminal.
        verbose=False,
        allow_delegation=False,
        max_iter=MAX_ITERACOES,
    )
