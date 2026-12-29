"""Etapa 1 da base nova: os atos antigos citados pela base (decisão de 29/12/2026).

De 1999 a cerca de 2005 não houve edital de credenciamento: os atos dessa época que importam são
decretos, e o acervo digitalizado do Diário (até 2003) só tem imagem. Em vez de passar o OCR por
tudo, a base nova (só com o Diário, de 2004 em diante) diz quais atos antigos interessam: os que
ela cita, numa prorrogação, alteração, errata, revogação ou como fundamento. Este módulo lê os
PDFs da base e lista esses atos, para as etapas seguintes os buscarem no acervo do Diário e, se
falhar, na ALEPE.

- **Só leitura.** Os PDFs da base nova (PASTA_DBF) e da base da DBF (PASTA_DBF_REFERENCIA,
  opcional) só são abertos para ler o texto. A base da DBF entra como lista extra de pistas: ato
  antigo citado nela e não na base nova também vai para a lista, com a origem anotada.
- **Espécies:** decreto e edital (`ESPECIES_CITADAS`). Lei, portaria e outras ficam de fora.
- **Ano do ato citado:** o da data citada ("Decreto nº 21.959, de 27 de dezembro de 1999") ou o
  da barra ("Decreto nº 23.239/2001", "Edital DBF nº 05/03"). O decreto citado sem ano tem o ano
  estimado pelo número, porque a numeração dos decretos é sequencial: os pares (número, ano)
  conhecidos (citações com ano e decretos do registro de publicações, pela data da publicação)
  dão o intervalo de anos possível (`estimar_ano`). Se o intervalo cabe no período, o ato entra
  com o ano estimado; se só em parte, entra como "ano a confirmar". O edital sem ano fica de
  fora (a numeração recomeça todo ano): só é contado no resumo.
- **Tipo da referência** (só para orientar a busca): procurado no trecho em volta da citação
  (prorrogação, alteração, revogação, errata, republicação, regulamentação); senão, "citação".
  A errata (arquivo "... Errata.pdf") conta como errata.
- **Período:** por padrão, de 1999 a 2003 (o do acervo em imagem).
"""

from __future__ import annotations

import csv
import os
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.pipeline.registro import GRAVADO, REPUBLICACAO_CONFIRMADA, Registro
from dbf_cepe.regras.especies import DECRETO, EDITAL

ESPECIES_CITADAS = (DECRETO.nome, EDITAL.nome)
DE_ANO_PADRAO = 1999
ATE_ANO_PADRAO = 2003

BASE_NOVA = "base nova"
BASE_DA_DBF = "base da DBF"

NO_PERIODO = "no período"
ANO_A_CONFIRMAR = "ano a confirmar"

COLUNAS = (
    "especie", "numero", "ano", "ano_estimado", "situacao", "data_citada", "orgao", "tipos_de_referencia",
    "citacoes", "citado_por", "origem", "na_base_nova", "trecho",
)

_MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
    "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
_NUMERO_DO = r"n\s*\.?\s*[ºo°]\s*s?\.?\s*"
# A data depois do número: ", de 27 de dezembro de 1999", ", de 27.12.1999" ou só o ano, ", de 1999".
_DATA = (
    r"(?:\s*,?\s*(?:de|do)\s+(?:(?P<dia>\d{1,2})\s*[º°o]?\s*"
    r"(?:de\s+(?P<mes>[A-Za-zçÇ]{4,9})\s+de|[./](?P<mes_n>\d{1,2})[./])\s*(?P<ano_data>\d{4})"
    r"|(?P<ano_so>\d{4}))(?!\d))?"
)
# Um item da lista de números: "21.959", "21.959/1999", "21.959, de 27 de dezembro de 1999".
_ITEM_DECRETO = re.compile(r"(?P<numero>\d{1,2}\.\d{3}|\d{4,5})(?!\d)(?:\s*/\s*(?P<ano_barra>\d{4}|\d{2})(?!\d))?" + _DATA)
_ITEM_EDITAL = re.compile(r"(?P<numero>\d{1,4})(?:\s*/\s*(?P<ano_barra>\d{4}|\d{2})(?!\d))?" + _DATA)
# "Decreto nº", "Decretos nºs", "Decreto Estadual nº". Fica fora o decreto federal, o decreto-lei
# e o decreto legislativo, que não são do Diário do Estado.
_DECRETO = re.compile(r"\bDecretos?(?!-)(?:\s+Estadua(?:l|is))?\s+" + _NUMERO_DO, re.IGNORECASE)
# "Edital DBF nº", "Edital de Credenciamento DBM nº", "Editais nºs".
_EDITAL = re.compile(
    r"\bEdita(?:l|is)\b(?P<meio>[^\n.;:]{0,60}?)\b" + _NUMERO_DO, re.IGNORECASE,
)
_ORGAO_DO_EDITAL = re.compile(r"\b([A-Z]{2,5}(?:/[A-Z]{2,5})?)\s*$")
# Entre dois itens da lista: ", ", " e ", "; ", também com o "nº" repetido (", e nº 50.135").
_SEPARADOR_DE_ITENS = re.compile(
    r"\s*(?:,|;|\be\b)\s*(?:\be\s+)?(?:(?:o|do|no|pelo)\s+)?(?:" + _NUMERO_DO + r")?(?=\d)", re.IGNORECASE,
)
_MAXIMO_DE_ITENS = 12

