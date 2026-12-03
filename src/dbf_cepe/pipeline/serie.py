"""Editais de mesmo número e ano em séries diferentes (decisão de 03/12/2026).

Em 2011 a DBM numerava à parte cada série de editais: o credenciamento do PEAP (018 a 112/2011),
a renovação do credenciamento do PEAP (004 a 050/2011), o PRODEAUTO (005, 007, 014 a 017,
025, 026/2011...). Dois editais diferentes podem ter o mesmo nome padrão ("Edital 016-2011.pdf").
A base resolve à mão, com a série no nome, SÓ quando há colisão: "Edital 016-2011 PEAP.pdf" e
"Edital 016-2011 PRODEAUTO.pdf"; o "Edital 041-2011.pdf", único, fica sem sufixo.

Regra (escolha da DBF, 03/12/2026: sufixo só na colisão, nada da base é renomeado):

  - a série de um edital é a sigla do programa, mais o tipo quando não é o credenciamento:
    "PEAP", "PEAP Renovacao", "PRODEAUTO" (`serie_do_texto`). Sem um programa só ou sem o tipo
    no título, a série é desconhecida;
  - os arquivos da base com o mesmo nome padrão (`Especie.e_da_familia`) dizem a série pelo nome
    ("Edital 016-2011 PEAP.pdf") ou, sem sufixo, pelo texto (o PDF da base é lido);
  - se o arquivo sem sufixo é da mesma série, ele é este edital: o nome continua o padrão e os
    arquivos de outras séries saem da conta da republicação;
  - se a base tem o número em outra série, ou já tem este edital com o sufixo, o nome ganha o
    sufixo da série: "Edital 041-2011 PEAP Renovacao.pdf". O sufixo entra na chave do ato (o
    "ano" passa a ser "2011 PEAP Renovacao"), e com ele no registro de publicações, nas
    republicações ("Edital 041-2011 PEAP Renovacao (republicação).pdf") e na errata;
  - colisão com a série deste edital desconhecida, ou com um arquivo sem sufixo que não deu para
    ler (imagem): revisão manual, porque o nome poderia duplicar o edital.

O arquivo que já está na base nunca é renomeado: o primeiro a chegar fica com o nome padrão.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.pipeline.comparacao import sem_moldura_da_base
from dbf_cepe.regras.especies import Especie
from dbf_cepe.regras.programas import programas_do_ato

# Tipo no título do edital -> complemento da série (o credenciamento é a série principal). O
# título vem antes do número ("EDITAL DE RENOVAÇÃO DO CREDENCIAMENTO ... DBM Nº 041/2011") ou
# depois ("EDITAL DBF Nº 112/2014 RENOVAÇÃO DO CREDENCIAMENTO ..."): vale a primeira dessas
# palavras depois de "EDITAL" ("EDITAL DE REVOGAÇÃO DBM Nº 001/2011 - CREDENCIAMENTO ..." é revogação,
# outra série de 2011).
_EDITAL = re.compile(r"\bEDITAL\b", re.IGNORECASE)
_TIPO_NO_TITULO = re.compile(
    r"\b(?P<tipo>RENOVA[ÇC][ÃÂA]O|PRORROGA[ÇC][ÃÂA]O|REVOGA[ÇC][ÃÂA]O|CANCELAMENTO|DESCREDENCIAMENTO"
    r"|RECREDENCIAMENTO|CREDENCIAMENTO)\b",
    re.IGNORECASE,
)
_COMPLEMENTO = {
    "RENOVA": "Renovacao", "PRORROGA": "Prorrogacao", "REVOGA": "Revogacao", "CANCELAMENTO": "Cancelamento",
    "DESCREDENCIAMENTO": "Descredenciamento",
    "RECREDENCIAMENTO": "Recredenciamento", "CREDENCIAMENTO": "",
}
# Até onde, depois de "EDITAL", o tipo é procurado.
_JANELA_DO_TITULO = 300


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))


def serie_do_texto(texto: str, especie: Especie) -> str | None:
    """'PEAP', 'PEAP Renovacao', 'PRODEAUTO'...; None sem um programa só ou sem o tipo no título."""
    programas = programas_do_ato(texto, especie)
    edital = _EDITAL.search(texto)
    titulo = _TIPO_NO_TITULO.search(texto, edital.end(), edital.end() + _JANELA_DO_TITULO) if edital else None
    if len(programas) != 1 or titulo is None:
        return None
    tipo = _sem_acento(titulo["tipo"]).upper()
    complemento = next(c for inicio, c in _COMPLEMENTO.items() if tipo.startswith(inicio))
    return f"{programas[0].sigla} {complemento}".strip()


def series_possiveis(especie: Especie) -> list[str]:
    """As séries que um nome de arquivo pode trazer, da mais longa para a mais curta."""
    siglas = [p.sigla for p in especie.programas or ()]
    series = [f"{s} {c}".strip() for s in siglas for c in set(_COMPLEMENTO.values())]
    return sorted(series, key=len, reverse=True)


def serie_no_nome(nome: str, especie: Especie, numero: str, ano: str) -> str | None:
    """A série escrita no nome ('Edital 016-2011 PEAP.pdf' -> 'PEAP'; também com
    '(republicação)' ou 'Errata' depois); None se o nome não traz uma."""
    raiz = especie.nome_arquivo(numero, ano).rpartition(".")[0]
    nome = unicodedata.normalize("NFC", nome)
    if not nome.casefold().startswith(raiz.casefold()):
        return None
    resto = _sem_acento(nome[len(raiz):].rpartition(".")[0]).casefold()
    for serie in series_possiveis(especie):
        chave = " " + serie.casefold()
        if resto.startswith(chave) and (len(resto) == len(chave) or resto[len(chave):].startswith((" (", " errata"))):
            return serie
    return None


def ano_sem_serie(ano: str | None) -> str | None:
    """'2011 PEAP Renovacao' -> '2011': o ano como o texto do edital o traz."""
    return ano.partition(" ")[0] if ano else ano


@dataclass(frozen=True)
class Resolucao:
    """O que vale para um edital depois de olhar as colisões."""

    ano: str | None  # a chave do ato: "2011" ou, com a série, "2011 PEAP Renovacao"
    nomes: set[str]  # os nomes da base que a regra de republicação deve considerar
    aviso: str | None = None
    erro: str | None = None  # revisão manual


def resolver(
    especie: Especie,
    numero: str,
    ano: str | None,
    texto: str,
    nomes_na_base: Iterable[str],
    serie_do_arquivo: Callable[[str], str | None],
) -> Resolucao:
    """Decide a chave e os nomes da base que valem para o edital (ver o início do módulo).
    `serie_do_arquivo(nome)` lê a série de um arquivo da base sem sufixo (None se não deu)."""
    nomes = set(nomes_na_base)
    if not especie.usa_ano or not ano:
        return Resolucao(ano, nomes)
    familia = [n for n in nomes if especie.e_da_familia(n, numero, ano)]
    if not familia:
        return Resolucao(ano, nomes)
    no_nome = {n: serie_no_nome(n, especie, numero, ano) for n in familia}
    sem_sufixo = sorted(n for n, s in no_nome.items() if s is None)
    pelo_texto = {n: serie_do_arquivo(n) for n in sem_sufixo}
    propria = serie_do_texto(texto, especie)
    padrao = especie.nome_arquivo(numero, ano)

    de_outra = {n for n, s in {**no_nome, **pelo_texto}.items() if s is not None and s != propria}
    if propria is not None and any(s == propria for s in pelo_texto.values()):
        # O arquivo sem sufixo é este edital: fica o nome padrão, sem os de outras séries.
        return Resolucao(ano, nomes - de_outra)
    com_o_sufixo = {n for n, s in no_nome.items() if s is not None and s == propria}
    if not de_outra and not com_o_sufixo:
        return Resolucao(ano, nomes)  # sem colisão: a regra de sempre
    if propria is None:
        return Resolucao(ano, nomes, erro=(
            f"a base tem {', '.join(sorted(de_outra))} com o mesmo número em outra série, e a série "
            "deste edital (programa e tipo no título) não foi reconhecida; confira o nome"
        ))
    ilegiveis = [n for n in sem_sufixo if pelo_texto[n] is None]
    if ilegiveis:
        return Resolucao(ano, nomes, erro=(
            f"o número colide na base ({', '.join(sorted(de_outra | com_o_sufixo))}) e não deu para "
            f"saber a série de {', '.join(ilegiveis)} (sem texto legível); confira se é este edital"
        ))
    ano_com_serie = f"{ano} {propria}"
    outras = ", ".join(f"{n} ({no_nome[n] or pelo_texto.get(n)})" for n in sorted(de_outra))
    aviso = (
        f"{padrao}: a base tem o mesmo número em outra série ({outras}); este edital ({propria}) fica "
        f"como {especie.nome_arquivo(numero, ano_com_serie)}"
        if de_outra else f"{padrao}: a base já tem este edital com a série no nome ({', '.join(sorted(com_o_sufixo))})"
    )
    return Resolucao(ano_com_serie, (nomes - set(familia)) | com_o_sufixo, aviso=aviso)


@dataclass
class LeitorDeSeries:
    """Lê (uma vez por arquivo) a série dos arquivos da base. `gravadas`: série dos arquivos
    gravados nesta execução (na simulação, o arquivo não existe para ser lido)."""

    pasta_dbf: Path
    gravadas: dict[str, str | None] = field(default_factory=dict)
    _cache: dict[str, str | None] = field(default_factory=dict)

    def serie_do_arquivo(self, especie: Especie, nome: str) -> str | None:
        chave = unicodedata.normalize("NFC", nome).casefold()
        if chave in self.gravadas:
            return self.gravadas[chave]
        if chave not in self._cache:
            leitura = ler_pdf(self.pasta_dbf / nome)
            legivel = leitura.status is StatusLeitura.OK
            self._cache[chave] = serie_do_texto(sem_moldura_da_base(leitura.texto), especie) if legivel else None
        return self._cache[chave]

    def anotar_gravado(self, nome: str, serie: str | None) -> None:
        self.gravadas[unicodedata.normalize("NFC", nome).casefold()] = serie
