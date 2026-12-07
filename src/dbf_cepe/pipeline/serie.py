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
  - a errata segue o nome do edital que corrige; com o número em mais de uma série, sempre com a
    série ("Edital 016-2011 PEAP Errata.pdf", também a do edital sem sufixo; ver
    `alvo_da_errata`).

O edital que já está na base nunca é renomeado: o primeiro a chegar fica com o nome padrão. A
errata sem a série no nome, de um número que passou a ter mais de uma série, é renomeada para o
nome com a série (decisão de 04/12/2026; ver `erratas_a_renomear`).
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


# Séries de editais da DBM fora dos programas da DBF, que a base guarda com o nome no sufixo. Só
# servem para reconhecer o nome do arquivo da base como outra série (o edital novo destas séries
# fica fora do escopo). "EDITAL DE CREDENCIAMENTO MÁQUINAS PESADAS DBM Nº 001/2011" (23/07/2011;
# Decreto nº 33.719/2009 e Portaria SF nº 136/2009): "Edital 001-2011 Máquinas Pesadas.pdf"
# (base da DBF, 07/12/2026).
SERIES_FORA_DOS_PROGRAMAS = ("Maquinas Pesadas",)


def series_possiveis(especie: Especie) -> list[str]:
    """As séries que um nome de arquivo pode trazer, da mais longa para a mais curta."""
    siglas = [p.sigla for p in especie.programas or ()]
    series = [f"{s} {c}".strip() for s in siglas for c in set(_COMPLEMENTO.values())]
    if especie.programas:  # só a espécie com séries (o edital)
        series += SERIES_FORA_DOS_PROGRAMAS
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
        # Sufixo no nome que não é série conhecida ("Edital 001-2011 Máquinas Pesadas.pdf"): revisão
        # manual também (escolha da DBF, 07/12/2026), com o que fazer.
        fora_do_padrao = [n for n in ilegiveis if unicodedata.normalize("NFC", n).casefold() != padrao.casefold()]
        dica = (
            f"; o nome de {', '.join(fora_do_padrao)} tem um sufixo que não é série conhecida: confira o "
            f"arquivo e renomeie-o à mão com a série (sigla do programa e, fora o credenciamento, o tipo: "
            f"\"{especie.nome_arquivo(numero, f'{ano} PEAP Renovacao')}\"), ou corrija o nome se for este edital"
            if fora_do_padrao else ""
        )
        return Resolucao(ano, nomes, erro=(
            f"o número colide na base ({', '.join(sorted(de_outra | com_o_sufixo))}) e não deu para "
            f"saber a série de {', '.join(ilegiveis)} (sem texto legível); confira se é este edital{dica}"
        ))
    ano_com_serie = f"{ano} {propria}"
    outras = ", ".join(f"{n} ({no_nome[n] or pelo_texto.get(n)})" for n in sorted(de_outra))
    aviso = (
        f"{padrao}: a base tem o mesmo número em outra série ({outras}); este edital ({propria}) fica "
        f"como {especie.nome_arquivo(numero, ano_com_serie)}"
        if de_outra else f"{padrao}: a base já tem este edital com a série no nome ({', '.join(sorted(com_o_sufixo))})"
    )
    return Resolucao(ano_com_serie, (nomes - set(familia)) | com_o_sufixo, aviso=aviso)


# ----------------------------------------------------------------------------
# Errata de edital de número com mais de uma série
# ----------------------------------------------------------------------------

# Na errata, o trecho corrigido ("onde se lê: ... leia-se") e o CACEPE da empresa apontam o edital.
_ONDE_SE_LE = re.compile(r"onde\s+se\s+l[êe]\s*:?\s*(?P<trecho>.+?)\s*,?\s*leia[\s-]*se", re.IGNORECASE | re.DOTALL)
_CACEPE = re.compile(r"\b\d{7}-\d{2}\b")


def _palavras(texto: str) -> str:
    return " " + " ".join(re.findall(r"\w+", _sem_acento(texto).casefold())) + " "


def erratas_do_numero(especie: Especie, numero: str, ano: str, nomes: Iterable[str]) -> list[str]:
    """As erratas da base de qualquer edital deste número: 'Edital 016-2011 Errata.pdf' e
    'Edital 016-2011 PEAP Errata 2.pdf'."""
    def e_errata(nome: str) -> bool:
        if especie.e_errata(nome, numero, ano):
            return True
        serie = serie_no_nome(nome, especie, numero, ano)
        return serie is not None and especie.e_errata(nome, numero, f"{ano} {serie}")
    return sorted(n for n in nomes if e_errata(n))