_TIPOS_DE_REFERENCIA = (
    ("prorrogação", re.compile(r"prorrog", re.IGNORECASE)),
    ("revogação", re.compile(r"revog", re.IGNORECASE)),
    ("errata", re.compile(r"\berrata\b|retifica", re.IGNORECASE)),
    ("republicação", re.compile(r"republica", re.IGNORECASE)),
    ("alteração", re.compile(r"\baltera|nova\s+reda[çc][ãa]o|acrescenta|introduz", re.IGNORECASE)),
    ("regulamentação", re.compile(r"regulament", re.IGNORECASE)),
)
CITACAO = "citação"
_ANTES = 220  # caracteres antes da citação em que se procura o tipo (no mesmo período)
_DEPOIS = 120
# Fim de frase: ponto ou ponto e vírgula, fora de número ("21.959") e de abreviatura ("art. 2º").
_FIM_DE_PERIODO = re.compile(
    r"(?<!\d)(?<!\bart)(?<!\barts)(?<!\binc)(?<!\bal)(?<!\bn)[.;](?!\d)\s|\n\s*\n", re.IGNORECASE,
)
_TAMANHO_DO_TRECHO = 160

# Nome de arquivo da base: "Decreto 21959.pdf", "Edital 005-2003.pdf", com sufixo ou não
# (" (republicação)", " Errata", " (conferir duplicata)").
_NOME_NA_BASE = re.compile(r"^(?P<especie>Decreto|Edital)\s+(?P<numero>\d+)(?:-(?P<ano>\d{4}))?(?P<resto>.*)\.pdf$",
                           re.IGNORECASE)


class ErroCitacoes(Exception):
    """A pasta da base não pôde ser lida, ou o destino do CSV é inválido."""


@dataclass(frozen=True)
class Citacao:
    """Uma citação a um ato, no texto de um arquivo da base."""
    especie: str  # "Decreto" ou "Edital"
    numero: str  # sem pontos; no edital, com 3 dígitos ("005"), como no nome do arquivo
    ano: int | None  # o citado (data ou barra); None se a citação não traz o ano
    data: str  # "27/12/1999", se citada
    orgao: str  # só no edital ("DBF")
    tipo: str
    arquivo: str  # o arquivo da base que cita
    origem: str  # BASE_NOVA ou BASE_DA_DBF
    trecho: str

    @property
    def chave(self) -> tuple[str, str, int | None]:
        """Identidade do ato citado: no decreto, o número basta; no edital, número e ano."""
        return (self.especie, self.numero, self.ano if self.especie == EDITAL.nome else None)


