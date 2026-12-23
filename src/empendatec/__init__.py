"""Pacote do EmpendaTec, assistente multiagente local para MEI/ME.

Este arquivo roda antes de qualquer módulo do pacote, por isso é o lugar de
desligar a telemetria e os logs do CrewAI antes que a biblioteca seja importada.
"""

import logging
import os
import warnings

# Única escrita em os.environ do projeto. O CrewAI só aceita desligar a
# telemetria por variável de ambiente. A chave de API nunca passa por aqui.
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"

# Mesmo com verbose=False, o CrewAI registra no terminal o erro original do
# provedor, que pode conter a chave de API. Ele usa o logger raiz e os próprios.
# O usuário continua vendo o motivo pela mensagem de llm.descrever_erro.
logging.getLogger().addFilter(lambda registro: False)
logging.getLogger("crewai").setLevel(logging.CRITICAL + 1)

# Aviso sobre um recurso que o projeto não usa (retomar execuções salvas) e que
# se repetiria no terminal a cada mensagem.
warnings.filterwarnings("ignore", message="A function callback cannot be saved")