def _editais_do_numero(
    especie: Especie, numero: str, ano: str, nomes: set[str], serie_do_arquivo: Callable[[str], str | None]
) -> tuple[list[str], dict[str, str | None], dict[str, str | None]]:
    """Os editais (não as erratas) do número na base, a série no nome de cada um e a série de
    cada um (pelo nome ou, sem sufixo, pelo texto)."""
    originais = sorted(
        n for n in nomes
        if especie.e_da_familia(n, numero, ano) and n not in erratas_do_numero(especie, numero, ano, [n])
    )
    no_nome = {n: serie_no_nome(n, especie, numero, ano) for n in originais}
    series = {n: no_nome[n] or serie_do_arquivo(n) for n in originais}
    return originais, no_nome, series


def alvo_da_errata(
    especie: Especie,
    numero: str,
    ano: str | None,
    texto_errata: str,
    nomes_na_base: Iterable[str],
    serie_do_arquivo: Callable[[str], str | None],
    texto_do_arquivo: Callable[[str], str | None],
) -> Resolucao:
    """A chave do edital que a errata corrige (decisão de 04/12/2026). Com um edital só deste
    número (ou nenhum), vale o nome dele ("Edital 016-2011 Errata.pdf"). Com mais de uma série, a
    chave tem a série ("Edital 016-2011 PEAP Errata.pdf"), mesmo que o edital esteja sem sufixo na
    base; o edital é o da série que a errata cita ou o único cujo texto traz o trecho corrigido
    ou o CACEPE dela; sem um só, revisão manual."""
    nomes = set(nomes_na_base)
    if not especie.usa_ano or not ano:
        return Resolucao(ano, nomes)
    originais, no_nome, series = _editais_do_numero(especie, numero, ano, nomes, serie_do_arquivo)
    distintas = {s for s in series.values()}
    if len(distintas) <= 1:
        # Um edital só (ou nenhum): o nome dele, com a série se ela estiver no nome.
        com_sufixo = {s for s in no_nome.values() if s}
        return Resolucao(f"{ano} {com_sufixo.pop()}" if len(com_sufixo) == 1 else ano, nomes)
    if None in distintas:
        sem = sorted(n for n, s in series.items() if s is None)
        return Resolucao(ano, nomes, erro=(
            f"a base tem editais deste número em mais de uma série e não deu para saber a série de "
            f"{', '.join(sem)}; confira de qual é a errata e grave à mão"
        ))
    citada = serie_do_texto(texto_errata, especie)
    escolhida = citada if citada in distintas else None
    if escolhida is None:
        pistas = [_palavras(m["trecho"]) for m in _ONDE_SE_LE.finditer(texto_errata) if _palavras(m["trecho"]).strip()]
        pistas += [_palavras(c) for c in _CACEPE.findall(texto_errata)]
        if pistas:
            # Vale a pista que está no texto de uma série só (um "2011" corrigido está em todos);
            # as que apontam uma série só têm de concordar.
            textos = {n: _palavras(texto_do_arquivo(n) or "") for n in originais}
            apontadas = set()
            for pista in pistas:
                com_a_pista = {series[n] for n, t in textos.items() if pista in t}
                if len(com_a_pista) == 1:
                    apontadas |= com_a_pista
            escolhida = apontadas.pop() if len(apontadas) == 1 else None
    if escolhida is None:
        return Resolucao(ano, nomes, erro=(
            f"a base tem editais deste número em mais de uma série ({', '.join(sorted(originais))}) e a "
            "errata não diz de qual é (nem a série, nem um trecho ou CACEPE que só um deles tenha); "
            "confira e grave à mão"
        ))
    # Com o número em mais de uma série, a errata leva sempre a série no nome, também a do
    # edital sem sufixo (decisão de 04/12/2026): "Edital 016-2011 PEAP Errata.pdf".
    da_serie = [n for n in originais if series[n] == escolhida]
    return Resolucao(f"{ano} {escolhida}", nomes, aviso=(
        f"errata de {especie.nome} {numero}/{ano}: a base tem o número em mais de uma série; ela corrige "
        f"{', '.join(sorted(da_serie))} ({escolhida})"
    ))


@dataclass(frozen=True)
class Renomeacoes:
    """As erratas sem a série no nome a renomear (`pares`: de, para, chave nova) e as que não
    deu para saber de qual edital são (`problemas`)."""

    pares: list[tuple[str, str, str]]
    problemas: list[str]