@dataclass
class AtoCitado:
    """Um ato citado, com todas as citações a ele."""
    especie: str
    numero: str
    ano: int | None = None
    ano_estimado: str = ""
    situacao: str = NO_PERIODO
    na_base_nova: bool = False
    citacoes: list[Citacao] = field(default_factory=list)

    @property
    def nome(self) -> str:
        if self.especie == EDITAL.nome:
            return EDITAL.nome_arquivo(self.numero, str(self.ano))
        return DECRETO.nome_arquivo(self.numero)

    def como_linha(self) -> list[str]:
        datas = sorted({c.data for c in self.citacoes if c.data})
        orgaos = sorted({c.orgao for c in self.citacoes if c.orgao})
        tipos = sorted({c.tipo for c in self.citacoes})
        if len(tipos) > 1 and CITACAO in tipos:
            tipos.remove(CITACAO)
        arquivos = sorted({c.arquivo for c in self.citacoes})
        origens = sorted({c.origem for c in self.citacoes}, key=(BASE_NOVA, BASE_DA_DBF).index)
        exemplo = next((c for c in self.citacoes if c.tipo != CITACAO), self.citacoes[0])
        return [
            self.especie, self.numero, str(self.ano or ""), self.ano_estimado, self.situacao, " | ".join(datas),
            " | ".join(orgaos), " | ".join(tipos), str(len(self.citacoes)), " | ".join(arquivos),
            " e ".join(origens), "sim" if self.na_base_nova else "não", exemplo.trecho,
        ]


@dataclass
class ResultadoDasCitacoes:
    atos: list[AtoCitado] = field(default_factory=list)
    arquivos_lidos: dict[str, int] = field(default_factory=dict)  # por origem
    sem_texto: dict[str, list[str]] = field(default_factory=dict)  # por origem: imagem ou corrompido
    editais_sem_ano: int = 0
    fora_do_periodo: int = 0  # atos citados, todos de outros anos


# ----------------------------------------------------------------------------
# Leitura das citações num texto
# ----------------------------------------------------------------------------


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))


def _ano_de(item: re.Match[str]) -> tuple[int | None, str]:
    """(ano, data) do item: o ano da data citada vale mais que o da barra."""
    if item.group("ano_data"):
        ano = int(item.group("ano_data"))
        mes = _MESES.get(_sem_acento(item.group("mes") or "").casefold()) if item.group("mes") else None
        if mes is None and item.group("mes_n"):
            mes = int(item.group("mes_n"))
        dia = int(item.group("dia"))
        if mes and 1 <= mes <= 12 and 1 <= dia <= 31:
            return ano, f"{dia:02d}/{mes:02d}/{ano}"
        return ano, ""
    if item.group("ano_so"):
        return int(item.group("ano_so")), ""
    barra = item.group("ano_barra")
    if not barra:
        return None, ""
    if len(barra) == 2:
        return (1900 if int(barra) >= 50 else 2000) + int(barra), ""
    return int(barra), ""


def _tipo(texto: str, inicio: int, fim: int, arquivo: str) -> str:
    """O tipo da referência, pelo período (frase) em volta da citação."""
    antes = texto[max(0, inicio - _ANTES):inicio]
    cortes = list(_FIM_DE_PERIODO.finditer(antes))
    if cortes:
        antes = antes[cortes[-1].end():]
    depois = texto[fim:fim + _DEPOIS]
    corte = _FIM_DE_PERIODO.search(depois)
    if corte:
        depois = depois[:corte.start()]
    janela = antes + " " + depois
    for nome, padrao in _TIPOS_DE_REFERENCIA:
        if padrao.search(janela):
            return nome
    if " errata" in arquivo.casefold():
        return "errata"
    return CITACAO


