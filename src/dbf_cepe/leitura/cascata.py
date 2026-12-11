"""Leitura em cascata: cada ato do caderno passa pelo critério de aprovação
(leitura/criterio.py); o que reprova é relido no nível seguinte, até algum aprovar.

    nível 1  leitura atual do separador (ordem do PDF, fecho atual)    -> 2020 em diante
    nível 2  ordem do PDF, aceitando o fecho de até 2010                -> 2010 e antes
    nível 3  leitura por coluna (separador.linhas_por_coluna), os dois  -> 2012 a jun/2019
             fechos aceitos                                                e páginas de 2026
                                                                           com colunas fora
                                                                           de ordem

O ato aprovado no nível 1 sai exatamente como o separador o entrega, com uma exceção: o
decreto da DBF aprovado no nível 1 ou 2 com um trecho de outro ato no meio (bloco contínuo
que a leitura por coluna põe fora dele; ver `trecho_intruso`) sai com o texto da leitura
por coluna e um aviso; e o decreto da DBF aprovado no nível 1 ou 2 cuja leitura por coluna também
aprova, mas diverge dele, vai para revisão manual (`_conferido_com_a_coluna`). Um ato aprovado num
nível de recuperação sai com o texto desse
nível e um aviso. O ato que nenhum nível aprova continua na lista, com
`nivel_de_leitura=None`, os motivos em `reprovacao` e um aviso: ele vai para revisão
manual, não para pendentes.

Cada nível é um `Nivel` com a função `reler(caminho, ato)`, que devolve uma nova leitura
do mesmo ato (ou None, se ele não achar o ato). O texto do caderno de cada nível é lido
uma vez por caderno (`_texto_do_caderno`, com cache).
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from dbf_cepe.leitura.criterio import da_dbf, motivos_de_reprovacao
from dbf_cepe.leitura.separador import (
    AtoSeparado,
    ErroSeparacao,
    ResultadoSeparacao,
    ler_caderno,
    separar_caderno,
    separar_texto,
)
from dbf_cepe.regras.especies import Especie

AVISO_DE_REPROVACAO = "reprovado no critério de leitura ({motivos}) em todos os níveis; revisão manual"
AVISO_DE_RECUPERACAO = "lido no nível {numero} ({descricao}): a leitura atual reprovou ({motivos}); confira o texto"


@dataclass(frozen=True)
class Nivel:
    numero: int
    descricao: str
    # Relê o ato reprovado no nível anterior; None = este nível não achou o ato.
    reler: Callable[[Path, AtoSeparado], AtoSeparado | None]
    # O fecho de outra época (Especie.fechos_anteriores) conta como fecho no critério.
    aceita_fechos_anteriores: bool = False


# ----------------------------------------------------------------------------
# Releituras
# ----------------------------------------------------------------------------

_CACHE: dict[tuple[str, bool], tuple[int, str, list[int]]] = {}
_TAMANHO_DO_CACHE = 4


def _texto_do_caderno(caminho: Path, por_coluna: bool) -> tuple[str, list[int]]:
    """Texto do caderno (na ordem do PDF ou por coluna), lido uma vez por caderno."""
    caminho = Path(caminho)
    chave = (str(caminho.resolve()), por_coluna)
    versao = caminho.stat().st_mtime_ns
    guardado = _CACHE.get(chave)
    if guardado is not None and guardado[0] == versao:
        return guardado[1], guardado[2]
    texto, inicios, _, _ = ler_caderno(caminho, por_coluna)
    if len(_CACHE) >= _TAMANHO_DO_CACHE:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[chave] = (versao, texto, inicios)
    return texto, inicios


def com_fechos_anteriores(especie: Especie) -> Especie:
    """A espécie com o fecho atual OU um dos anteriores (para o separador achar o fim do
    ato de outra época)."""
    if especie.fecho is None or not especie.fechos_anteriores:
        return especie
    padroes = [especie.fecho, *especie.fechos_anteriores]
    fecho = re.compile("|".join(f"(?:{p.pattern})" for p in padroes), re.IGNORECASE)
    return replace(especie, fecho=fecho)


# Palavras do início do ato comparadas para escolher entre atos de mesmo número.
PALAVRAS_DA_ABERTURA = 15


def _mesmo_ato(atos: list[AtoSeparado], original: AtoSeparado) -> AtoSeparado | None:
    """O ato de mesmo número na releitura; havendo mais de um (número repetido no caderno),
    o que começa na página mais próxima da original e, na mesma página, o de início mais
    parecido (em 2011 a DBM numerava cada série de editais à parte: no caderno de
    14/06/2011, página 15, há um "EDITAL DE RENOVAÇÃO" e um "EDITAL DE CREDENCIAMENTO
    PRODEAUTO", ambos 007/2011)."""
    candidatos = [a for a in atos if a.especie.nome == original.especie.nome and a.numero == original.numero]
    if not candidatos:
        return None
    abertura = _PALAVRA.findall(original.texto.casefold())[:PALAVRAS_DA_ABERTURA]

    def distancia(a: AtoSeparado) -> tuple[int, float]:
        inicio = _PALAVRA.findall(a.texto.casefold())[:PALAVRAS_DA_ABERTURA]
        return abs(a.pagina_inicial - original.pagina_inicial), -SequenceMatcher(None, abertura, inicio).ratio()

    return min(candidatos, key=distancia)


def _reler(caminho: Path, ato: AtoSeparado, por_coluna: bool) -> AtoSeparado | None:
    try:
        texto, inicios = _texto_do_caderno(caminho, por_coluna)
    except (ErroSeparacao, OSError):
        return None  # o caderno não pôde ser relido: este nível não acha o ato
    atos, _ = separar_texto(texto, inicios, (com_fechos_anteriores(ato.especie),))
    relido = _mesmo_ato(atos, ato)
    if relido is None:
        return None
    # O resto do pipeline continua vendo a espécie original e os dados da publicação.
    return replace(
        relido, especie=ato.especie, data_publicacao=ato.data_publicacao, caderno=ato.caderno,
        marcado_como_republicacao=ato.marcado_como_republicacao,
    )


def _reler_com_fecho_antigo(caminho: Path, ato: AtoSeparado) -> AtoSeparado | None:
    return _reler(caminho, ato, por_coluna=False)


def _reler_por_coluna(caminho: Path, ato: AtoSeparado) -> AtoSeparado | None:
    return _reler(caminho, ato, por_coluna=True)


# Níveis de recuperação, em ordem. O nível 1 é a própria leitura do separador.
NIVEIS: tuple[Nivel, ...] = (
    Nivel(2, "fecho de até 2010", _reler_com_fecho_antigo, aceita_fechos_anteriores=True),
    Nivel(3, "leitura por coluna", _reler_por_coluna, aceita_fechos_anteriores=True),
)


# ----------------------------------------------------------------------------
# Cascata
# ----------------------------------------------------------------------------


# ----------------------------------------------------------------------------
# Trecho de outro ato (intruso)
# ----------------------------------------------------------------------------

# Um decreto aprovado no critério ainda pode ter, no meio, um trecho de outro ato que o PDF
# guarda fora de ordem (ex.: Decreto 35.173/2010, com a "PLANILHA DE CÁLCULO ANALÍTICO" de
# outro ato entre as páginas 8 e 9; Decreto 48.719/2020, com um aviso da Casa Civil). O
# critério não vê: fecho e abertura estão certos. A leitura por coluna põe o trecho no lugar.
# Medição de 13/11/2026 (3.868 decretos, 2010 a 2026): 10 decretos da DBF, todos intrusos
# de verdade; nos demais, as duas leituras são iguais ou diferem de outro jeito.
MIN_PALAVRAS_DO_INTRUSO = 30
MAX_OUTRAS_DIFERENCAS = 5  # palavras diferentes fora do trecho intruso
MAX_COINCIDENCIA = 2  # palavras iguais por acaso no meio do trecho intruso (ver _blocos_diferentes)
AVISO_DE_INTRUSO = (
    "trecho de outro ato removido ({quantas} palavras, lido por coluna): \"{inicio}...\"; confira o texto"
)
_PALAVRA = re.compile(r"\w+")


def _blocos_diferentes(a: list[str], b: list[str]) -> list[tuple[int, int, int]]:
    """As diferenças entre as duas listas de palavras, agrupadas em blocos: (início e fim no
    texto aceito, palavras da leitura por coluna no bloco). Diferenças separadas por até
    MAX_COINCIDENCIA palavras iguais formam um bloco só: a comparação pode "achar" no meio do
    trecho de outro ato uma palavra que coincide com o decreto (o "5" de "5.811.272,00" no
    Decreto 35.629/2010) e partir o trecho em dois."""
    blocos: list[list[int]] = []
    aberto = False
    for etiqueta, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if etiqueta == "equal":
            aberto = aberto and i2 - i1 <= MAX_COINCIDENCIA
        elif aberto:
            blocos[-1][1] = i2
            blocos[-1][2] += j2 - j1
        else:
            blocos.append([i1, i2, j2 - j1])
            aberto = True
    return [(inicio, fim, no_lugar) for inicio, fim, no_lugar in blocos]


def trecho_intruso(aceito: str, por_coluna: str) -> str | None:
    """O trecho (palavras) que só existe no texto aceito, se for um bloco contínuo de pelo
    menos MIN_PALAVRAS_DO_INTRUSO palavras e o resto dos dois textos for igual (até
    MAX_OUTRAS_DIFERENCAS palavras de diferença); senão None. O bloco pode estar no lugar de
    umas poucas palavras da leitura por coluna (ex.: o número da página, no Decreto
    35.503/2010): elas entram na conta das outras diferenças."""
    a, b = _PALAVRA.findall(aceito.casefold()), _PALAVRA.findall(por_coluna.casefold())
    blocos = _blocos_diferentes(a, b)
    if not blocos:
        return None
    maior = max(blocos, key=lambda bloco: bloco[1] - bloco[0])
    if maior[1] - maior[0] < MIN_PALAVRAS_DO_INTRUSO:
        return None
    resto = maior[2] + sum(max(fim - inicio, no_lugar) for inicio, fim, no_lugar in blocos if (inicio, fim, no_lugar) != maior)
    if resto > MAX_OUTRAS_DIFERENCAS:
        return None
    return " ".join(_PALAVRA.findall(aceito)[maior[0]:maior[1]])


def _sem_intruso(ato: AtoSeparado, caminho: Path, e_da_dbf: bool) -> AtoSeparado:
    """O ato aprovado, ou a leitura por coluna dele se o aprovado tiver um trecho intruso."""
    relido = _reler_por_coluna(caminho, ato)
    if relido is None or motivos_de_reprovacao(relido, e_da_dbf, True):
        return ato
    trecho = trecho_intruso(ato.texto, relido.texto)
    if trecho is None:
        return ato
    aviso = AVISO_DE_INTRUSO.format(quantas=len(trecho.split()), inicio=" ".join(trecho.split()[:10]))
    anteriores = tuple(a for a in ato.avisos if a.startswith("lido no nível"))
    return replace(relido, nivel_de_leitura=3, avisos=(*relido.avisos, *anteriores, aviso))


# ----------------------------------------------------------------------------
# Leituras divergentes
# ----------------------------------------------------------------------------

# O ato da DBF aprovado no nível 1 ou 2 ainda pode ter o texto misturado com o de um ato
# vizinho da mesma página sem que o critério perceba (um fecho só, um "DECRETA:", nenhum outro
# cabeçalho): em novembro de 2011, os Decretos 37.487 e 37.489 trocaram listas de produtos entre
# si e o 37.359 perdeu a sua. Quando a leitura por coluna também aprova e as duas divergem
# além deste limite (proporção de palavras iguais), nenhuma das duas é escolhida: a leitura por
# coluna também erra (Decreto 37.144/2011, que ela junta a outro decreto). O ato vai para
# revisão manual. Decisão de 03/12/2026. Se a base já tem o decreto, ela decide: vale a leitura
# que confere com o arquivo da base (pipeline/relatorio.py; decisão de 07/12/2026).
SIMILARIDADE_MINIMA_ENTRE_LEITURAS = 0.95
LEITURAS_DIVERGENTES = "leituras divergentes"
AVISO_DE_DIVERGENCIA = (
    "a leitura do nível {nivel} e a leitura por coluna aprovam, mas divergem ({similaridade:.0%} de palavras "
    "iguais): uma delas misturou o texto com o de outro ato; revisão manual"
)


# Regra da numeração (decisão de 09/12/2026, Decreto 37.625/2011): das duas leituras
# divergentes, vale sozinha a única cujos artigos vêm em sequência (1, 2, 3... sem pular nem
# repetir) e cujas palavras estão, nesta proporção, na outra leitura: é a versão limpa contida
# na versão misturada (no 37.625, a leitura normal emendou os artigos 9 a 18 de outro decreto
# aos artigos 1 a 3 e perdeu os artigos 4 e 5). Medição nos 16 casos de leituras divergentes
# de 2011 a 2018: decide só o 37.625 e o 36.810, os dois certos; nos demais, as duas leituras
# têm numeração em sequência ou nenhuma, ou a limpa não está contida (41.062, 45.629 a 45.633,
# de 71% a 86%), e o ato continua em revisão manual.
PROPORCAO_MINIMA_DA_LEITURA_CONTIDA = 0.90
_ARTIGO = re.compile(r"^\s*Art\.?\s*(\d+)", re.MULTILINE)


def artigos_em_sequencia(texto: str) -> bool:
    """O texto tem artigos (no começo da linha) numerados 1, 2, 3... sem pular nem repetir."""
    numeros = [int(n) for n in _ARTIGO.findall(texto)]
    return bool(numeros) and numeros == list(range(1, len(numeros) + 1))


def proporcao_contida(texto: str, outro: str) -> float:
    """Proporção das palavras de `texto` que aparecem, na mesma ordem, em `outro` (0 a 1)."""
    palavras = _PALAVRA.findall(texto.casefold())
    if not palavras:
        return 0.0
    blocos = SequenceMatcher(None, palavras, _PALAVRA.findall(outro.casefold()), autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocos) / len(palavras)


def leitura_pela_numeracao(normal: str, por_coluna: str) -> str | None:
    """"normal" ou "coluna" pela regra da numeração (`PROPORCAO_MINIMA_DA_LEITURA_CONTIDA`), ou
    None se ela não decide."""
    limpas = {k: t for k, t in (("normal", normal), ("coluna", por_coluna)) if artigos_em_sequencia(t)}
    if len(limpas) != 1:
        return None
    ((escolhida, limpa),) = limpas.items()
    outra = por_coluna if escolhida == "normal" else normal
    return escolhida if proporcao_contida(limpa, outra) >= PROPORCAO_MINIMA_DA_LEITURA_CONTIDA else None


AVISO_PELA_NUMERACAO = (
    "leituras divergentes ({similaridade:.0%} de palavras iguais): vale a {escolhida}, a única com os artigos em "
    "sequência e contida na outra"
)


def similaridade_entre_leituras(a: str, b: str) -> float:
    """Proporção de palavras iguais entre dois textos (0 a 1)."""
    return SequenceMatcher(None, _PALAVRA.findall(a.casefold()), _PALAVRA.findall(b.casefold()), autojunk=False).ratio()


def _conferido_com_a_coluna(ato: AtoSeparado, caminho: Path, e_da_dbf: bool) -> AtoSeparado:
    """O ato da DBF aprovado no nível 1 ou 2, ou o mesmo ato marcado para revisão manual se a
    leitura por coluna também aprova e diverge dele (`SIMILARIDADE_MINIMA_ENTRE_LEITURAS`)."""
    if ato.nivel_de_leitura not in (1, 2):
        return ato
    relido = _reler_por_coluna(caminho, ato)
    if relido is None or motivos_de_reprovacao(relido, e_da_dbf, True):
        return ato
    similaridade = similaridade_entre_leituras(ato.texto, relido.texto)
    if similaridade >= SIMILARIDADE_MINIMA_ENTRE_LEITURAS:
        return ato
    escolhida = leitura_pela_numeracao(ato.texto, relido.texto)
    if escolhida == "normal":
        return replace(ato, avisos=(*ato.avisos, AVISO_PELA_NUMERACAO.format(
            escolhida=f"leitura do nível {ato.nivel_de_leitura}", similaridade=similaridade)))
    if escolhida == "coluna":
        return replace(relido, nivel_de_leitura=3, avisos=(*ato.avisos, AVISO_PELA_NUMERACAO.format(
            escolhida="leitura por coluna", similaridade=similaridade)))
    aviso = AVISO_DE_DIVERGENCIA.format(nivel=ato.nivel_de_leitura, similaridade=similaridade)
    return replace(ato, nivel_de_leitura=None, reprovacao=(LEITURAS_DIVERGENTES,), avisos=(*ato.avisos, aviso),
                   leitura_por_coluna=relido.texto)


# ----------------------------------------------------------------------------
# Cascata
# ----------------------------------------------------------------------------


def avaliar(ato: AtoSeparado, niveis: tuple[Nivel, ...], caminho: Path) -> AtoSeparado:
    """O ato aprovado no primeiro nível que o aceitar, ou o ato do nível 1 marcado como
    reprovado (com os motivos do nível 1). O decreto da DBF aprovado no nível 1 ou 2 ainda
    passa pela conferência do trecho intruso (`_sem_intruso`) e pela das leituras divergentes
    (`_conferido_com_a_coluna`)."""
    e_da_dbf = da_dbf(ato)
    motivos = motivos_de_reprovacao(ato, e_da_dbf)
    if not motivos:
        return _conferido_com_a_coluna(_sem_intruso(ato, caminho, e_da_dbf), caminho, e_da_dbf) if e_da_dbf else ato
    for nivel in niveis:
        relido = nivel.reler(caminho, ato)
        if (
            relido is not None
            and relido.numero == ato.numero
            and not motivos_de_reprovacao(relido, e_da_dbf, nivel.aceita_fechos_anteriores)
        ):
            aviso = AVISO_DE_RECUPERACAO.format(
                numero=nivel.numero, descricao=nivel.descricao, motivos=", ".join(motivos)
            )
            aprovado = replace(relido, nivel_de_leitura=nivel.numero, avisos=(*relido.avisos, aviso))
            if not e_da_dbf:
                return aprovado
            return _conferido_com_a_coluna(_sem_intruso(aprovado, caminho, e_da_dbf), caminho, e_da_dbf)
    aviso = AVISO_DE_REPROVACAO.format(motivos=", ".join(motivos))
    return replace(ato, nivel_de_leitura=None, reprovacao=tuple(motivos), avisos=(*ato.avisos, aviso))


def aplicar_cascata(
    resultado: ResultadoSeparacao, caminho: Path, niveis: tuple[Nivel, ...] | None = None
) -> ResultadoSeparacao:
    """Passa cada ato já separado do caderno `caminho` pelo critério e pelos níveis."""
    escolhidos = NIVEIS if niveis is None else niveis
    return replace(resultado, atos=tuple(avaliar(ato, escolhidos, caminho) for ato in resultado.atos))


def separar_em_cascata(
    caminho: Path,
    especies: tuple[Especie, ...] | None = None,
    niveis: tuple[Nivel, ...] | None = None,
) -> ResultadoSeparacao:
    """Como `separador.separar_caderno`, mas cada ato passa pelo critério e pelos níveis
    de recuperação."""
    return aplicar_cascata(separar_caderno(caminho, especies), caminho, niveis)
