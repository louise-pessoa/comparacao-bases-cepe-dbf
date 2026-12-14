"""Etapa 1b — separação dos atos de um caderno (PDF completo do dia).

O caderno traz dezenas de atos seguidos (leis, decretos, portarias...). Esta
etapa devolve, para cada espécie pedida (hoje só "Decreto"), um bloco de texto
por ato, do cabeçalho ("DECRETO Nº 60.929, DE 25 DE JUNHO DE 2026.") até o fim
do ato. As etapas seguintes (identificação, duplicidade, normalização) trabalham
sobre esse texto.

Por que separar pelo TEXTO e não por intervalo de páginas: os atos começam e
terminam no meio da página (no caderno de 26/06/2026, os decretos 60.900 e
60.902 dividem a página 8 com outros atos). Cortar por páginas misturaria atos
vizinhos.

Regras:
  - o cabeçalho tem de estar no INÍCIO de uma linha e em maiúsculas (a regex
    vem de `especies.py`); citações como "Decreto nº 21.959, de ..." no corpo
    do texto nunca contam;
  - o ato termina antes do próximo cabeçalho de ato (de qualquer espécie
    conhecida) ou, se não houver anexo, logo depois das assinaturas que
    seguem o fecho da espécie (no decreto, "... Independência do Brasil.").
    Anexos ("ANEXO ÚNICO", "ANEXO I"...) fazem parte do ato e vão até o
    próximo ato;
  - o que é específico da espécie (cabeçalho, fecho, cargo de quem assina,
    frase de abertura do corpo) vem de `especies.py`, nunca daqui;
  - cabeçalhos e rodapés de página do Diário ("Diário Oficial do Estado de
    Pernambuco - Poder Executivo", "Recife, 26 de junho de 2026", "Ano CX ...
    114 - 29") são removidos: não pertencem ao ato;
  - o texto do Diário traz ligaduras seguidas de um espaço espúrio
    ("ﬁ cam", "beneﬁ ciário"); elas são convertidas ("ficam", "beneficiário").
    Com isso, o texto do decreto 60.929 extraído do caderno é idêntico ao do
    PDF avulso da DBF (conferido em teste).

Casos de borda tratados (viram `avisos`, nunca descarte silencioso):
  - cabeçalho no meio de uma linha (não é início de ato, mas pode ser um ato
    colado a outro);
  - cabeçalho sem a abertura do corpo da espécie logo depois (no decreto,
    "A GOVERNADORA/O GOVERNADOR"; pode ser citação);
  - fecho não encontrado (fim do ato estimado pelo próximo ato);
  - mesmo número duas vezes no caderno (republicação "por incorreção");
  - páginas digitalizadas ou com texto ilegível (atos nelas não podem ser vistos sem
    OCR). A página ilegível tem texto, mas a fonte não converte os caracteres para
    Unicode e sai como códigos de controle (`reader._ilegivel`); conta como página sem
    texto, junto com as digitalizadas (`paginas_digitalizadas`), para o aviso e para a
    limpeza não apagar o caderno. O texto dela continua no texto do caderno, como antes
    (decisão de 17/11/2026: nos cadernos de 2010 a 2026 baixados, as 31 páginas assim
    eram balanços de empresas, sem decreto).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import pymupdf

from dbf_cepe.regras import especies as _regras_especies
from dbf_cepe.regras.especies import Especie
from dbf_cepe.regras.regras_atos import (  # uma fonte só
    NAO_E_CABECALHO_DE_TABELA,
    NOMES_DE_MARCADOR,
    limpar_ligaduras,
    limpar_texto,
)
from dbf_cepe.regras.regras_atos import identificar as identificar_atos
from dbf_cepe.leitura.reader import _ilegivel, _pagina_digitalizada

# Linhas de cabeçalho/rodapé de página do Diário Oficial de Pernambuco. Só são
# removidas nas primeiras linhas de cada página (ver LINHAS_DE_TOPO).
_DIA_DA_SEMANA = r"(?:(?:segunda|ter[çc]a|quarta|quinta|sexta)-feira|s[áa]bado|domingo),\s*"
PADROES_TOPO_DE_PAGINA: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\d+\s*[-–]\s*Ano\s+[A-Z]+\b.*$"),  # "8 - Ano CX Ć NÀ 114", "9 – Ano XCIV • Nº 47"
    re.compile(r"^Ano\s+[A-Z]+\b.*[-–]\s*\d+\s*$"),  # "Ano CX Ć NÀ 114 - 9", "Ano XCIV • Nº 47 – 9"
    re.compile(r"^Ano\s+[A-Z]+\s+\S\s+N\S{0,2}\s*\d+\s*$"),  # "Ano XCV • Nº 47" (sem a página)
    # Sem o "Ano": "CX Ć NÀ 31 3" (Extra, páginas ímpares), "CII Ć NÀ 47- 9", "C Ć NÀ 52 - 9"
    re.compile(r"^[A-Z]{1,7}\s+\S\s+N\S{0,2}\s*\d+\s*(?:[-–]\s*)?\d+\s*$"),
    re.compile(r"^Di[aá]rio Oficial do Estado de Pernambuco\b.*$"),
    # "Recife, 26 de junho de 2026", "Recife, 1À de outubro de 2026" (o "º" de "1º" extraído
    # como "À"), "Recife, quinta-feira, 9 de março de 2017", "Recife,9 de setembro de 2015",
    # "Recife, 9 de maio de 2017 - 9" (com a página) e a data com o título do Diário na mesma
    # linha. Uma data terminada em ponto ("Recife, 21 de outubro de 2026.", a data de um ato)
    # NÃO casa.
    re.compile(
        rf"^Recife,\s*(?:{_DIA_DA_SEMANA})?\d{{1,2}}[ºª°À]?\s+de\s+\w+\s+de\s+\d{{4}}"
        r"(?:\s*[-–]\s*\d+|\s+Di[aá]rio\s+Oficial\b.*)?\s*$"
    ),
)
LINHAS_DE_TOPO = 4

# Início do aviso das páginas sem texto (catálogo, relatório e limpeza usam o mesmo).
AVISO_PAGINAS_SEM_TEXTO = "páginas digitalizadas ou com texto ilegível"

# Expediente do Diário: o quadro com governador(a), vice, secretários, preços de
# publicação e endereço da CEPE, impresso uma vez por caderno. Quando ele divide a página
# com um decreto, o texto do quadro entra no meio do decreto (em todos os anos, até 2026).
# Ele é localizado pelas linhas típicas abaixo e removido pela POSIÇÃO: toda linha da
# página que cai dentro do retângulo dessas linhas sai do texto. Só age se a página tiver
# pelo menos `MINIMO_DE_MARCAS_DO_EXPEDIENTE` tipos de marca (de 7), entre eles o nome da CEPE e
# o cargo de governador(a) em linha própria; o rodapé de certificação digital da capa
# ("COMPANHIA EDITORA DE PERNAMBUCO" com o texto da MP 2.200-2) não basta.
MARCAS_DO_EXPEDIENTE: dict[str, re.Pattern[str]] = {
    "governador": re.compile(r"^\s*GOVERNADORA?\s*$"),
    "vice": re.compile(r"^\s*VICE[- ]?GOVERNADORA?\s*$"),
    "secretarios": re.compile(r"^\s*SECRET\S{1,2}RIOS\s+DE\s+ESTADO\s*$"),
    # Em maiúsculas; em 2009, "Companhia Editora de Pernambuco" (caderno de 28/02/2009, p. 3).
    "cepe": re.compile(r"^\s*COMPANHIA\s+EDITORA\s+DE\s+PERNAMBUCO\s*$", re.IGNORECASE),
    "contato": re.compile(r"(?:ouvidoria|cepecom|comercial)@cepe\.com\.br", re.IGNORECASE),
    "diretoria": re.compile(r"^\s*DIRETORA?\s+PRESIDENTE\s*$"),
    # Título do quadro, em maiúsculas (o cabeçalho de página é "Diário Oficial do Estado de
    # Pernambuco - Poder Executivo", em minúsculas, e já sai antes).
    "titulo": re.compile(r"^\s*DI\S{1,2}RIO\s+OFICIAL\s*-\s*PODER\s+EXECUTIVO\s*$"),
}
MINIMO_DE_MARCAS_DO_EXPEDIENTE = 4
_ATE_O_VICE = 3  # linhas entre "GOVERNADOR(A)" e "VICE-GOVERNADOR(A)" no quadro (o nome fica no meio)
# Cargo do quadro, em maiúsculas e sozinho na linha ("SECRETÁRIO DE DEFESA SOCIAL",
# "PROCURADORA-GERAL DO ESTADO"): a lista de secretários pode descer além da última marca.
# O quadro cresce PARA BAIXO (o par governador/vice é sempre o alto do quadro) para incluir
# o BLOCO de um cargo (cargo e nome) colado à borda de baixo (até `_FOLGA_DO_QUADRO` pontos)
# e alinhado à lista de secretários (margem esquerda a até `_ALINHAMENTO_DA_LISTA` pontos).
_CARGO_DO_QUADRO = re.compile(
    r"^\s*(?:SECRET\S{1,2}RI[OA]|PROCURADORA?-GERAL|CHEFE|SUPERINTENDENTE|DIRETORA?|GERENTE|COORDENADORA?)"
    r"\b[^a-zà-ú]*$"
)
_FOLGA_DO_QUADRO = 30.0
# Bloco de cargo ao lado do quadro: cargo e nome, 3 a 4 linhas (em 2009, de 15 a 22 pontos). Um
# bloco mais alto pode ser um ato que começa por um título em maiúsculas ("SECRETARIA DA ...").
_ALTURA_DO_BLOCO_DE_CARGO = 40.0
_TITULO_DO_QUADRO = re.compile(r"^\s*Governo\s+do\s+Estado\s*$")
_ALINHAMENTO_DA_LISTA = 15.0
# Trechos que só existem no expediente: se algum sobrar no texto de um ato (quadro não
# removido), o critério da leitura em cascata reprova o ato (leitura/criterio.py). São
# linhas inteiras em maiúsculas, como no quadro: "Secretários de Estado" e "Diretor
# Presidente da EPTI" no corpo de um decreto não contam.
TRECHO_DO_EXPEDIENTE = re.compile(
    r"^[ \t]*(?:COMPANHIA\s+EDITORA\s+DE\s+PERNAMBUCO|SECRET\S{1,2}RIOS\s+DE\s+ESTADO|DIRETOR\s+PRESIDENTE)[ \t]*$"
    r"|Quaisquer\s+reclama[çc][õo]es\s+sobre\s+mat[ée]rias\s+publicadas",
    re.MULTILINE,
)

# Linha de assinatura: nome em maiúsculas. O cargo de quem assina (no decreto,
# "Governadora do Estado") é da espécie: `Especie.cargo_assinante`.
_LINHA_ASSINATURA = re.compile(r"^[A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ'’.\- ]{2,}$")
# Palavras que nunca aparecem em nome de pessoa: distinguem um título de seção
# ("SECRETARIA DE ADMINISTRAÇÃO", "GOVERNO DO ESTADO...") de uma assinatura.
_PALAVRA_DE_TITULO = re.compile(
    r"\b(?:SECRETARIA|GOVERNO|ESTADO|AG[ÊE]NCIA|FUNDA[ÇC][ÃA]O|DIRETORIA|DEPARTAMENTO|"
    r"INSTITUTO|COMPANHIA|PROCURADORIA|PODER|TRIBUNAL|CONSELHO|ASSEMBLEIA|ATOS?|PORTARIA|"
    r"ANEXO|DECRETO|LEI|EDITAL|AVISO|EXTRATO|DESPACHO|ERRATA|RESOLU[ÇC][ÃA]O)\b"
)
_MAX_PALAVRAS_ASSINATURA = 8
# Nome de pessoa em caixa mista: palavras com inicial maiúscula, ligadas por "de", "da", "e"...
_NOME_EM_CAIXA_MISTA = re.compile(
    r"^[A-ZÀ-Ö][a-zà-ÿ'’.]+(?:\s+(?:d[aeo]s?|e|[A-ZÀ-Ö][a-zà-ÿ'’.]*))+$"
)
_ANEXO = re.compile(r"^ANEXO\b")
_JANELA_ABERTURA = 1500  # caracteres após o cabeçalho para achar a abertura do corpo


# Nome do caderno baixado pela etapa 1: "20260715_ResumoDiario.pdf", "20250916_PoderExecutivoExtra.pdf".
_DATA_NO_NOME = re.compile(r"^(\d{4})(\d{2})(\d{2})_")


def data_do_caderno(nome: str) -> date | None:
    """Data de publicação do caderno, tirada do nome do arquivo (AAAAMMDD_...);
    None se o nome não começar por uma data válida."""
    casamento = _DATA_NO_NOME.match(nome)
    if not casamento:
        return None
    try:
        return date(*(int(parte) for parte in casamento.groups()))
    except ValueError:
        return None


class ErroSeparacao(Exception):
    """O caderno não pôde ser aberto ou lido."""


@dataclass(frozen=True)
class AtoSeparado:
    """Transporte um ato recortado do caderno, com páginas e avisos de leitura."""
    especie: Especie
    numero: str  # sem separador de milhar, ex.: "60929"
    cabecalho: str  # ex.: "DECRETO Nº 60.929, DE 25 DE JUNHO DE 2026"
    texto: str  # texto limpo, uma linha do Diário por linha
    pagina_inicial: int  # base 1
    pagina_final: int
    avisos: tuple[str, ...] = ()
    # Publicação: data do caderno (tirada do nome do arquivo, AAAAMMDD_...) e nome
    # do caderno. None quando o ato não veio de um caderno com data no nome.
    data_publicacao: date | None = None
    caderno: str | None = None
    # Leitura em cascata (leitura/cascata.py): o nível que aprovou o ato (1 = leitura
    # atual) ou None se nenhum aprovou; nesse caso, `reprovacao` diz por quê.
    nivel_de_leitura: int | None = 1
    reprovacao: tuple[str, ...] = ()
    # O caderno traz a marca de republicação ligada a este ato ("(REPUBLICADO POR HAVER
    # SAÍDO COM INCORREÇÃO NO ORIGINAL)" depois das assinaturas), pela mesma regra do
    # catálogo (regras_atos.identificar). A marca fica fora de `texto`.
    marcado_como_republicacao: bool = False
    # Ano e órgão lidos do cabeçalho (`Especie.dados_do_cabecalho`). O ano só entra no nome e
    # na chave do ato quando a espécie o usa (`chave_ano`); o órgão serve ao escopo.
    ano: str | None = None
    orgao: str | None = None
    # Leituras divergentes (leitura/cascata.py): o texto da leitura por coluna, que o relatório
    # compara com o arquivo da base junto com `texto` (a base decide; decisão de 07/12/2026).
    leitura_por_coluna: str | None = None

    @property
    def chave_ano(self) -> str | None:
        """O ano que identifica o ato (None na espécie que não usa ano no nome)."""
        return self.especie.ano_da_chave(self.ano)

    @property
    def nome_padrao(self) -> str | None:
        """'Decreto 60929.pdf', 'Edital 064-2025.pdf'; None se falta o ano que o nome exige."""
        return self.especie.nome_do_ato(self.numero, self.ano)

    @property
    def rotulo(self) -> str:
        """Nome para o log, mesmo sem o ano exigido ('Edital 43 (sem ano)')."""
        return self.especie.rotulo(self.numero, self.ano)


@dataclass(frozen=True)
class ErrataSeparada:
    """Uma errata de decreto ou edital recortada do caderno (fase 5, 01/12/2026). Não tem número
    próprio: `especie`, `numero`, `ano` e `orgao` são os do ATO REFERIDO, lidos do começo dela
    pela mesma regra do catálogo (regras_atos.identificar)."""
    especie: Especie  # espécie do ato referido (DECRETO, EDITAL)
    numero: str
    ano: str | None
    orgao: str | None  # quando a errata traz a sigla ("No EDITAL DBF Nº 064/2025")
    texto: str  # da linha "ERRATA" ao fim da errata
    pagina_inicial: int
    pagina_final: int
    # Coluna da página onde a errata começa (1 = a da esquerda), para a nota "(Publicada no Diário
    # Oficial de ..., pág. X, coluna Y.)"; None se a posição não pôde ser achada no PDF.
    coluna: int | None = None
    data_publicacao: date | None = None
    caderno: str | None = None
    avisos: tuple[str, ...] = ()

    @property
    def chave_ano(self) -> str | None:
        return self.especie.ano_da_chave(self.ano)

    @property
    def nome_do_original(self) -> str | None:
        """'Decreto 58509.pdf', 'Edital 064-2025.pdf'; None sem o ano que o nome exige."""
        return self.especie.nome_do_ato(self.numero, self.ano)

    @property
    def nome_padrao(self) -> str | None:
        """'Decreto 58509 Errata.pdf', 'Edital 064-2025 Errata.pdf'; None sem o ano exigido."""
        if self.especie.usa_ano and not self.ano:
            return None
        return self.especie.nome_da_errata(self.numero, self.chave_ano)

    @property
    def rotulo(self) -> str:
        return self.nome_padrao or f"{self.especie.nome} {self.numero} Errata (sem ano)"


@dataclass(frozen=True)
class ResultadoSeparacao:
    """Agrupe atos separados, páginas digitalizadas e avisos da edição."""
    atos: tuple[AtoSeparado, ...]
    paginas: int
    paginas_digitalizadas: tuple[int, ...] = ()
    avisos: tuple[str, ...] = field(default=())
    erratas: tuple[ErrataSeparada, ...] = ()


def _regex_marcadores(especies: tuple[Especie, ...]) -> re.Pattern[str]:
    """Início de QUALQUER ato conhecido (ativo ou não), no começo da linha."""
    # A lista fixa mora em regras_atos.py (uma fonte só); somam-se as espécies pedidas.
    nomes = set(NOMES_DE_MARCADOR) | {e.nome.upper() for e in especies}
    alternativas = "|".join(re.escape(n) for n in sorted(nomes, key=len, reverse=True))
    return re.compile(rf"(?m)^[ \t]*(?:{alternativas})\b{NAO_E_CABECALHO_DE_TABELA}")


# Uma linha da página com a posição: (texto, caixa da linha, caixa do bloco, nº do bloco).
_Linha = tuple[str, tuple[float, float, float, float], tuple[float, float, float, float], int]


def _itens_da_pagina(pagina: pymupdf.Page) -> list[_Linha]:
    return [
        ("".join(trecho["text"] for trecho in linha["spans"]), linha["bbox"], bloco["bbox"], numero)
        for numero, bloco in enumerate(pagina.get_text("dict")["blocks"])
        if bloco["type"] == 0
        for linha in bloco["lines"]
    ]


def _quadro_do_expediente(itens: list[_Linha]) -> tuple[float, float, float, float] | None:
    """Retângulo do quadro do expediente (ver MARCAS_DO_EXPEDIENTE), ou None se a página
    não o tiver."""
    marcadas = {
        marca: [i for i, item in enumerate(itens) if padrao.search(item[0])]
        for marca, padrao in MARCAS_DO_EXPEDIENTE.items()
    }
    # "GOVERNADOR(A)" sozinho na linha também aparece na assinatura de outros atos; no
    # quadro, ele vem seguido (até 3 linhas depois) de "VICE-GOVERNADOR(A)". Só esse par conta.
    vice = set(marcadas["vice"])
    marcadas["governador"] = [
        i for i in marcadas["governador"] if any(j in vice for j in range(i + 1, i + 1 + _ATE_O_VICE))
    ]
    marcadas["vice"] = [
        j for j in marcadas["vice"] if any(j - k in marcadas["governador"] for k in range(1, 1 + _ATE_O_VICE))
    ]
    tipos = sum(bool(posicoes) for posicoes in marcadas.values())
    if tipos < MINIMO_DE_MARCAS_DO_EXPEDIENTE or not marcadas["cepe"] or not marcadas["governador"]:
        return None
    # O quadro é o retângulo dos BLOCOS de texto das marcas: as linhas das marcas são
    # curtas e deixariam de fora preços e avisos que ficam ao lado delas.
    caixas = [itens[i][2] for posicoes in marcadas.values() for i in posicoes]
    x0, y0 = min(c[0] for c in caixas), min(c[1] for c in caixas)
    x1, y1 = max(c[2] for c in caixas), max(c[3] for c in caixas)
    margens = {itens[i][2][0] for i in marcadas["secretarios"]}
    # Blocos de cargo (cargo e nome) da lista de secretários. O quadro cresce com eles:
    #   - para BAIXO (o par governador/vice é sempre o alto do quadro): o bloco colado à borda
    #     de baixo (até `_FOLGA_DO_QUADRO` pontos) e alinhado a uma coluna da lista (margem
    #     esquerda a até `_ALINHAMENTO_DA_LISTA` pontos), como em 2022;
    #   - para os LADOS: o bloco que começa na altura do quadro e encosta nele; a coluna dele
    #     passa a ser uma coluna da lista. Em 2009 a lista fica em colunas à esquerda das marcas
    #     e desce além delas (caderno de 28/02/2009, p. 3).
    cargos = [bloco for texto, _, bloco, _ in itens if _CARGO_DO_QUADRO.match(texto)]
    cresceu = True
    while cresceu:
        cresceu = False
        for b in cargos:
            dentro = x0 <= b[0] and b[2] <= x1 and y0 <= b[1] and b[3] <= y1
            if dentro:
                continue
            alinhado = any(abs(b[0] - m) <= _ALINHAMENTO_DA_LISTA for m in margens)
            abaixo = y1 < b[3] and y0 <= b[1] <= y1 + _FOLGA_DO_QUADRO and x0 <= (b[0] + b[2]) / 2 <= x1
            ao_lado = (
                y0 <= b[1] <= y1
                and b[3] - b[1] <= _ALTURA_DO_BLOCO_DE_CARGO
                and b[0] <= x1 + _FOLGA_DO_QUADRO and b[2] >= x0 - _FOLGA_DO_QUADRO
                and (b[0] < x0 or b[2] > x1)
            )
            if (abaixo and alinhado) or ao_lado:
                x0, x1, y1 = min(x0, b[0]), max(x1, b[2]), max(y1, b[3])
                margens.add(b[0])
                cresceu = True
    return x0, y0, x1, y1


def _dentro(caixa: tuple[float, float, float, float], quadro: tuple[float, float, float, float]) -> bool:
    cx, cy = (caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2
    return quadro[0] <= cx <= quadro[2] and quadro[1] <= cy <= quadro[3]


def _sem_expediente(pagina: pymupdf.Page, linhas: list[str]) -> list[str]:
    """As linhas da página sem as que caem no quadro do expediente do Diário (ver
    MARCAS_DO_EXPEDIENTE). Sem expediente, ou se a posição das linhas não puder ser
    conferida, devolve as linhas como vieram."""
    if not any(MARCAS_DO_EXPEDIENTE["cepe"].match(linha) for linha in linhas):
        return linhas  # atalho: quase nenhuma página tem o quadro
    itens = _itens_da_pagina(pagina)
    if [item[0] for item in itens] != linhas:
        return linhas  # a posição não corresponde ao texto extraído: não arrisca
    quadro = _quadro_do_expediente(itens)
    if quadro is None:
        return linhas
    fora = [not _dentro(caixa, quadro) for _, caixa, _, _ in itens]
    # O título do quadro de 2009, "Governo do Estado", fica no alto da página, longe do quadro,
    # mas vem colado ao texto dele: sai junto quando a linha antes ou depois saiu.
    for i, (texto, _, _, _) in enumerate(itens):
        vizinhas = [fora[j] for j in (i - 1, i + 1) if 0 <= j < len(itens)]
        if _TITULO_DO_QUADRO.match(texto) and not all(vizinhas):
            fora[i] = False
    return [texto for (texto, _, _, _), fica in zip(itens, fora) if fica]


# O cabeçalho da página no MEIO do texto da página (o PDF pode guardá-lo depois de parte do
# conteúdo; ex.: Decreto 35.553/2010, com "4 / Diário Oficial do Estado de Pernambuco - Poder
# Executivo / Recife, 4 de setembro de 2010" no meio). Fora das primeiras linhas, só sai o
# CONJUNTO: o título do Diário e a data, em linhas vizinhas, e o número da página sozinho
# numa linha ao lado, se houver. Uma linha só (uma citação do Diário Oficial, uma data) fica.
_TITULO_DO_DIARIO = re.compile(r"^Di[aá]rio Oficial do Estado de Pernambuco\s*[-–]\s*Poder\s+\w+\s*$")
_DATA_DO_TOPO = PADROES_TOPO_DE_PAGINA[-1]
_NUMERO_DA_PAGINA = re.compile(r"^\d{1,3}$")


def _cabecalho_no_meio(linhas: list[str]) -> set[int]:
    removidas: set[int] = set()
    limpas = [linha.strip() for linha in linhas]
    for i, linha in enumerate(limpas):
        if not _TITULO_DO_DIARIO.match(linha):
            continue
        data = next((j for j in (i - 1, i + 1) if 0 <= j < len(limpas) and _DATA_DO_TOPO.match(limpas[j])), None)
        if data is None:
            continue
        grupo = {i, data}
        for j in (min(grupo) - 1, max(grupo) + 1):
            if 0 <= j < len(limpas) and _NUMERO_DA_PAGINA.match(limpas[j]):
                grupo.add(j)
                break
        removidas |= grupo
    return removidas


def _sem_topo(linhas: list[str]) -> list[str]:
    topo = {
        i
        for i, linha in enumerate(linhas[:LINHAS_DE_TOPO])
        if any(p.match(linha.strip()) for p in PADROES_TOPO_DE_PAGINA)
    }
    topo |= _cabecalho_no_meio(linhas)
    return [linha for i, linha in enumerate(linhas) if i not in topo]


# Leitura por coluna (nível 3 da leitura em cascata, leitura/cascata.py). A página é lida por
# cortes sucessivos (`_ordem_visual`):
#   1. as colunas: faixas horizontais ocupadas por blocos de texto (a união das larguras deles,
#      com `_FOLGA_ENTRE_COLUNAS` de tolerância) que nenhum bloco atravessa; cada uma é lida
#      inteira, da esquerda para a direita, e cortada de novo por dentro;
#   2. sem coluna livre, a ponte: a região é cortada na altura em que uma parte (acima ou abaixo)
#      se divide em colunas livres e a outra começa (ou termina) com um bloco por cima do vão
#      entre elas (título, cabeçalho da página, portaria que ocupa duas colunas, ou um bloco
#      pequeno na emenda), desde que a linha do corte não atravesse nenhum bloco; as duas partes
#      são lidas de cima para baixo e cortadas de novo por dentro. Um vão que por acaso coincide
#      no meio das colunas não corta nada: o primeiro bloco depois dele não atravessa a emenda;
#   3. sem corte possível, a leitura antiga (`_ordem_por_trechos`): o bloco mais largo que
#      `_LARGURA_QUE_ATRAVESSA` da página divide a região em trechos, e cada trecho é lido coluna
#      a coluna, de cima para baixo.
# A ementa recuada dentro da coluna continua na coluna dela. O corte das pontes veio do caderno
# de 17/04/2012, página 12: um bloco "SAÚDE" na emenda das duas colunas da esquerda e uma portaria
# que ocupa as duas, mais abaixo, fundiam as colunas numa só, e a leitura por coluna intercalava a
# tabela do Edital de Intimação 15/2012 no Edital de Credenciamento PRODEAUTO DBM 006/2012.
_LARGURA_QUE_ATRAVESSA = 0.6
_FOLGA_ENTRE_COLUNAS = 2.0
_FOLGA_DO_CORTE = 1.0

_Caixa = tuple[float, float, float, float]
_Bloco = tuple[_Caixa, list[str]]


def _colunas_livres(blocos: list[_Bloco]) -> list[list[_Bloco]]:
    """Os blocos agrupados nas faixas horizontais que nenhum bloco atravessa, da esquerda
    para a direita."""
    faixas: list[tuple[float, list[_Bloco]]] = []
    for bloco in sorted(blocos, key=lambda b: (b[0][0], b[0][2])):
        if faixas and bloco[0][0] <= faixas[-1][0] + _FOLGA_ENTRE_COLUNAS:
            faixas[-1] = (max(faixas[-1][0], bloco[0][2]), faixas[-1][1] + [bloco])
        else:
            faixas.append((bloco[0][2], [bloco]))
    return [grupo for _, grupo in faixas]


def _atravessa_a_emenda(caixa: _Caixa, colunas: list[list[_Bloco]]) -> bool:
    """O bloco passa por cima do vão entre duas colunas vizinhas."""
    for esquerda, direita in zip(colunas, colunas[1:]):
        fim_da_esquerda = max(b[0][2] for b in esquerda)
        inicio_da_direita = min(b[0][0] for b in direita)
        if caixa[0] < fim_da_esquerda and caixa[2] > inicio_da_direita:
            return True
    return False


def _corte_na_ponte(blocos: list[_Bloco]) -> float | None:
    """A altura em que a região se divide numa parte com colunas livres e outra que começa (ou
    termina) com um bloco por cima do vão entre elas; None se não houver. A linha do corte não
    atravessa nenhum bloco."""
    for y in sorted({b[0][1] for b in blocos} | {b[0][3] for b in blocos}):
        if any(b[0][1] < y - _FOLGA_DO_CORTE and b[0][3] > y + _FOLGA_DO_CORTE for b in blocos):
            continue
        acima = [b for b in blocos if b[0][3] <= y + _FOLGA_DO_CORTE]
        abaixo = [b for b in blocos if b[0][3] > y + _FOLGA_DO_CORTE]
        if not acima or not abaixo:
            continue
        colunas = _colunas_livres(acima)
        if len(colunas) > 1:
            topo = min(b[0][1] for b in abaixo)
            if any(b[0][1] <= topo + _FOLGA_DO_CORTE and _atravessa_a_emenda(b[0], colunas) for b in abaixo):
                return y
        colunas = _colunas_livres(abaixo)
        if len(colunas) > 1:
            base = max(b[0][3] for b in acima)
            if any(b[0][3] >= base - _FOLGA_DO_CORTE and _atravessa_a_emenda(b[0], colunas) for b in acima):
                return y
    return None


def _ordem_por_trechos(blocos: list[_Bloco], limite: float) -> list[_Bloco]:
    """A leitura antiga: o bloco mais largo que `limite` divide a região em trechos; dentro de
    cada trecho, as colunas são as faixas ocupadas pelos blocos, lidas de cima para baixo."""
    largos = sorted((b for b in blocos if b[0][2] - b[0][0] > limite), key=lambda b: b[0][1])
    estreitos = [b for b in blocos if b[0][2] - b[0][0] <= limite]
    cortes = [b[0][1] for b in largos]
    trechos: dict[int, list[_Bloco]] = {}
    for bloco in estreitos:
        trechos.setdefault(sum(1 for c in cortes if c <= bloco[0][1]), []).append(bloco)
    ordem: list[_Bloco] = []
    for k in range(len(largos) + 1):
        if k:
            ordem.append(largos[k - 1])
        do_trecho = trechos.get(k, [])
        colunas: list[list[float]] = []
        for x0, x1 in sorted((b[0][0], b[0][2]) for b in do_trecho):
            if colunas and x0 <= colunas[-1][1] + _FOLGA_ENTRE_COLUNAS:
                colunas[-1][1] = max(colunas[-1][1], x1)
            else:
                colunas.append([x0, x1])

        def coluna(bloco: _Bloco, colunas: list[list[float]] = colunas) -> int:
            return next(i for i, (x0, x1) in enumerate(colunas) if x0 - _FOLGA_ENTRE_COLUNAS <= bloco[0][0] <= x1)

        ordem += sorted(do_trecho, key=lambda b: (coluna(b), b[0][1]))
    return ordem


def _ordem_visual(blocos: list[_Bloco], limite: float) -> list[_Bloco]:
    """Os blocos na ordem de leitura (ver o comentário de `_LARGURA_QUE_ATRAVESSA`)."""
    if len(blocos) <= 1:
        return blocos
    colunas = _colunas_livres(blocos)
    if len(colunas) > 1:
        return [b for coluna in colunas for b in _ordem_visual(coluna, limite)]
    corte = _corte_na_ponte(blocos)
    if corte is not None:
        acima = [b for b in blocos if b[0][3] <= corte + _FOLGA_DO_CORTE]
        abaixo = [b for b in blocos if b[0][3] > corte + _FOLGA_DO_CORTE]
        return _ordem_visual(acima, limite) + _ordem_visual(abaixo, limite)
    return _ordem_por_trechos(blocos, limite)


def linhas_por_coluna(pagina: pymupdf.Page) -> list[str] | None:
    """As linhas da página na ordem visual (coluna a coluna), sem o expediente e o topo da
    página; None se a posição das linhas não corresponder ao texto extraído."""
    texto = pagina.get_text("text").split("\n")
    if texto and texto[-1] == "":
        texto.pop()
    itens = _itens_da_pagina(pagina)
    if [item[0] for item in itens] != texto:
        return None
    quadro = (
        _quadro_do_expediente(itens) if any(MARCAS_DO_EXPEDIENTE["cepe"].match(t) for t in texto) else None
    )
    blocos: dict[int, _Bloco] = {}
    for linha, caixa_da_linha, caixa_do_bloco, numero in itens:
        if quadro is not None and _dentro(caixa_da_linha, quadro):
            continue
        blocos.setdefault(numero, (caixa_do_bloco, []))[1].append(linha)
    ordem = _ordem_visual(list(blocos.values()), _LARGURA_QUE_ATRAVESSA * pagina.rect.width)
    return _sem_topo([linha for _, linhas in ordem for linha in linhas])


def _linhas_da_pagina(pagina: pymupdf.Page) -> list[str]:
    linhas = pagina.get_text("text").split("\n")
    # `get_text` termina com "\n": o último elemento é vazio.
    if linhas and linhas[-1] == "":
        linhas.pop()
    return _sem_topo(_sem_expediente(pagina, linhas))


def _montar_texto(
    doc: pymupdf.Document, por_coluna: bool = False
) -> tuple[str, list[int], tuple[int, ...]]:
    """Texto do caderno sem cabeçalhos de página.

    Devolve (texto, início_de_cada_página, páginas_digitalizadas); o segundo
    item permite descobrir em que página cai qualquer posição do texto. O terceiro traz
    também as páginas com texto ilegível (ver o início do módulo). Com
    `por_coluna`, cada página é lida na ordem visual (`linhas_por_coluna`; a página
    em que a posição das linhas não confere sai na ordem do PDF).
    """
    partes: list[str] = []
    inicios: list[int] = []
    digitalizadas: list[int] = []
    posicao = 0
    for numero, pagina in enumerate(doc, start=1):
        texto_do_pdf = pagina.get_text("text")
        if _pagina_digitalizada(pagina, texto_do_pdf) or (texto_do_pdf.strip() and _ilegivel(texto_do_pdf)):
            digitalizadas.append(numero)
        linhas = (linhas_por_coluna(pagina) if por_coluna else None) or _linhas_da_pagina(pagina)
        trecho = limpar_ligaduras("\n".join(linhas) + "\n")
        inicios.append(posicao)
        partes.append(trecho)
        posicao += len(trecho)
    return "".join(partes), inicios, tuple(digitalizadas)


def _pagina_da_posicao(inicios: list[int], posicao: int) -> int:
    pagina = 1
    for numero, inicio in enumerate(inicios, start=1):
        if inicio <= posicao:
            pagina = numero
        else:
            break
    return pagina


def _e_assinatura(linha: str, especie: Especie) -> bool:
    if especie.cargo_assinante and especie.cargo_assinante.match(linha):
        return True
    if not _LINHA_ASSINATURA.match(linha):
        return False
    return len(linha.split()) <= _MAX_PALAVRAS_ASSINATURA and not _PALAVRA_DE_TITULO.search(linha)


def _fim_sem_anexo(bloco: str, especie: Especie) -> int | None:
    """Posição logo após as assinaturas que seguem o fecho; None se houver
    anexo (o ato continua), se o fecho não for encontrado ou se a espécie não
    tem fecho."""
    fecho = especie.fecho.search(bloco) if especie.fecho else None
    if not fecho:
        return None
    fim = fecho.end()
    linhas = bloco[fecho.end() :].splitlines(keepends=True)
    for indice, linha in enumerate(linhas):
        limpa = linha.strip()
        if not limpa:
            fim += len(linha)
            continue
        if _ANEXO.match(limpa):  # antes da assinatura: "ANEXO ÚNICO" também é maiúsculo
            return None
        if _e_assinatura(limpa, especie) or _nome_antes_do_cargo(limpa, linhas[indice + 1 :], especie):
            fim += len(linha)
            if (
                not especie.assinaturas_depois_do_cargo
                and especie.cargo_assinante
                and especie.cargo_assinante.match(limpa)
            ):
                break  # o cargo encerra o ato: o que vem depois é de outra seção
            continue
        break
    return fim


def _nome_antes_do_cargo(linha: str, seguintes: list[str], especie: Especie) -> bool:
    """Nome em caixa mista ("Felipe de Moraes Chaves") logo acima do cargo da espécie
    ("Diretor"): no edital, o nome de quem assina não vem em maiúsculas como no decreto."""
    if not especie.cargo_assinante or not _NOME_EM_CAIXA_MISTA.match(linha):
        return False
    proxima = next((s.strip() for s in seguintes if s.strip()), "")
    return bool(especie.cargo_assinante.match(proxima))


def _cabecalhos_no_inicio_da_linha(
    texto: str, especie: Especie
) -> tuple[list[re.Match[str]], list[re.Match[str]]]:
    no_inicio, no_meio = [], []
    em_linhas = especie.cabecalhos_em_linhas(texto) if especie.cabecalhos_em_linhas else []
    for achado in sorted([*especie.cabecalho.finditer(texto), *em_linhas], key=lambda m: m.start()):
        # Início de linha, tolerando espaços antes (o Diário traz " DECRETO Nº ...").
        inicio_da_linha = texto.rfind("\n", 0, achado.start()) + 1
        if not texto[inicio_da_linha : achado.start()].strip():
            no_inicio.append(achado)
        else:
            no_meio.append(achado)
    return no_inicio, no_meio


def separar_texto(
    texto: str,
    inicios_de_pagina: list[int] | None = None,
    especies: tuple[Especie, ...] | None = None,
) -> tuple[list[AtoSeparado], list[str]]:
    """Separa os atos de um texto de caderno já limpo (ver `separar_caderno`). Sem
    `especies`, as de `ESPECIES_ATIVAS`."""
    # Lido na hora da chamada (não no import): ativar uma espécie é mudar só especies.py.
    especies = especies if especies is not None else _regras_especies.ESPECIES_ATIVAS
    inicios = inicios_de_pagina or [0]
    marcadores = _regex_marcadores(especies)
    encontrados: list[tuple[int, AtoSeparado]] = []
    avisos_gerais: list[str] = []

    for especie in especies:
        cabecalhos, no_meio = _cabecalhos_no_inicio_da_linha(texto, especie)
        for achado in no_meio:
            avisos_gerais.append(
                f"{especie.nome}: cabeçalho no meio da linha, ignorado "
                f"({achado.group(0)!r}); confira se há um ato colado a outro"
            )
        for achado in cabecalhos:
            inicio = achado.start()
            avisos: list[str] = []

            # Fim provisório: o próximo marcador de ato depois deste cabeçalho.
            proximo = marcadores.search(texto, achado.end())
            fim = proximo.start() if proximo else len(texto)
            bloco = texto[inicio:fim]

            sem_anexo = _fim_sem_anexo(bloco, especie)
            if sem_anexo is not None:
                fim = inicio + sem_anexo
            elif especie.fecho and not especie.fecho.search(bloco):
                avisos.append(
                    f"fecho da espécie ({especie.fecho.pattern!r}) não encontrado; "
                    "o fim do ato foi estimado pelo próximo ato"
                )
            if especie.abertura_do_corpo and not especie.abertura_do_corpo.search(
                texto, achado.end(), achado.end() + _JANELA_ABERTURA
            ):
                avisos.append(
                    f"sem a abertura do corpo da espécie ({especie.abertura_do_corpo.pattern!r}) "
                    "após o cabeçalho (citação?)"
                )

            numero, ano, orgao = especie.dados_do_cabecalho(achado)
            if ano and not achado.groupdict().get("ano") and achado["numero"] == numero + ano:
                avisos.append(f"número {achado['numero']!r} lido como {numero}/{ano} (ano colado ao número); confira")
            conteudo = texto[inicio:fim].strip("\n")
            conteudo = "\n".join(linha.rstrip() for linha in conteudo.split("\n"))
            encontrados.append((
                inicio,
                AtoSeparado(
                    especie=especie,
                    numero=numero,
                    ano=ano,
                    orgao=orgao,
                    cabecalho=" ".join(achado.group(0).split()),
                    texto=unicodedata.normalize("NFC", conteudo),
                    pagina_inicial=_pagina_da_posicao(inicios, inicio),
                    pagina_final=_pagina_da_posicao(inicios, max(inicio, fim - 1)),
                    avisos=tuple(avisos),
                ),
            ))

    encontrados.sort(key=lambda par: par[0])
    atos = [ato for _, ato in encontrados]
    vistos: dict[tuple[str, str, str | None], int] = {}
    for ato in atos:
        chave = (ato.especie.nome, ato.numero, ato.chave_ano)
        vistos[chave] = vistos.get(chave, 0) + 1
    for (nome, numero, ano), vezes in vistos.items():
        if vezes > 1:
            avisos_gerais.append(
                f"{nome} {numero}{f'/{ano}' if ano else ''} aparece {vezes} vezes no caderno (republicação?)"
            )
    return atos, avisos_gerais


def ler_caderno(caminho: Path, por_coluna: bool = False) -> tuple[str, list[int], tuple[int, ...], int]:
    """Abre o caderno e devolve (texto limpo, início de cada página, páginas
    digitalizadas, total de páginas). Só lê; levanta `ErroSeparacao` se o PDF não
    puder ser aberto. É o mesmo texto que `separar_caderno` usa (com `por_coluna`, o
    texto do nível 3 da leitura em cascata)."""
    try:
        with pymupdf.open(caminho) as doc:
            if doc.needs_pass:
                raise ErroSeparacao("PDF protegido por senha")
            if doc.page_count == 0:
                raise ErroSeparacao("PDF sem páginas")
            texto, inicios, digitalizadas = _montar_texto(doc, por_coluna)
            paginas = doc.page_count
    except ErroSeparacao:
        raise
    except Exception as erro:  # inexistente, não-PDF, estrutura quebrada
        raise ErroSeparacao(f"{type(erro).__name__}: {erro}") from erro
    return texto, inicios, digitalizadas, paginas


# Errata (fase 5). Título de seção que o trecho da errata pega do ato seguinte quando ela não tem
# fecho (a errata de decreto termina no "Leia-se"): linhas em maiúsculas sem pontuação no fim.
_PONTUACAO_DE_FIM = (".", ":", ";", ",", "”", '"', ")")


def _sem_titulo_no_fim(trecho: str) -> str:
    linhas = trecho.rstrip().split("\n")
    while len(linhas) > 2:
        ultima = linhas[-1].strip()
        if ultima and (any(c.islower() for c in ultima) or ultima.endswith(_PONTUACAO_DE_FIM)):
            break
        linhas.pop()
    return "\n".join(linhas)


def _fim_da_errata(trecho: str, especie: Especie) -> str:
    """A errata vai até o fecho e o cargo de quem assina (errata de edital: "Recife, <data>." /
    nome / "Diretor"); sem fecho, até antes do título da seção seguinte."""
    for candidata in (especie, _regras_especies.EDITAL):
        if candidata.fecho and candidata.fecho.search(trecho):
            fim = _fim_sem_anexo(trecho, candidata)
            if fim is not None:
                return trecho[:fim].rstrip()
    return _sem_titulo_no_fim(trecho)


_FOLGA_DA_COLUNA = 2.0


def coluna_na_pagina(pagina: pymupdf.Page, x: float) -> int | None:
    """Coluna (1 = a da esquerda) em que fica a posição horizontal `x`. As colunas são as faixas
    ocupadas pelos blocos de texto que não atravessam a página (os mesmos critérios da leitura
    por coluna); None se `x` não cair em nenhuma."""
    limite = _LARGURA_QUE_ATRAVESSA * pagina.rect.width
    faixas: list[list[float]] = []
    caixas = sorted(
        (b[0], b[2]) for b in pagina.get_text("blocks") if b[6] == 0 and b[4].strip() and b[2] - b[0] <= limite
    )
    for x0, x1 in caixas:
        if faixas and x0 <= faixas[-1][1] + _FOLGA_DA_COLUNA:
            faixas[-1][1] = max(faixas[-1][1], x1)
        else:
            faixas.append([x0, x1])
    return next((i for i, (x0, x1) in enumerate(faixas, 1) if x0 - _FOLGA_DA_COLUNA <= x <= x1), None)


def _coluna_da_errata(doc: pymupdf.Document, pagina: int, texto: str) -> int | None:
    """Coluna onde a errata começa: a posição da primeira linha do texto dela (depois do
    "ERRATA") na página. None se a linha não for achada uma vez só."""
    if not 1 <= pagina <= doc.page_count:
        return None
    linhas = [l.strip() for l in texto.split("\n")[1:] if l.strip()]
    pagina_pdf = doc[pagina - 1]
    # Trechos cada vez mais curtos da linha: o mais longo distingue erratas que começam igual
    # ("No inciso VI do art. 1º do Decreto nº 48.143..." e "... 48.166..." na mesma página).
    for linha in linhas[:2]:
        for tamanho in (90, 60, 40):
            trecho = linha[:tamanho]
            if len(trecho) < 12:
                continue
            achados = pagina_pdf.search_for(trecho)
            if len(achados) == 1:
                return coluna_na_pagina(pagina_pdf, achados[0].x0)
    return None


def separar_erratas(
    texto: str, inicios: list[int], especies: tuple[Especie, ...], doc: pymupdf.Document | None = None
) -> list[ErrataSeparada]:
    """As erratas de decreto e de edital (das espécies pedidas) do texto do caderno."""
    por_destino = {e.nome.casefold(): e for e in especies}
    limpo = limpar_texto(texto)
    erratas = []
    for achado in identificar_atos(limpo, inicios):
        if achado.especie != "Errata" or achado.destino not in por_destino or not achado.ref_numero:
            continue
        especie = por_destino[achado.destino]
        trecho = _fim_da_errata(limpo[achado.posicao : achado.fim].strip("\n"), especie)
        trecho = "\n".join(linha.rstrip() for linha in trecho.split("\n"))
        pagina_final = _pagina_da_posicao(inicios, achado.posicao + max(len(trecho) - 1, 0))
        coluna = _coluna_da_errata(doc, achado.pagina or 1, trecho) if doc is not None else None
        avisos = () if coluna is not None or doc is None else ("coluna da errata não achada na página",)
        erratas.append(ErrataSeparada(
            especie, achado.ref_numero, achado.ref_ano, achado.ref_orgao, unicodedata.normalize("NFC", trecho),
            achado.pagina or 1, pagina_final, coluna, avisos=avisos,
        ))
    return erratas


def _absorvido_por_errata(ato: AtoSeparado, erratas: list[ErrataSeparada]) -> bool:
    """O cabeçalho do ato é o do ato corrigido, repetido no começo da errata ("ERRATA" / "EDITAL
    DBF Nº 016/2020" / "Onde se lê"): não é um ato novo (a mesma regra do catálogo)."""
    return any(
        e.especie is ato.especie and e.numero.lstrip("0") == ato.numero.lstrip("0")
        and e.pagina_inicial == ato.pagina_inicial and ato.cabecalho in " ".join(e.texto.split())
        for e in erratas
    )


def separar_caderno(
    caminho: Path, especies: tuple[Especie, ...] | None = None
) -> ResultadoSeparacao:
    """Lê o caderno e devolve um `AtoSeparado` por ato das espécies pedidas e as erratas delas."""
    especies = especies if especies is not None else _regras_especies.ESPECIES_ATIVAS
    texto, inicios, digitalizadas, paginas = ler_caderno(caminho)

    atos, avisos = separar_texto(texto, inicios, especies)
    nome = Path(caminho).name  # aceita também o caminho como texto
    publicado_em = data_do_caderno(nome)
    with pymupdf.open(caminho) as doc:
        erratas = [
            replace(e, data_publicacao=publicado_em, caderno=nome)
            for e in separar_erratas(texto, inicios, especies, doc)
        ]
    atos = [ato for ato in atos if not _absorvido_por_errata(ato, erratas)]
    marcados = {
        (achado.especie, achado.numero, achado.pagina)
        for achado in identificar_atos(texto, inicios)
        if achado.republicacao
    }
    atos = [
        replace(
            ato, data_publicacao=publicado_em, caderno=nome,
            marcado_como_republicacao=(ato.especie.nome, ato.numero, ato.pagina_inicial) in marcados,
        )
        for ato in atos
    ]
    if digitalizadas:
        avisos.append(
            f"{AVISO_PAGINAS_SEM_TEXTO} {list(digitalizadas)}: atos nelas não foram "
            "vistos (precisam de OCR)"
        )
    if not atos and not digitalizadas and not texto.strip():
        avisos.append("nenhum texto extraível no caderno")
    return ResultadoSeparacao(tuple(atos), paginas, digitalizadas, tuple(avisos), tuple(erratas))