def _trecho(texto: str, inicio: int, fim: int) -> str:
    """O texto em volta da citação, numa linha. Num item do fim de uma lista longa, o trecho
    começa perto do número (não no "Decretos nºs" do começo)."""
    if fim - inicio > _TAMANHO_DO_TRECHO // 2:
        inicio = fim - _TAMANHO_DO_TRECHO // 2
    folga = max(0, (_TAMANHO_DO_TRECHO - (fim - inicio)) // 2)
    trecho = texto[max(0, inicio - folga):fim + folga]
    return " ".join(trecho.split())


def _itens(texto: str, posicao: int, padrao: re.Pattern[str]) -> Iterable[re.Match[str]]:
    """Os números de uma citação, também a lista ("Decretos nºs 21.959, 22.001 e 22.100")."""
    for _ in range(_MAXIMO_DE_ITENS):
        item = padrao.match(texto, posicao)
        if item is None:
            return
        yield item
        separador = _SEPARADOR_DE_ITENS.match(texto, item.end())
        if separador is None:
            return
        posicao = separador.end()


def citacoes_no_texto(texto: str, arquivo: str, origem: str) -> list[Citacao]:
    """As citações a decreto e edital no texto de um arquivo da base. A citação ao próprio ato do
    arquivo não conta."""
    proprio = _ato_do_nome(arquivo)
    achadas: list[Citacao] = []
    for ancora in _DECRETO.finditer(texto):
        for item in _itens(texto, ancora.end(), _ITEM_DECRETO):
            ano, data = _ano_de(item)
            numero = item.group("numero").replace(".", "")
            achadas.append(Citacao(
                DECRETO.nome, numero, ano, data, "", _tipo(texto, ancora.start(), item.end(), arquivo), arquivo,
                origem, _trecho(texto, ancora.start(), item.end()),
            ))
    for ancora in _EDITAL.finditer(texto):
        orgao = _ORGAO_DO_EDITAL.search(ancora.group("meio") or "")
        for item in _itens(texto, ancora.end(), _ITEM_EDITAL):
            ano, data = _ano_de(item)
            achadas.append(Citacao(
                EDITAL.nome, f"{int(item.group('numero')):03d}", ano, data, orgao.group(1) if orgao else "",
                _tipo(texto, ancora.start(), item.end(), arquivo), arquivo, origem,
                _trecho(texto, ancora.start(), item.end()),
            ))
    return [c for c in achadas if proprio is None or c.chave != proprio]


def _ato_do_nome(arquivo: str) -> tuple[str, str, int | None] | None:
    """(espécie, número, ano) do nome de um arquivo da base, na forma de `Citacao.chave`."""
    nome = _NOME_NA_BASE.match(unicodedata.normalize("NFC", arquivo))
    if nome is None:
        return None
    especie = DECRETO.nome if nome.group("especie").casefold() == "decreto" else EDITAL.nome
    if especie == EDITAL.nome:
        if not nome.group("ano"):
            return None
        return (especie, f"{int(nome.group('numero')):03d}", int(nome.group("ano")))
    return (especie, str(int(nome.group("numero"))), None)


# ----------------------------------------------------------------------------
# Ano estimado pelo número do decreto
# ----------------------------------------------------------------------------


def estimar_ano(numero: int, conhecidos: list[tuple[int, int]]) -> tuple[int | None, int | None]:
    """O intervalo de anos (de, até) possível para o decreto `numero`, pelos pares (número, ano)
    conhecidos: a numeração é sequencial, então o ano não é anterior ao de um número menor nem
    posterior ao de um número maior. None num lado = sem limite conhecido. Com pares em conflito
    (de > até: algum ano conhecido está errado), devolve (None, None)."""
    de = max((ano for n, ano in conhecidos if n <= numero), default=None)
    ate = min((ano for n, ano in conhecidos if n >= numero), default=None)
    if de is not None and ate is not None and de > ate:
        return None, None
    return de, ate


def pares_do_registro(registro: Registro) -> list[tuple[int, int]]:
    """(número, ano da publicação) dos decretos gravados no registro. A republicação fica de fora
    (o número é antigo), e a errata é outra espécie no registro."""
    pares = []
    for entrada in registro.entradas:
        republicacao = entrada.publicacao.marcada_como_republicacao or entrada.decisao == REPUBLICACAO_CONFIRMADA
        if entrada.especie == DECRETO.nome and entrada.situacao == GRAVADO and not republicacao:
            if entrada.numero.isdigit() and entrada.arquivo == DECRETO.nome_arquivo(entrada.numero):
                pares.append((int(entrada.numero), entrada.publicacao.data.year))
    return pares


# ----------------------------------------------------------------------------
# A base inteira
# ----------------------------------------------------------------------------


def _pdfs(pasta: Path) -> list[Path]:
    if not pasta.is_dir():
        raise ErroCitacoes(f"Pasta não encontrada ou inacessível: {pasta}")
    try:
        with os.scandir(pasta) as entradas:
            return sorted((Path(e.path) for e in entradas if e.is_file() and e.name.casefold().endswith(".pdf")),
                          key=lambda p: p.name.casefold())
    except OSError as erro:
        raise ErroCitacoes(f"Não foi possível listar {pasta}: {erro}") from erro


def _na_base(ato: AtoCitado, nomes: set[str]) -> bool:
    especie = EDITAL if ato.especie == EDITAL.nome else DECRETO
    ano = str(ato.ano) if especie is EDITAL else None
    if especie is EDITAL and ato.ano is None:
        return False
    return any(especie.e_da_familia(nome, ato.numero, ano) for nome in nomes)


def levantar(
    pasta_nova: Path,
    registro: Registro,
    pasta_da_dbf: Path | None = None,
    de_ano: int = DE_ANO_PADRAO,
    ate_ano: int = ATE_ANO_PADRAO,
    progresso: Callable[[str, int, int], None] | None = None,
) -> ResultadoDasCitacoes:
    """Lê os PDFs da base nova (e, se dada, da base da DBF) e devolve os atos de `de_ano` a
    `ate_ano` citados neles, sem mexer em nenhum arquivo."""
    resultado = ResultadoDasCitacoes()
    citacoes: list[Citacao] = []
    nomes_na_nova: set[str] = set()
    for origem, pasta in ((BASE_NOVA, pasta_nova), (BASE_DA_DBF, pasta_da_dbf)):
        if pasta is None:
            continue
        pdfs = _pdfs(pasta)
        if origem == BASE_NOVA:
            nomes_na_nova = {p.name for p in pdfs}
        resultado.arquivos_lidos[origem] = 0
        resultado.sem_texto[origem] = []
        for i, pdf in enumerate(pdfs, start=1):
            if progresso:
                progresso(origem, i, len(pdfs))
            leitura = ler_pdf(pdf)
            if leitura.status is not StatusLeitura.OK:
                resultado.sem_texto[origem].append(pdf.name)
                continue
            resultado.arquivos_lidos[origem] += 1
            citacoes.extend(citacoes_no_texto(leitura.texto, pdf.name, origem))

    resultado.editais_sem_ano = sum(1 for c in citacoes if c.especie == EDITAL.nome and c.ano is None)
    citacoes = [c for c in citacoes if not (c.especie == EDITAL.nome and c.ano is None)]
    conhecidos = pares_do_registro(registro) + [
        (int(c.numero), c.ano) for c in citacoes if c.especie == DECRETO.nome and c.ano is not None and c.data
    ]
    por_ato: dict[tuple[str, str, int | None], list[Citacao]] = {}
    for citacao in citacoes:
        por_ato.setdefault(citacao.chave, []).append(citacao)

    for (especie, numero, _), do_ato in por_ato.items():
        anos = sorted({c.ano for c in do_ato if c.ano is not None})
        ato = AtoCitado(especie, numero, citacoes=do_ato)
        if anos:
            if not any(de_ano <= a <= ate_ano for a in anos):
                resultado.fora_do_periodo += 1
                continue
            # O decreto citado com anos diferentes (erro de digitação numa das citações): vale o
            # mais citado, e o ato fica "a confirmar", com os anos lidos.
            ato.ano = max(anos, key=lambda a: (sum(1 for c in do_ato if c.ano == a), -a))
            if len(anos) > 1:
                ato.ano_estimado = " ou ".join(map(str, anos))
                ato.situacao = ANO_A_CONFIRMAR
        else:
            de, ate = estimar_ano(int(numero), conhecidos)
            if (ate is not None and ate < de_ano) or (de is not None and de > ate_ano):
                resultado.fora_do_periodo += 1
                continue
            if de is not None and ate is not None and de == ate:
                ato.ano_estimado = str(de)
            elif de is not None or ate is not None:
                ato.ano_estimado = f"{de or '?'} a {ate or '?'}"
            no_periodo = ate is not None and ate <= ate_ano and de is not None and de >= de_ano
            ato.situacao = NO_PERIODO if no_periodo else ANO_A_CONFIRMAR
        ato.na_base_nova = _na_base(ato, nomes_na_nova)
        resultado.atos.append(ato)
    resultado.atos.sort(key=lambda a: (a.especie, a.ano or 0, a.ano_estimado, int(a.numero)))
    return resultado


def gravar_csv(atos: list[AtoCitado], destino: Path) -> None:
    """CSV separado por ponto e vírgula, com BOM para o Excel (como o catálogo)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_name(destino.name + ".tmp")
    with temporario.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=";")
        escritor.writerow(COLUNAS)
        escritor.writerows(ato.como_linha() for ato in atos)
    os.replace(temporario, destino)
