"""Leitura segura dos arquivos de contexto (.csv e .md).

Recebe arquivos da pasta `dados/` ou anexos em memória, valida, calcula os
preços de `produtos.csv` com `Decimal` e monta o texto que `crew.py` envia ao
modelo. Este módulo nunca escreve em disco.
"""

import csv
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

EXTENSOES_ACEITAS = (".csv", ".md")
MAX_BYTES_ARQUIVO = 1_000_000
MAX_LINHAS_CSV = 200
MAX_CARACTERES_ARQUIVO = 12_000
MAX_CARACTERES_TOTAL_CONTEXTO = 30_000
# Um número maior que isso estoura a precisão do Decimal e derrubaria o app.
MAX_CARACTERES_NUMERO = 12

ORIGEM_DISCO = "DISCO"
ORIGEM_ANEXO = "ANEXO"

COLUNAS_PRODUTOS = (
    "produto",
    "categoria",
    "qtd_estoque",
    "preco_compra",
    "tipo_lucro",
    "lucro_pct",
)
COLUNAS_CALCULADAS = (
    "preco_venda",
    "lucro_unit",
    "margem_pct",
    "markup_pct",
    "valor_estoque",
)

CENTAVOS = Decimal("0.01")
CEM = Decimal("100")

# "1.234,56", "1.234" e "12,50". O ponto só vale como milhar em grupos de três.
NUMERO_PTBR = re.compile(r"-?([0-9]{1,3}(\.[0-9]{3})+|[0-9]+)(,[0-9]+)?")
NUMERO_COM_PONTO = re.compile(r"-?[0-9]+\.[0-9]+")
TAG_CONTEXTO = re.compile(r"<(?=\s*/?\s*dados_contexto)", re.IGNORECASE)


class ErroArquivo(ValueError):
    """Arquivo recusado, com mensagem segura para mostrar ao usuário."""