def erratas_a_renomear(
    especie: Especie,
    numero: str,
    ano: str | None,
    nomes_na_base: Iterable[str],
    serie_do_arquivo: Callable[[str], str | None],
    texto_do_arquivo: Callable[[str], str | None],
) -> Renomeacoes:
    """Com o número em mais de uma série na base, as erratas sem a série no nome ("Edital
    016-2011 Errata.pdf", gravada antes da colisão ou à mão) ganham a série do edital que corrigem,
    como as novas (decisão de 04/12/2026): "Edital 016-2011 PEAP Errata.pdf". O edital é achado
    pelo texto da errata, como o de uma errata nova (`alvo_da_errata`). A ordem segue a dos nomes
    antigos, depois das erratas que já têm a série ("PEAP Errata 2" se já há uma "PEAP Errata")."""
    nomes = set(nomes_na_base)
    if not especie.usa_ano or not ano:
        return Renomeacoes([], [])
    todas = erratas_do_numero(especie, numero, ano, nomes)
    sem_serie = [n for n in todas if serie_no_nome(n, especie, numero, ano) is None]
    if not sem_serie:
        return Renomeacoes([], [])
    _, _, series = _editais_do_numero(especie, numero, ano, nomes, serie_do_arquivo)
    if len(set(series.values())) <= 1:
        return Renomeacoes([], [])  # sem colisão: o nome sem a série é o certo
    sem_serie.sort(key=lambda n: (especie.ordem_da_errata(n, numero, ano) or 10**6, n.casefold()))
    problemas: list[str] = []
    por_serie: dict[str, list[str]] = {}
    for nome in sem_serie:
        texto = texto_do_arquivo(nome)
        if texto is None:
            problemas.append(f"{nome} não tem texto legível")
            continue
        alvo = alvo_da_errata(especie, numero, ano, texto, nomes, serie_do_arquivo, texto_do_arquivo)
        serie = (alvo.ano or "").partition(" ")[2]
        if alvo.erro is not None or not serie:
            problemas.append(f"{nome}: {alvo.erro or 'não deu para saber de qual edital é'}")
            continue
        por_serie.setdefault(serie, []).append(nome)
    ocupados = {_chave(n) for n in nomes}
    pares = []
    for serie, antigas in sorted(por_serie.items()):
        chave = f"{ano} {serie}"
        ordens = [especie.ordem_da_errata(n, numero, chave) or 1 for n in todas if especie.e_errata(n, numero, chave)]
        proxima = max(ordens, default=0) + 1
        for antiga in antigas:
            novo = especie.nome_da_errata(numero, chave, proxima)
            proxima += 1
            if _chave(novo) in ocupados:  # não acontece com os nomes da regra; nunca sobrescreve
                problemas.append(f"{antiga}: {novo} já existe na base")
                continue
            ocupados.add(_chave(novo))
            pares.append((antiga, novo, chave))
    return Renomeacoes(pares, problemas)


def _chave(nome: str) -> str:
    return unicodedata.normalize("NFC", nome).casefold()


@dataclass
class LeitorDeSeries:
    """Lê (uma vez por arquivo) o texto e a série dos arquivos da base. `gravadas`: série dos
    arquivos gravados nesta execução (na simulação, o arquivo não existe para ser lido)."""

    pasta_dbf: Path
    gravadas: dict[str, str | None] = field(default_factory=dict)
    _textos: dict[str, str | None] = field(default_factory=dict)

    def texto_do_arquivo(self, nome: str) -> str | None:
        chave = unicodedata.normalize("NFC", nome).casefold()
        if chave not in self._textos:
            leitura = ler_pdf(self.pasta_dbf / nome)
            legivel = leitura.status is StatusLeitura.OK
            self._textos[chave] = sem_moldura_da_base(leitura.texto) if legivel else None
        return self._textos[chave]

    def serie_do_arquivo(self, especie: Especie, nome: str) -> str | None:
        chave = unicodedata.normalize("NFC", nome).casefold()
        if chave in self.gravadas:
            return self.gravadas[chave]
        texto = self.texto_do_arquivo(nome)
        return serie_do_texto(texto, especie) if texto is not None else None

    def anotar_gravado(self, nome: str, serie: str | None) -> None:
        self.gravadas[unicodedata.normalize("NFC", nome).casefold()] = serie

    def renomeado(self, de: str, para: str) -> None:
        """O arquivo `de` da base vai passar a se chamar `para`: chame ANTES de renomear (o texto
        é lido pelo nome antigo; na simulação, o arquivo com o nome novo não existe)."""
        texto = self.texto_do_arquivo(de)
        self._textos[_chave(para)] = texto
        if _chave(de) in self.gravadas:
            self.gravadas[_chave(para)] = self.gravadas[_chave(de)]
