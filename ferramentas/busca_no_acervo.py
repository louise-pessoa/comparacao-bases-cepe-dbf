"""Etapa 2 da base nova: busca no acervo digitalizado do Diário os decretos da lista da Etapa 1.

A lista é o CSV de ferramentas/citacoes_antigas.py (os decretos de 1999 a 2003 citados pela base).
Para cada decreto que ainda não está na base nova, procura o título dele ("DECRETO Nº 21.959, DE 27
DE DEZEMBRO DE 1999") no OCR dos dias que o lote histórico já leu (dados/historico/AAAA/AAAA-MM:
o PDF do dia, com a imagem de cada página e o texto do OCR invisível por cima, e o .txt). Não usa a
rede: o mês que ainda não foi baixado ou lido fica anotado, para rodar o lote histórico dele.

O decreto achado vira um PDF com o recorte da imagem (um pedaço por coluna e por página, na ordem
de leitura), com o texto do OCR invisível por cima (pesquisável) e a publicação nos metadados, como
os PDFs do lote (decisão de 29/12/2026: no acervo, a imagem é o documento; o texto do OCR, com os
erros dele, só serve para a busca). Vai do título até o fecho ("PALÁCIO DO CAMPO DAS PRINCESAS")
e as assinaturas, parando antes do título seguinte.

Onde procurar: os meses da data citada e o seguinte (a publicação vem depois da data do ato); sem
data, os meses do ano citado ou do intervalo estimado. Achado em mais de um dia (republicação), vale
o mais antigo, e os outros vão para a nota.

Situações (CSV busca_no_acervo.csv, ao lado do registro de publicações):
  - achado: número igual ao citado e fecho encontrado; o recorte fica em "recortes do acervo";
  - achado, a conferir: o fecho não foi encontrado (o recorte pode estar cortado). Nunca vai para a
    base sozinho: confira o recorte e grave à mão, se for o caso;
  - gravado na base: com --executar, o achado vai para a base nova e para o registro, com a origem
    "acervo digitalizado do Diário";
  - não achado no acervo: todos os dias dos meses procurados têm OCR, e o título não apareceu (vai
    para a Etapa 3, a ALEPE);
    o título com um algarismo diferente e a data citada só vai para a nota: pode ser erro do OCR, mas
    quase sempre é o decreto vizinho, do mesmo dia;
  - meses sem OCR: não apareceu, mas há meses (ou dias) sem OCR: rode o lote histórico deles;
  - já na base nova, já no registro, edital (o acervo só é lido para decreto; vai para a ALEPE).

Sem --executar, nada vai para a base: os recortes ficam na pasta local, para conferir na imagem.

Uso (da raiz do repositório):
    python -m ferramentas.busca_no_acervo                 # procura e gera os recortes
    python -m ferramentas.busca_no_acervo --executar      # e grava os achados na base nova
    python -m ferramentas.busca_no_acervo --citacoes dados/base_nova/citacoes_1999_a_2003.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from dbf_cepe import saida
from dbf_cepe.config import ErroConfiguracao, carregar_configuracao
from dbf_cepe.pipeline import citacoes
from dbf_cepe.pipeline.armazenamento import ErroArmazenamento, GravacaoDivergente, armazenar
from dbf_cepe.pipeline.duplicidade import PastaDbfIndisponivel, listar_nomes
from dbf_cepe.pipeline.publicacao import Publicacao, hash_do_texto, ler_do_pdf, metadados
from dbf_cepe.pipeline.registro import GRAVADO, ORIGEM_ACERVO, Entrada, ErroRegistro, Registro
from dbf_cepe.regras.especies import DECRETO
from ferramentas import acervo_ocr
from ferramentas.lote_historico import PASTA_HISTORICO, pasta_do_mes

ULTIMO_MES_DO_ACERVO = date(2003, 12, 1)  # de 2004 em diante, o lote baixa os PDFs (não há imagem)
CADERNO = "PoderExecutivo"
NOME_DOS_RECORTES = "recortes do acervo"
NOME_DO_RELATORIO = "busca_no_acervo.csv"

ACHADO = "achado"
A_CONFERIR = "achado, a conferir"
GRAVADO_NA_BASE = "gravado na base"
NAO_ACHADO = "não achado no acervo"
MESES_SEM_OCR = "meses sem OCR"
JA_NA_BASE = "já na base nova"
JA_NO_REGISTRO = "já no registro"
EDITAL = "edital (buscar na ALEPE)"
ERRO = "erro"

COLUNAS = ("especie", "numero", "ano", "situacao", "publicacao", "caderno", "paginas", "numero_lido",
           "recorte", "outras_publicacoes", "meses_sem_ocr", "nota")

# Do título ao fim. O decreto que traz um regulamento no corpo passa de várias páginas (o do PRODEPE,
# 21.959/1999: 4 páginas, mais de 600 linhas): o limite é só para a ordem de leitura que deu errado.
MAXIMO_DE_PAGINAS = 30
LINHAS_DEPOIS_DO_FECHO = 15  # local, data e assinaturas (o governador e os secretários)
MARGEM = 4.0  # pontos em volta de cada recorte
QUALIDADE_DO_JPEG = 90

_MESES = {
    "JANEIRO": 1, "FEVEREIRO": 2, "MARCO": 3, "ABRIL": 4, "MAIO": 5, "JUNHO": 6, "JULHO": 7, "AGOSTO": 8,
    "SETEMBRO": 9, "OUTUBRO": 10, "NOVEMBRO": 11, "DEZEMBRO": 12,
}
_DATA_DO_TITULO = re.compile(r"\bDE\s+(\d{1,2})\s*[º°O]?\s*DE\s+([A-ZÇ]{4,9})\s+DE\s+(\d{4})", re.IGNORECASE)
_TROCAS = str.maketrans("OoQDCIl|SB$", "00000111585")
# A moldura da página (acervo real, 28/12/1999), que não é de ato nenhum: no alto, o cabeçalho
# ("2  Diário Oficial do Estado de Pernambuco - Poder Executivo  Recife, 28 de dezembro de 1999");
# embaixo, o carimbo que a CEPE pôs em 2005 ("Página do Diário Oficial emitida pela Companhia
# Editora...", "A CEPE atesta a autenticidade...", "NÚMERO DO PROTOCOLO..."). Os dois ocupam a
# largura da página: num recorte, levariam as colunas dos outros atos junto.
_CABECALHO = re.compile(r"Di[áa]rio\s*Oficial|Recife,?\s*\d{1,2}\s*de\s|^\W*\d{1,4}\W*$", re.IGNORECASE)
_RODAPE = re.compile(
    r"atesta|autentic|protocolo|certificad|emitida\s*pela|Companhia\s*Editora|CNPJ|10\.?921\.?252|"
    r"documento\S*\s*data|/20[01]\d\b|^\W*P[áa]gina\b", re.IGNORECASE)
SOBREPOSICAO_DA_COLUNA = 0.3  # da largura do pedaço mais estreito
ALTURA_MINIMA = 4.0  # pontos: abaixo disso, a "linha" é sujeira da digitalização (acervo real: um "5" de 1x3)
_ANO = re.compile(r"\b(?:19|20)\d\d\b")
FAIXA_DO_CABECALHO = 0.06  # da altura da página
FAIXA_DO_RODAPE = 0.88
# O expediente do jornal (o quadro com o governador, os secretários e a CEPE, no pé da página 2).
_EXPEDIENTE = re.compile(r"Composto\s*e\s*Impresso|Companhia\s*Editora|DIRETOR|Assinaturas|EXPEDIENTE|"
                         r"SECRET[ÁA]RIOS?\s*DE\s*ESTADO|SECRET[ÁA]RIA\s*DE\s*IMPRENSA|DIAGRAMA[ÇC][ÃA]O",
                         re.IGNORECASE)


class ErroDeUso(Exception):
    """Opção, configuração ou arquivo que impede a busca."""


# ----------------------------------------------------------------------------
# O que procurar
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Pedido:
    """Um ato da lista da Etapa 1."""
    especie: str
    numero: str
    ano: int | None
    ano_estimado: str
    datas: tuple[date, ...]
    na_base_nova: bool


def _data(texto: str) -> date | None:
    try:
        dia, mes, ano = (int(p) for p in texto.split("/"))
        return date(ano, mes, dia)
    except ValueError:
        return None


def ler_pedidos(caminho: Path) -> list[Pedido]:
    """Os atos do CSV da Etapa 1 (ferramentas/citacoes_antigas.py)."""
    try:
        with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
            linhas = list(csv.DictReader(arquivo, delimiter=";"))
    except OSError as erro:
        raise ErroDeUso(f"Não foi possível ler {caminho}: {erro}. Rode antes: python -m ferramentas.citacoes_antigas") \
            from erro
    faltando = set(citacoes.COLUNAS) - set(linhas[0] if linhas else citacoes.COLUNAS)
    if faltando:
        raise ErroDeUso(f"{caminho} não é o CSV das citações (faltam as colunas {', '.join(sorted(faltando))})")
    pedidos = []
    for linha in linhas:
        datas = tuple(d for d in (_data(t.strip()) for t in linha["data_citada"].split("|") if t.strip()) if d)
        pedidos.append(Pedido(
            linha["especie"], linha["numero"], int(linha["ano"]) if linha["ano"].isdigit() else None,
            linha["ano_estimado"], datas, linha["na_base_nova"] == "sim",
        ))
    return pedidos


def _mes_seguinte(mes: date) -> date:
    return (mes.replace(day=28) + timedelta(days=4)).replace(day=1)


def _meses_de(inicio: date, fim: date) -> list[date]:
    """Os meses de `inicio` a `fim`, inclusive (o primeiro dia de cada um)."""
    meses, atual = [], inicio.replace(day=1)
    while atual <= fim:
        meses.append(atual)
        atual = _mes_seguinte(atual)
    return meses


def meses_a_procurar(pedido: Pedido, de_ano: int = citacoes.DE_ANO_PADRAO,
                     ate_ano: int = citacoes.ATE_ANO_PADRAO) -> list[str]:
    """Os meses (AAAA-MM) onde a publicação pode estar, até o último do acervo (12/2003)."""
    meses: set[date] = set()
    if pedido.datas:
        for data in pedido.datas:  # o mês da data do ato e o seguinte (a publicação vem depois)
            meses.update((data.replace(day=1), _mes_seguinte(data)))
    else:
        anos: set[int] = set()
        if pedido.ano is not None:
            anos.add(pedido.ano)
        intervalo = re.fullmatch(r"\s*(\d{4}|\?)\s+a\s+(\d{4}|\?)\s*", pedido.ano_estimado)
        if intervalo:
            de = int(intervalo.group(1)) if intervalo.group(1) != "?" else de_ano
            ate = int(intervalo.group(2)) if intervalo.group(2) != "?" else ate_ano
            anos.update(range(max(de, de_ano), min(ate, ate_ano) + 1))
        else:
            anos.update(int(a) for a in re.findall(r"\d{4}", pedido.ano_estimado))
        for ano in anos:
            meses.update(_meses_de(date(ano, 1, 1), date(ano, 12, 1)))
    return [f"{m:%Y-%m}" for m in sorted(meses) if m <= ULTIMO_MES_DO_ACERVO]


# ----------------------------------------------------------------------------
# Os títulos de decreto nos dias com OCR
# ----------------------------------------------------------------------------


def normalizar_numero(lido: str) -> str:
    """O número lido pelo OCR só com algarismos ("2l.959" -> "21959")."""
    return re.sub(r"\D", "", lido.translate(_TROCAS))


def data_do_titulo(linha: str) -> date | None:
    achado = _DATA_DO_TITULO.search(linha)
    if achado is None:
        return None
    mes = _MESES.get("".join(c for c in unicodedata.normalize("NFD", achado.group(2).upper())
                             if not unicodedata.combining(c)))
    try:
        return date(int(achado.group(3)), mes, int(achado.group(1))) if mes else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Titulo:
    """Um título de decreto no OCR de um dia."""
    dia: Path  # o PDF do dia
    data: date  # a do caderno
    pagina: int  # base 1
    numero: str  # só algarismos (pode ter erro do OCR)
    lido: str  # como saiu no OCR
    data_do_ato: date | None
    linha: str


def _data_do_dia(pdf: Path) -> date | None:
    try:
        return date(int(pdf.name[:4]), int(pdf.name[4:6]), int(pdf.name[6:8]))
    except ValueError:
        return None


def dias_com_ocr(pasta: Path) -> list[Path]:
    """Os PDFs dos dias com OCR feito na pasta do mês (o PDF e o .txt)."""
    if not pasta.is_dir():
        return []
    return sorted(p for p in pasta.glob(f"*_{CADERNO}.pdf") if p.with_suffix(".txt").is_file() and _data_do_dia(p))


def dias_pendentes(pasta: Path) -> list[str]:
    """As datas baixadas da pasta do mês sem OCR. Sem a pasta, o mês inteiro está pendente."""
    from ferramentas import acervo_sdoe

    if not pasta.is_dir():
        return ["(mês não baixado)"]
    try:
        return acervo_sdoe.dias_sem_ocr(pasta)
    except (OSError, ValueError):
        return ["(não foi possível ler a pasta)"]


def titulos_do_dia(pdf: Path) -> list[Titulo]:
    """Os títulos de decreto no .txt do dia (as páginas vêm separadas por \\f)."""
    data = _data_do_dia(pdf)
    texto = pdf.with_suffix(".txt").read_text(encoding="utf-8")
    titulos = []
    for pagina, conteudo in enumerate(texto.split("\f"), start=1):
        for linha in conteudo.splitlines():
            lido = acervo_ocr.titulo_de_decreto(linha.strip())
            if lido and lido != acervo_ocr.SEM_NUMERO:
                titulos.append(Titulo(pdf, data, pagina, normalizar_numero(lido), lido, data_do_titulo(linha),
                                      linha.strip()))
    return titulos


def _difere_em_um(a: str, b: str) -> bool:
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def achar(pedido: Pedido, titulos: Iterable[Titulo]) -> tuple[list[Titulo], list[Titulo]]:
    """(exatos, próximos): os títulos com o número do pedido, e os com um algarismo diferente cuja
    data do ato é uma das citadas. Do mais antigo ao mais novo.

    O próximo nunca vira recorte (teste com o acervo real, 29/12/2026): os decretos do mesmo dia têm
    números seguidos (21.958 e 21.959, de 27/12/1999), e o próximo é, quase sempre, outro decreto, não
    um erro do OCR. Só vai para a nota, para quem confere."""
    exatos, aproximados = [], []
    for titulo in titulos:
        if titulo.numero == pedido.numero:
            exatos.append(titulo)
        elif pedido.datas and titulo.data_do_ato in pedido.datas and _difere_em_um(titulo.numero, pedido.numero):
            aproximados.append(titulo)
    chave = lambda t: (t.data, t.pagina)  # noqa: E731
    return sorted(exatos, key=chave), sorted(aproximados, key=chave)


# ----------------------------------------------------------------------------
# O recorte do decreto no PDF do dia
# ----------------------------------------------------------------------------


@dataclass
class LinhaDoPdf:
    pagina: int  # índice no PDF do dia (base 0)
    x0: float
    y0: float
    x1: float
    y1: float
    palavras: list[tuple[float, float, float, float, str]] = field(default_factory=list)

    @property
    def texto(self) -> str:
        return " ".join(p[4] for p in self.palavras)


def linhas_do_pdf(documento) -> list[LinhaDoPdf]:
    """As linhas das palavras invisíveis do PDF do dia, na ordem do OCR (a ordem em que foram
    escritas: ferramentas/acervo_ocr.py, montar_pdf). Uma palavra abre linha nova quando fica à
    esquerda da anterior ou não está na mesma altura dela (abaixo, ou no alto da coluna seguinte)."""
    linhas: list[LinhaDoPdf] = []
    for indice, pagina in enumerate(documento):
        da_pagina: list[LinhaDoPdf] = []
        atual: LinhaDoPdf | None = None
        for x0, y0, x1, y1, texto, *_ in pagina.get_text("words", sort=False):
            if atual is not None:
                ax0, ay0, _, ay1, _ = atual.palavras[-1]
                sobreposicao = min(y1, ay1) - max(y0, ay0)
            if atual is None or x0 < ax0 or sobreposicao < 0.5 * min(y1 - y0, ay1 - ay0):
                atual = LinhaDoPdf(indice, x0, y0, x1, y1)
                da_pagina.append(atual)
            atual.palavras.append((x0, y0, x1, y1, texto))
            atual.x0, atual.y0 = min(atual.x0, x0), min(atual.y0, y0)
            atual.x1, atual.y1 = max(atual.x1, x1), max(atual.y1, y1)
        altura = pagina.rect.height
        linhas.extend(linha for linha in da_pagina if not _moldura(linha, altura) and not _sujeira(linha))
    return linhas


def _sujeira(linha: LinhaDoPdf) -> bool:
    """Sem letra nem algarismo ("=", ";", "- :"), ou baixa demais para ser texto."""
    return linha.y1 - linha.y0 < ALTURA_MINIMA or not any(c.isalnum() for c in linha.texto)


def _moldura(linha: LinhaDoPdf, altura: float) -> bool:
    """O cabeçalho no alto da página ou o carimbo da CEPE no pé."""
    if linha.y0 < FAIXA_DO_CABECALHO * altura and _CABECALHO.search(linha.texto):
        return True
    return linha.y1 > FAIXA_DO_RODAPE * altura and bool(_RODAPE.search(linha.texto))


def _texto_corrido(texto: str) -> bool:
    """Linha longa e quase toda em minúsculas: texto de outro ato, não assinatura."""
    letras = [c for c in texto if c.isalpha()]
    return len(texto) > 50 and sum(c.isupper() for c in letras) < 0.5 * max(1, len(letras))


def _carimbo(texto: str) -> bool:
    return bool(acervo_ocr._CARIMBO.search(texto)) or acervo_ocr.CNPJ_DA_CEPE in re.sub(r"\D", "", texto)


def _assinatura(linha: LinhaDoPdf, fecho: LinhaDoPdf, anterior: LinhaDoPdf, data_completa: bool) -> bool:
    """Linha depois do fecho que ainda é do ato: o resto da data do fecho, se ela quebrou de linha
    (até o ano), e então os nomes e os cargos, sem algarismo; tudo na coluna do fecho, logo abaixo
    (acervo real, Decreto 21.961/1999: sem isto, entrava o título "ATOS DO DIA 27 DE DEZEMBRO DE
    1999." e a coluna ao lado)."""
    altura = max(1.0, anterior.y1 - anterior.y0)
    return (
        linha.pagina == fecho.pagina
        and linha.x0 < fecho.x1 and linha.x1 > fecho.x0
        and linha.y0 >= anterior.y0 and linha.y0 - anterior.y1 < 5 * altura
        and (not data_completa or not re.search(r"\d", linha.texto))
        and not _texto_corrido(linha.texto)
    )


def extensao_do_ato(linhas: list[LinhaDoPdf], inicio: int) -> tuple[list[LinhaDoPdf], bool]:
    """As linhas do decreto que começa em `inicio` e se o fecho foi encontrado."""
    fim, fecho, depois, data_completa = inicio + 1, None, 0, False
    for j in range(inicio + 1, len(linhas)):
        if linhas[j].pagina - linhas[inicio].pagina >= MAXIMO_DE_PAGINAS:
            break
        texto = linhas[j].texto
        if acervo_ocr.titulo_de_decreto(texto) is not None:
            break
        if fecho is not None:
            if depois >= LINHAS_DEPOIS_DO_FECHO or not _assinatura(linhas[j], fecho, linhas[fim - 1], data_completa):
                break
            depois += 1
            data_completa = data_completa or bool(_ANO.search(texto))
        elif acervo_ocr._FECHO.search(texto):
            fecho = linhas[j]
            data_completa = bool(_ANO.search(texto))
        fim = j + 1
    return [linha for linha in linhas[inicio:fim] if not _carimbo(linha.texto)], fecho is not None


Grupo = tuple[int, tuple[float, float, float, float], list[LinhaDoPdf]]


def juntar_colunas(grupos: list[Grupo]) -> list[Grupo]:
    """Junta os pedaços seguidos da mesma coluna. A ordem de leitura do OCR parte uma coluna em
    vários pedaços (acervo real, Decreto 21.961/1999: o "RECURSOS DO TESOURO EM R$ 1,00" alinhado à
    direita, a tabela e a coluna dos valores): o pedaço que fica na faixa horizontal do anterior e
    encosta nele (ou o sobrepõe) na vertical é a mesma coluna."""
    juntos: list[tuple[int, list[float], list[LinhaDoPdf]]] = []
    for pagina, caixa, membros in grupos:
        if juntos:
            p, c, m = juntos[-1]
            altura = max(1.0, m[-1].y1 - m[-1].y0)
            sobreposicao = min(caixa[2], c[2]) - max(caixa[0], c[0])
            mais_estreito = min(caixa[2] - caixa[0], c[2] - c[0])
            # Colunas vizinhas se tocam na margem (acervo real: 5 pontos); a mesma coluna se sobrepõe.
            if p == pagina and sobreposicao > SOBREPOSICAO_DA_COLUNA * mais_estreito \
                    and caixa[1] - c[3] < 2 * altura and caixa[3] > c[1]:
                c[0], c[1], c[2], c[3] = min(c[0], caixa[0]), min(c[1], caixa[1]), max(c[2], caixa[2]), max(c[3], caixa[3])
                m.extend(membros)
                continue
        juntos.append((pagina, list(caixa), list(membros)))
    return [(pagina, tuple(caixa), membros) for pagina, caixa, membros in juntos]


def na_sequencia(grupos: list[Grupo]) -> tuple[list[Grupo], list[LinhaDoPdf]]:
    """(os recortes do ato, as linhas deixadas de fora). Na mesma página, a coluna seguinte de um
    ato começa acima de onde a anterior terminou (no alto da página ou debaixo do ato de cima). O
    que começa abaixo dela, numa página com o expediente do jornal (o quadro do governador, dos
    secretários e da CEPE, no pé da página 2: acervo real, Decreto 21.959/1999), é o expediente, e
    fica de fora. Sem o expediente, fica no recorte: pode ser uma tabela do próprio ato."""
    ultima_na_pagina: dict[int, LinhaDoPdf] = {}  # a última linha da sequência, por página
    abaixo: dict[int, list[int]] = {}  # por página, os grupos que começam abaixo dela
    for i, (pagina, caixa, membros) in enumerate(grupos):
        ultima = ultima_na_pagina.get(pagina)
        if ultima is not None and caixa[1] >= ultima.y1 - (ultima.y1 - ultima.y0):
            abaixo.setdefault(pagina, []).append(i)
        else:
            ultima_na_pagina[pagina] = membros[-1]
    tirar = {i for indices in abaixo.values()
             if any(_EXPEDIENTE.search(linha.texto) for k in indices for linha in grupos[k][2])
             for i in indices}
    return [g for i, g in enumerate(grupos) if i not in tirar], [l for i in sorted(tirar) for l in grupos[i][2]]


def segmentos(linhas: list[LinhaDoPdf]) -> list[tuple[int, tuple[float, float, float, float], list[LinhaDoPdf]]]:
    """Um recorte por coluna e por página, na ordem de leitura: começa outro quando a página muda,
    quando a linha sobe (o OCR passou para a coluna seguinte) ou fica fora da coluna atual."""
    grupos: list[tuple[int, list[float], list[LinhaDoPdf]]] = []
    for linha in linhas:
        if grupos:
            pagina, caixa, membros = grupos[-1]
            ultima = membros[-1]
            mesma_coluna = linha.x0 < caixa[2] and linha.x1 > caixa[0]
            if pagina == linha.pagina and mesma_coluna and linha.y0 >= ultima.y0 - (ultima.y1 - ultima.y0):
                caixa[0], caixa[1] = min(caixa[0], linha.x0), min(caixa[1], linha.y0)
                caixa[2], caixa[3] = max(caixa[2], linha.x1), max(caixa[3], linha.y1)
                membros.append(linha)
                continue
        grupos.append((linha.pagina, [linha.x0, linha.y0, linha.x1, linha.y1], [linha]))
    return [(pagina, tuple(caixa), membros) for pagina, caixa, membros in grupos]


@dataclass(frozen=True)
class Recorte:
    texto: str
    paginas: list[int]  # do dia, base 1
    fecho: bool  # se o fecho foi encontrado
    fora: list[str]  # as linhas deixadas de fora (o expediente do jornal)



def gravar_recorte(dia: Path, titulo: Titulo, destino: Path) -> Recorte:
    """Grava em `destino` o PDF do decreto do `titulo`: os recortes da imagem, com o texto do OCR
    invisível por cima."""
    import pymupdf

    with acervo_ocr.TRAVA_DO_PYMUPDF, pymupdf.open(dia) as documento:
        linhas = linhas_do_pdf(documento)
        inicio = next((i for i, linha in enumerate(linhas) if linha.pagina == titulo.pagina - 1
                       and (lido := acervo_ocr.titulo_de_decreto(linha.texto)) not in (None, acervo_ocr.SEM_NUMERO)
                       and normalizar_numero(lido) == titulo.numero), None)
        if inicio is None:
            raise ErroDeUso(f"o título {titulo.lido} não foi achado nas palavras do PDF de {dia.name}")
        do_ato, fecho = extensao_do_ato(linhas, inicio)
        grupos, fora = na_sequencia(juntar_colunas(segmentos(do_ato)))
        fonte = pymupdf.Font("helv")
        with pymupdf.open() as saida_pdf:
            for indice, caixa, membros in grupos:
                origem = documento[indice]
                recorte = (pymupdf.Rect(caixa) + (-MARGEM, -MARGEM, MARGEM, MARGEM)) & origem.rect
                imagem = origem.get_pixmap(clip=recorte, dpi=acervo_ocr.DPI_DO_ACERVO)
                pagina = saida_pdf.new_page(width=recorte.width, height=recorte.height)
                pagina.insert_image(pagina.rect, stream=imagem.tobytes("jpeg", jpg_quality=QUALIDADE_DO_JPEG))
                escrita = pymupdf.TextWriter(pagina.rect)
                for linha in membros:
                    for x0, _y0, x1, y1, texto in linha.palavras:
                        largura_unitaria = fonte.text_length(texto, fontsize=1)
                        if largura_unitaria <= 0:
                            continue
                        escrita.append((x0 - recorte.x0, y1 - recorte.y0), texto, font=fonte,
                                       fontsize=(x1 - x0) / largura_unitaria)
                escrita.write_text(pagina, render_mode=3)  # 3: invisível
            publicacao = Publicacao(titulo.data, dia.name, titulo.pagina)
            saida_pdf.set_metadata({
                "title": DECRETO.nome_arquivo(titulo.numero).removesuffix(".pdf"),
                "subject": ORIGEM_ACERVO + "; confira o texto na imagem",
                "keywords": metadados(publicacao),
                "creator": "comparacao-bases-cepe-dbf (ferramentas/busca_no_acervo.py)",
            })
            destino.parent.mkdir(parents=True, exist_ok=True)
            parcial = destino.with_name(destino.name + ".part")
            saida_pdf.save(parcial, garbage=3, deflate=True)
        os.replace(parcial, destino)
    dentro = [linha for _, _, membros in grupos for linha in membros]
    return Recorte("\n".join(linha.texto for linha in dentro), sorted({linha.pagina + 1 for linha in dentro}), fecho,
                   [linha.texto for linha in fora])


# ----------------------------------------------------------------------------
# A busca
# ----------------------------------------------------------------------------


@dataclass
class Resultado:
    pedido: Pedido
    situacao: str
    titulo: Titulo | None = None
    paginas: list[int] = field(default_factory=list)
    recorte: Path | None = None
    texto: str = ""
    outras: list[Titulo] = field(default_factory=list)
    meses_sem_ocr: list[str] = field(default_factory=list)
    nota: str = ""

    def como_linha(self) -> list[str]:
        t = self.titulo
        return [
            self.pedido.especie, self.pedido.numero, str(self.pedido.ano or self.pedido.ano_estimado or ""),
            self.situacao, f"{t.data:%d/%m/%Y}" if t else "", t.dia.name if t else "",
            ", ".join(map(str, self.paginas)), t.lido if t else "", str(self.recorte or ""),
            " | ".join(f"{o.data:%d/%m/%Y} p. {o.pagina}" for o in self.outras),
            " | ".join(self.meses_sem_ocr), self.nota,
        ]


class Indice:
    """Os títulos de decreto dos meses já lidos (cada mês é lido uma vez)."""

    def __init__(self, historico: Path):
        self.historico = historico
        self._meses: dict[str, tuple[list[Titulo], list[str]]] = {}

    def mes(self, nome: str) -> tuple[list[Titulo], list[str]]:
        """(títulos, pendências) do mês: as pendências são os dias sem OCR."""
        if nome not in self._meses:
            pasta = pasta_do_mes(nome, self.historico)
            titulos = [t for dia in dias_com_ocr(pasta) for t in titulos_do_dia(dia)]
            self._meses[nome] = (titulos, dias_pendentes(pasta))
        return self._meses[nome]


def buscar(pedido: Pedido, indice: Indice, nomes_na_base: set[str], registro: Registro,
           pasta_dos_recortes: Path) -> Resultado:
    if pedido.especie != DECRETO.nome:
        return Resultado(pedido, EDITAL)
    if pedido.na_base_nova or any(DECRETO.e_da_familia(n, pedido.numero) for n in nomes_na_base):
        return Resultado(pedido, JA_NA_BASE)
    if registro.gravadas(DECRETO.nome, pedido.numero, None):
        return Resultado(pedido, JA_NO_REGISTRO)
    titulos: list[Titulo] = []
    sem_ocr: list[str] = []
    for mes in meses_a_procurar(pedido):
        do_mes, pendentes = indice.mes(mes)
        titulos.extend(do_mes)
        if pendentes:
            sem_ocr.append(f"{mes} ({len(pendentes)} dia(s))" if pendentes[0][0].isdigit() else f"{mes} {pendentes[0]}")
    exatos, proximos = achar(pedido, titulos)
    if not exatos:
        nota = ""
        if proximos:
            nota = "com um algarismo diferente, na data citada (outro decreto ou erro do OCR: confira na imagem): " + \
                ", ".join(f"{t.lido} ({t.data:%d/%m/%Y} p. {t.pagina})" for t in proximos)
        return Resultado(pedido, MESES_SEM_OCR if sem_ocr else NAO_ACHADO, meses_sem_ocr=sem_ocr, nota=nota)
    titulo = exatos[0]
    destino = pasta_dos_recortes / DECRETO.nome_arquivo(pedido.numero)
    recorte = gravar_recorte(titulo.dia, titulo, destino)
    notas = []
    if not recorte.fecho:
        notas.append("o fecho (Palácio do Campo das Princesas) não foi encontrado: o recorte pode estar cortado")
    if recorte.fora:
        notas.append(f"o expediente do jornal ficou de fora ({len(recorte.fora)} linha(s), a partir de "
                     f"\"{recorte.fora[0][:40]}\")")
    situacao = ACHADO if recorte.fecho else A_CONFERIR
    return Resultado(pedido, situacao, titulo, recorte.paginas, destino, recorte.texto, exatos[1:], sem_ocr,
                     "; ".join(notas))


def _conferir_recorte(pdf: Path, descricao: str) -> None:
    """No lugar da identificação do texto (o do OCR tem erros): a publicação nos metadados."""
    if ler_do_pdf(pdf) is None:
        raise GravacaoDivergente(f"{descricao} não tem a publicação nos metadados")


def gravar_na_base(resultado: Resultado, pasta_dbf: Path, registro: Registro) -> None:
    """O achado vai para a base nova e para o registro (com a origem). Nunca sobrescreve."""
    titulo = resultado.titulo
    nome = DECRETO.nome_arquivo(resultado.pedido.numero)
    armazenar(resultado.recorte, nome, pasta_dbf, resultado.recorte, conferencia=_conferir_recorte)
    registro.adicionar(Entrada(
        DECRETO.nome, resultado.pedido.numero, None, Publicacao(titulo.data, titulo.dia.name, titulo.pagina),
        hash_do_texto(resultado.texto), nome, GRAVADO, origem=ORIGEM_ACERVO,
    ))
    registro.salvar()
    resultado.situacao = GRAVADO_NA_BASE
    resultado.recorte = pasta_dbf / nome


def gravar_relatorio(resultados: list[Resultado], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_name(destino.name + ".tmp")
    with parcial.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=";")
        escritor.writerow(COLUNAS)
        escritor.writerows(r.como_linha() for r in resultados)
    os.replace(parcial, destino)


def main(argv: list[str] | None = None, historico: Path = PASTA_HISTORICO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--citacoes", type=Path, metavar="CSV",
                        help="o CSV da Etapa 1 (padrão: citacoes_1999_a_2003.csv ao lado do registro)")
    parser.add_argument("--executar", action="store_true",
                        help="grava na base nova os achados (sem isto, só gera os recortes para conferir)")
    args = parser.parse_args(argv)
    try:
        cfg = carregar_configuracao()
        if cfg.pasta_dbf is None:
            raise ErroDeUso("PASTA_DBF não está no .env: aponte a pasta da base nova")
        caminho = args.citacoes or cfg.registro.parent / f"citacoes_{citacoes.DE_ANO_PADRAO}_a_{citacoes.ATE_ANO_PADRAO}.csv"
        pedidos = ler_pedidos(caminho)
        registro = Registro.carregar(cfg.registro)
        if registro.operacao_em_andamento:
            raise ErroDeUso("O registro tem uma operação do lote pela metade: rode o lote antes")
        nomes = listar_nomes(cfg.pasta_dbf, permitir_vazia=True)
    except (ErroDeUso, ErroConfiguracao, ErroRegistro, PastaDbfIndisponivel) as erro:
        saida.imprimir_erro(str(erro))
        return 2
    pasta_dos_recortes = cfg.registro.parent / NOME_DOS_RECORTES
    for nome, base in (("PASTA_DBF", cfg.pasta_dbf), ("PASTA_DBF_REFERENCIA", cfg.pasta_dbf_referencia)):
        if base is not None and pasta_dos_recortes.resolve().is_relative_to(base.resolve()):
            saida.imprimir_erro(f"A pasta dos recortes ({pasta_dos_recortes}) não pode ficar dentro de {nome} ({base})")
            return 2
    indice = Indice(historico)
    resultados: list[Resultado] = []
    falhas = 0
    try:
        for pedido in pedidos:
            try:
                resultado = buscar(pedido, indice, nomes, registro, pasta_dos_recortes)
                if args.executar and resultado.situacao == ACHADO:
                    gravar_na_base(resultado, cfg.pasta_dbf, registro)
            except (ErroDeUso, ErroArmazenamento, OSError, RuntimeError, ValueError) as erro:
                falhas += 1
                resultado = Resultado(pedido, ERRO, nota=f"{type(erro).__name__}: {erro}")
            resultados.append(resultado)
    except KeyboardInterrupt:
        saida.imprimir_erro("Interrompido (Ctrl+C). O que já foi gravado na base está no registro.")
    destino = cfg.registro.parent / NOME_DO_RELATORIO
    gravar_relatorio(resultados, destino)
    contagem: dict[str, int] = {}
    for resultado in resultados:
        contagem[resultado.situacao] = contagem.get(resultado.situacao, 0) + 1
    print(saida.titulo("BUSCA NO ACERVO DIGITALIZADO" + ("" if args.executar else " (nada vai para a base)")))
    for situacao in (GRAVADO_NA_BASE, ACHADO, A_CONFERIR, NAO_ACHADO, MESES_SEM_OCR, EDITAL, JA_NA_BASE, JA_NO_REGISTRO,
                     ERRO):
        if contagem.get(situacao):
            print(f"{contagem[situacao]:5d}  {situacao}")
    if contagem.get(ACHADO) and not args.executar:
        print(f"Confira os recortes em {pasta_dos_recortes} e rode de novo com --executar para gravá-los.")
    if falhas:
        saida.imprimir_aviso(f"{falhas} ato(s) com erro (situação \"erro\"): veja a coluna nota.")
    print(f"Relatório: {destino}")
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