@dataclass(frozen=True)
class ArquivoContexto:
    """Arquivo já validado, pronto para a prévia e para o prompt.

    Atributos:
        origem: `DISCO` ou `ANEXO`.
        nome: Nome do arquivo, sem caminho.
        tipo: `csv` ou `md`.
        conteudo: Texto neutralizado e limitado, usado no prompt.
        linhas: Quantidade de linhas de dados (CSV) ou de texto (MD).
        tabela: Linhas do CSV para a prévia; vazia em `.md`.
        avisos: Problemas encontrados que não impedem o uso.
        vazio: Verdadeiro quando só há cabeçalho ou esqueleto.
        cortado: Verdadeiro quando parte do arquivo ficou de fora.
    """

    origem: str
    nome: str
    tipo: str
    conteudo: str
    linhas: int
    tabela: list[dict[str, str]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    vazio: bool = False
    cortado: bool = False

    @property
    def rotulo(self) -> str:
        """Nome com a origem, para distinguir arquivos de mesmo nome."""
        return f"[{self.origem}] {self.nome}"


@dataclass(frozen=True)
class ResultadoLeitura:
    """Arquivos aceitos e mensagens sobre os que foram recusados."""

    arquivos: list[ArquivoContexto]
    erros: list[str]


@dataclass
class TabelaLida:
    """Resultado da leitura de um CSV."""

    colunas: list[str] = field(default_factory=list)
    linhas: list[dict[str, str]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    cortada: bool = False


@dataclass(frozen=True)
class ContextoMontado:
    """Texto final do contexto e os números exibidos na interface."""

    texto: str = ""
    qtd_arquivos: int = 0
    linhas: int = 0
    avisos: list[str] = field(default_factory=list)
    tem_numeros: bool = False

    @property
    def caracteres(self) -> int:
        """Total de caracteres que entram no prompt."""
        return len(self.texto)


@dataclass(frozen=True)
class PrecoCalculado:
    """Resultado do cálculo de um produto, já com a prova reversa feita."""

    preco_venda: Decimal
    lucro_unit: Decimal
    margem_pct: Decimal
    markup_pct: Decimal


# --- Entrada: disco e anexos -------------------------------------------------


def ler_pasta(pasta: Path) -> ResultadoLeitura:
    """Lê todos os `.csv` e `.md` que estão direto na pasta de dados.

    Argumentos:
        pasta: Pasta `dados/` do projeto.

    Retorna:
        Arquivos aceitos, em ordem alfabética, e os erros por arquivo.
    """
    if not pasta.is_dir():
        return ResultadoLeitura([], ["A pasta dados/ não foi encontrada."])
    arquivos: list[ArquivoContexto] = []
    erros: list[str] = []
    for caminho in sorted(pasta.iterdir()):
        if caminho.suffix.lower() not in EXTENSOES_ACEITAS:
            continue
        try:
            arquivos.append(ler_arquivo_disco(caminho, pasta))
        except ErroArquivo as erro:
            erros.append(str(erro))
    return ResultadoLeitura(arquivos, erros)


def ler_arquivo_disco(caminho: Path, pasta: Path) -> ArquivoContexto:
    """Lê um arquivo, garantindo que ele está mesmo dentro da pasta.

    Argumentos:
        caminho: Arquivo a ler.
        pasta: Pasta permitida.

    Retorna:
        O arquivo validado.

    Exceções:
        ErroArquivo: Se estiver fora da pasta, for ilegível ou inválido.
    """
    # resolve() segue symlinks e "..", então um atalho dentro de dados/ que
    # aponte para outro lugar do computador é recusado aqui.
    if not caminho.resolve().is_relative_to(pasta.resolve()):
        raise ErroArquivo(f"{caminho.name}: fica fora da pasta dados/.")
    try:
        # O tamanho é conferido antes para não carregar um arquivo enorme.
        if caminho.stat().st_size > MAX_BYTES_ARQUIVO:
            raise ErroArquivo(f"{caminho.name}: passa de 1 MB.")
        dados = caminho.read_bytes()
    except OSError as erro:
        raise ErroArquivo(f"{caminho.name}: não foi possível ler.") from erro
    return interpretar_arquivo(ORIGEM_DISCO, caminho.name, dados)


def ler_anexos(anexos: Iterable[tuple[str, bytes]]) -> ResultadoLeitura:
    """Interpreta os anexos da sessão, que existem só em memória.

    Argumentos:
        anexos: Pares de nome e conteúdo em bytes.

    Retorna:
        Anexos aceitos e os erros por arquivo.
    """
    arquivos: list[ArquivoContexto] = []
    erros: list[str] = []
    repeticoes: dict[str, int] = {}
    for nome, dados in anexos:
        repeticoes[nome] = repeticoes.get(nome, 0) + 1
        try:
            arquivo = interpretar_arquivo(
                ORIGEM_ANEXO, nome, dados, copia=repeticoes[nome]
            )
            arquivos.append(arquivo)
        except ErroArquivo as erro:
            erros.append(str(erro))
    return ResultadoLeitura(arquivos, erros)


def interpretar_arquivo(
    origem: str, nome: str, dados: bytes, copia: int = 1
) -> ArquivoContexto:
    """Valida os bytes e converte para `ArquivoContexto`.

    Argumentos:
        origem: `DISCO` ou `ANEXO`.
        nome: Nome original do arquivo.
        dados: Conteúdo em bytes.
        copia: Ordem entre anexos de mesmo nome, para o rótulo ser único.

    Retorna:
        O arquivo pronto para uso.

    Exceções:
        ErroArquivo: Se a extensão, o tamanho ou o conteúdo forem inválidos.
    """
    extensao = Path(nome).suffix.lower()
    if extensao not in EXTENSOES_ACEITAS:
        raise ErroArquivo(f"{nome}: use apenas arquivos .csv ou .md.")
    if len(dados) > MAX_BYTES_ARQUIVO:
        raise ErroArquivo(f"{nome}: passa de 1 MB.")
    texto, avisos = decodificar(nome, dados)
    nome_exibido = nome if copia == 1 else f"{nome} ({copia})"
    if extensao == ".md":
        return _montar_markdown(origem, nome_exibido, texto, avisos)
    eh_produtos = Path(nome).name.lower() == "produtos.csv"
    return _montar_csv(origem, nome_exibido, texto, avisos, eh_produtos)


def decodificar(nome: str, dados: bytes) -> tuple[str, list[str]]:
    """Converte bytes em texto, aceitando UTF-8 e Latin-1.

    Argumentos:
        nome: Nome do arquivo, usado nas mensagens.
        dados: Conteúdo em bytes.

    Retorna:
        O texto e a lista de avisos.

    Exceções:
        ErroArquivo: Se houver byte nulo.
    """
    # Latin-1 aceita qualquer byte. Sem esta trava, um binário renomeado para
    # .csv passaria pelo fallback como se fosse texto.
    if b"\x00" in dados:
        raise ErroArquivo(f"{nome}: não é um arquivo de texto comum. Salve como UTF-8.")
    try:
        return dados.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        aviso = "Arquivo lido como Latin-1. Confira se os acentos estão corretos."
        return dados.decode("latin-1"), [aviso]


# --- Markdown ----------------------------------------------------------------


def _montar_markdown(
    origem: str, nome: str, texto: str, avisos: list[str]
) -> ArquivoContexto:
    linhas = [linha for linha in texto.splitlines() if linha.strip()]
    vazio = all(linha.lstrip().startswith("#") for linha in linhas)
    conteudo, cortado = cortar_texto(neutralizar(texto), MAX_CARACTERES_ARQUIVO)
    if cortado:
        avisos.append(f"Texto cortado em {MAX_CARACTERES_ARQUIVO} caracteres.")
    if not vazio:
        avisos.append("Números em .md não passam pelo cálculo automático.")
    return ArquivoContexto(
        origem=origem,
        nome=nome,
        tipo="md",
        conteudo=conteudo,
        linhas=len(linhas),
        avisos=avisos,
        vazio=vazio,
        cortado=cortado,
    )


# --- CSV ---------------------------------------------------------------------


def _montar_csv(
    origem: str, nome: str, texto: str, avisos: list[str], eh_produtos: bool
) -> ArquivoContexto:
    tabela = ler_tabela(texto)
    avisos.extend(tabela.avisos)
    colunas = tabela.colunas
    if eh_produtos:
        faltando = [coluna for coluna in COLUNAS_PRODUTOS if coluna not in colunas]
        if faltando:
            avisos.append(
                "Cálculo não feito. Faltam as colunas: " + ", ".join(faltando)
            )
        else:
            avisos.extend(calcular_produtos(tabela.linhas))
            colunas = [*colunas, *COLUNAS_CALCULADAS]
    conteudo, cortado = cortar_texto(
        neutralizar(_tabela_para_texto(colunas, tabela.linhas)),
        MAX_CARACTERES_ARQUIVO,
    )
    if cortado:
        avisos.append(f"Tabela cortada em {MAX_CARACTERES_ARQUIVO} caracteres.")
    return ArquivoContexto(
        origem=origem,
        nome=nome,
        tipo="csv",
        conteudo=conteudo,
        linhas=len(tabela.linhas),
        tabela=tabela.linhas,
        avisos=avisos,
        vazio=not tabela.linhas,
        cortado=cortado or tabela.cortada,
    )


def ler_tabela(texto: str) -> TabelaLida:
    """Lê um CSV sem interromper o app quando há linhas com problema.

    Argumentos:
        texto: Conteúdo do arquivo.

    Retorna:
        Colunas, linhas válidas e avisos.
    """
    leitor = csv.reader(
        io.StringIO(texto, newline=""), delimiter=detectar_separador(texto)
    )
    tabela = TabelaLida()
    try:
        for celulas in leitor:
            valores = [celula.strip() for celula in celulas]
            if not any(valores):
                continue
            if len(tabela.linhas) == MAX_LINHAS_CSV:
                tabela.avisos.append(f"Só {MAX_LINHAS_CSV} linhas foram lidas.")
                tabela.cortada = True
                break
            _adicionar_linha(tabela, valores, leitor.line_num)
    except csv.Error:
        tabela.avisos.append(f"Leitura interrompida na linha {leitor.line_num}.")
    if len(set(tabela.colunas)) != len(tabela.colunas):
        tabela.avisos.append("Há colunas com nome repetido; só a última foi mantida.")
        tabela.colunas = list(dict.fromkeys(tabela.colunas))
    return tabela


def _adicionar_linha(tabela: TabelaLida, valores: list[str], numero: int) -> None:
    if not tabela.colunas:
        tabela.colunas = [valor.lower() for valor in valores]
        return
    # Uma vírgula decimal em CSV separado por vírgula cria uma coluna a mais.
    # Aceitar a linha deslocaria os valores sem ninguém notar.
    if len(valores) != len(tabela.colunas):
        tabela.avisos.append(
            f"Linha {numero} ignorada: tem {len(valores)} coluna(s), mas o "
            f"cabeçalho tem {len(tabela.colunas)}."
        )
        return
    tabela.linhas.append(dict(zip(tabela.colunas, valores, strict=True)))


def detectar_separador(texto: str) -> str:
    """Escolhe `;` ou `,` olhando só o cabeçalho.

    As outras linhas não servem: `12,50` tem vírgula sem ser separador.
    """
    cabecalho = next((linha for linha in texto.splitlines() if linha.strip()), "")
    return ";" if ";" in cabecalho else ","


def _tabela_para_texto(colunas: list[str], linhas: list[dict[str, str]]) -> str:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\n")
    escritor.writerow(colunas)
    for linha in linhas:
        escritor.writerow([linha.get(coluna, "") for coluna in colunas])
    return saida.getvalue()


# --- Cálculo de preços -------------------------------------------------------


def converter_decimal(texto: str) -> Decimal | None:
    """Converte número em formato brasileiro, com ou sem `R$` e `%`.

    Usa `Decimal` porque `float` erra centavos (0.1 + 0.2 != 0.3).

    Argumentos:
        texto: Valor digitado, como `R$ 1.234,56` ou `12.50`.

    Retorna:
        O número, ou `None` se o formato não for reconhecido.
    """
    limpo = re.sub(r"R\$|%|\s", "", texto, flags=re.IGNORECASE)
    if NUMERO_PTBR.fullmatch(limpo):
        limpo = limpo.replace(".", "").replace(",", ".")
    elif not NUMERO_COM_PONTO.fullmatch(limpo):
        return None
    return Decimal(limpo) if len(limpo) <= MAX_CARACTERES_NUMERO else None


def calcular_preco(
    custo: Decimal, tipo_lucro: str, lucro_pct: Decimal
) -> PrecoCalculado:
    """Calcula o preço de venda e confere o resultado.

    Argumentos:
        custo: Preço de compra unitário.
        tipo_lucro: `margem` (sobre a venda) ou `markup` (sobre o custo).
        lucro_pct: Percentual de lucro desejado.

    Retorna:
        Preço, lucro, margem e markup.

    Exceções:
        ValueError: Se os valores tornarem o preço impossível ou sem lucro.
    """
    if tipo_lucro not in ("margem", "markup"):
        raise ValueError("preencha tipo_lucro com margem ou markup")
    if custo <= 0:
        raise ValueError("preco_compra precisa ser maior que zero")
    if lucro_pct <= 0:
        raise ValueError("lucro_pct precisa ser maior que zero")
    if tipo_lucro == "margem" and lucro_pct >= CEM:
        # Margem é parte da venda: 100% exigiria custo zero (divisão por zero).
        raise ValueError("margem de 100% ou mais é impossível; talvez seja markup")

    if tipo_lucro == "margem":
        venda = custo / (1 - lucro_pct / CEM)
    else:
        venda = custo * (1 + lucro_pct / CEM)
    venda = _arredondar(venda)
    lucro = venda - custo
    if lucro <= 0:
        raise ValueError("o preço arredondado não cobre o custo")
    # Prova reversa: as taxas saem do preço já arredondado, que é o praticado.
    return PrecoCalculado(
        preco_venda=venda,
        lucro_unit=_arredondar(lucro),
        margem_pct=_arredondar(lucro / venda * CEM),
        markup_pct=_arredondar(lucro / custo * CEM),
    )


def calcular_produtos(linhas: list[dict[str, str]]) -> list[str]:
    """Preenche as colunas calculadas de cada produto.

    Linhas com problema ficam com as colunas calculadas vazias.

    Argumentos:
        linhas: Linhas de `produtos.csv`; são alteradas no lugar.

    Retorna:
        Avisos sobre as linhas não calculadas.
    """
    avisos: list[str] = []
    for linha in linhas:
        linha.update(dict.fromkeys(COLUNAS_CALCULADAS, ""))
        nome = linha["produto"] or "Produto sem nome"
        custo = converter_decimal(linha["preco_compra"])
        lucro_pct = converter_decimal(linha["lucro_pct"])
        if custo is None or lucro_pct is None:
            avisos.append(f"{nome}: preco_compra ou lucro_pct não é um número válido.")
            continue
        try:
            preco = calcular_preco(custo, linha["tipo_lucro"].lower(), lucro_pct)
        except ValueError as erro:
            avisos.append(f"{nome}: {erro}.")
            continue
        linha["preco_venda"] = formatar_decimal(preco.preco_venda)
        linha["lucro_unit"] = formatar_decimal(preco.lucro_unit)
        linha["margem_pct"] = formatar_decimal(preco.margem_pct)
        linha["markup_pct"] = formatar_decimal(preco.markup_pct)
        quantidade = converter_decimal(linha["qtd_estoque"])
        if quantidade is None or quantidade < 0:
            avisos.append(f"{nome}: qtd_estoque inválida; valor_estoque não calculado.")
            continue
        linha["valor_estoque"] = formatar_decimal(_arredondar(quantidade * custo))
    return avisos


def formatar_decimal(valor: Decimal) -> str:
    """Formata com vírgula decimal, como no restante do CSV."""
    return f"{valor:.2f}".replace(".", ",")


def _arredondar(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)


# --- Montagem do contexto ----------------------------------------------------


def neutralizar(texto: str) -> str:
    """Impede que o conteúdo do usuário feche a tag `dados_contexto`.

    Sem isso, um arquivo poderia encerrar o bloco de dados e fazer o texto
    seguinte parecer uma instrução do sistema.
    """
    return TAG_CONTEXTO.sub("&lt;", texto)


def cortar_texto(texto: str, limite: int) -> tuple[str, bool]:
    """Limita o tamanho do texto sem partir palavras ou números.

    Argumentos:
        texto: Texto original.
        limite: Máximo de caracteres.

    Retorna:
        O texto limitado e se houve corte.
    """
    if len(texto) <= limite:
        return texto, False
    corte = texto[:limite]
    # Parar no meio transformaria "1250,00" em "125", um valor falso.
    fim = max(corte.rfind("\n"), 0) or max(corte.rfind(" "), 0)
    return corte[:fim], True


def montar_contexto(arquivos: Iterable[ArquivoContexto]) -> ContextoMontado:
    """Junta os arquivos selecionados respeitando o teto total.

    Argumentos:
        arquivos: Somente os arquivos marcados pelo usuário.

    Retorna:
        O texto delimitado e os números para a interface.
    """
    blocos: list[str] = []
    avisos: list[str] = []
    linhas = 0
    tem_numeros = False
    restante = MAX_CARACTERES_TOTAL_CONTEXTO
    for arquivo in arquivos:
        if arquivo.vazio:
            avisos.append(f"{arquivo.rotulo} está vazio e não foi enviado.")
            continue
        moldura = len(_envolver(arquivo, ""))
        conteudo, cortado = cortar_texto(arquivo.conteudo, max(restante - moldura, 0))
        if not conteudo:
            avisos.append(f"{arquivo.rotulo} ficou de fora: limite total atingido.")
            continue
        if cortado or arquivo.cortado:
            avisos.append(f"{arquivo.rotulo} foi cortado: só uma parte foi enviada.")
        bloco = _envolver(arquivo, conteudo)
        blocos.append(bloco)
        restante -= len(bloco) + 1
        linhas += arquivo.linhas
        tem_numeros = tem_numeros or bool(re.search(r"[0-9]", conteudo))
    return ContextoMontado("\n".join(blocos), len(blocos), linhas, avisos, tem_numeros)


def _envolver(arquivo: ArquivoContexto, conteudo: str) -> str:
    # O nome vem do usuário e fica dentro de um atributo entre aspas.
    rotulo = re.sub(r'[<>"\r\n]', "_", arquivo.rotulo)
    return (
        f'<dados_contexto origem="{rotulo}" tipo="nao_executavel">\n'
        f"{conteudo}\n</dados_contexto>"
    )
