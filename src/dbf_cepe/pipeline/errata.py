"""Errata de decreto e de edital no pipeline (fase 5, 01/12/2026).

A errata não tem número próprio: a chave dela é o ato que ela corrige (espécie, número e ano),
lido do começo do texto pela mesma regra do catálogo (`regras_atos.ato_referido_da_errata`).

Escopo (`--separar --gravar`): a errata entra se o ato referido é da DBF:
  - o órgão que a errata traz não é de fora do escopo da espécie ("No EDITAL DPC Nº ..." fica fora);
  - a errata de edital sem o órgão junto do número precisa de um sinal da DBF no próprio texto
    (`_sinal_da_dbf`: DBM/DBF, "Diretoria de Benefícios Fiscais", um programa ou um CACEPE). Sem ele,
    fica fora mesmo com um edital de mesmo número na base: "PROCESSO Nº 034/2011 – EDITAL DE SELEÇÃO
    Nº 003/2011" (11/11/2011) não é da DBF (decisão de 07/12/2026);
  - e há ao menos um sinal de que o ato é da DBF: o original está na base, o ato está no escopo nos
    cadernos lidos na mesma rodada, ou a própria errata cita programa da espécie.

Arquivo na base (decisões de 30/11/2026, pelos exemplos da base):
  - errata de edital: "Edital 064-2025 Errata.pdf", só a errata, no layout do edital;
  - errata de decreto: "Decreto 58509 Errata.pdf", o decreto da base inteiro com "(Vide errata no
    final do texto.)" abaixo do título e, no fim, "ERRATA", "(Publicada no Diário Oficial de ...,
    pág. X, coluna Y.)" e o texto da errata. O decreto original continua na base. A coluna é
    obrigatória: sem ela, a errata vai para revisão manual.
  - segunda errata do mesmo ato (decisão de 01/12/2026): "Decreto 58509 Errata 2.pdf", "Errata 3"...
    (`proxima_errata`); cada arquivo traz só a sua errata. A errata que um arquivo da base já traz é
    descartada como duplicata (`contem_a_errata`).

No registro de publicações a errata é a espécie "<Espécie> Errata" ("Decreto Errata"), com o número
e o ano do ato referido.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dbf_cepe.pipeline.duplicidade import chave_nome
from dbf_cepe.pipeline.publicacao import Publicacao
from dbf_cepe.regras import especies as _regras_especies
from dbf_cepe.regras.especies import Especie
from dbf_cepe.regras.programas import programas_do_ato
from dbf_cepe.regras.regras_atos import ERRATA_LINHA, ato_referido_da_errata


def especie_no_registro(especie: Especie) -> str:
    """'Decreto Errata', 'Edital Errata': a espécie da errata no registro e no manifesto."""
    return especie.nome + especie.sufixo_errata


@dataclass(frozen=True)
class AtoReferido:
    """O ato que a errata corrige."""

    especie: Especie
    numero: str
    ano: str | None
    orgao: str | None

    @property
    def chave_ano(self) -> str | None:
        return self.especie.ano_da_chave(self.ano)

    @property
    def nome_da_errata(self) -> str | None:
        if self.especie.usa_ano and not self.ano:
            return None
        return self.especie.nome_da_errata(self.numero, self.chave_ano)


def referido_do_texto(texto: str) -> AtoReferido | None:
    """O ato referido, se o texto começa por "ERRATA" e corrige um ato de espécie ativa."""
    if not ERRATA_LINHA.match(texto.lstrip()):
        return None
    referido = ato_referido_da_errata(texto.lstrip()[:300])
    especie = {e.nome.casefold(): e for e in _regras_especies.ESPECIES_ATIVAS}.get(referido.destino)
    if especie is None or not referido.numero:
        return None
    return AtoReferido(especie, referido.numero, referido.ano, referido.orgao)


def arquivos_do_original(especie: Especie, numero: str, ano: str | None, nomes: set[str]) -> list[str]:
    """Os arquivos da base que são o ato referido (o de nome padrão primeiro), sem as erratas."""
    chave_ano = especie.ano_da_chave(ano)
    familia = [n for n in nomes if especie.e_da_familia(n, numero, chave_ano)]
    padrao = chave_nome(especie.nome_arquivo(numero, chave_ano))
    return sorted(familia, key=lambda n: (chave_nome(n) != padrao, n.casefold()))


_SINAL_DA_DBF = re.compile(
    r"\b(?:DBM|DBF)\b|Diretoria\s+de\s+Benef[íi]cios\s+Fiscais|\bCACEPE\b", re.IGNORECASE
)


def _sinal_da_dbf(texto: str, especie: Especie) -> bool:
    """A errata diz, no texto, que é da DBF: a sigla ou o nome da diretoria, um CACEPE (empresa
    credenciada) ou um programa da espécie (em qualquer parte do texto)."""
    if _SINAL_DA_DBF.search(texto):
        return True
    return any(p.padrao.search(texto) for p in especie.programas or ())


def escopo(
    referido: AtoReferido,
    texto: str,
    nomes_na_base: set[str] | None,
    no_escopo_no_lote: set[tuple[str, str, str | None]],
) -> tuple[bool, str]:
    """(entra, por quê). Ver o início do módulo."""
    especie = referido.especie
    if especie.usa_ano and not referido.ano:
        return False, "a errata não traz o ano do ato referido"
    orgao = (referido.orgao or "").upper()
    if orgao and especie.orgaos_do_escopo is not None and orgao not in especie.orgaos_do_escopo:
        return False, f"errata de ato do órgão {orgao}"
    if not orgao and especie.layout == "edital" and not _sinal_da_dbf(texto, especie):
        return False, "errata sem o órgão do ato e sem sinal da DBF no texto (DBM/DBF, programa ou CACEPE)"
    if nomes_na_base is not None:
        originais = arquivos_do_original(especie, referido.numero, referido.ano, nomes_na_base)
        if originais:
            return True, f"{originais[0]} está na base"
    if (especie.nome, referido.numero.lstrip("0"), referido.chave_ano) in no_escopo_no_lote:
        return True, "ato no escopo nos cadernos lidos"
    programas = programas_do_ato(texto, especie)
    if programas:
        return True, f"a errata cita {', '.join(p.sigla for p in programas)}"
    return False, "ato referido não está na base nem no escopo dos cadernos lidos"


def erratas_na_base(especie: Especie, numero: str, ano: str | None, nomes: set[str]) -> list[str]:
    """Os arquivos de errata do ato na base, na ordem ("... Errata.pdf", "... Errata 2.pdf", ...;
    o nome fora do padrão vai por último)."""
    chave_ano = especie.ano_da_chave(ano)
    erratas = [n for n in nomes if especie.e_errata(n, numero, chave_ano)]
    return sorted(erratas, key=lambda n: (especie.ordem_da_errata(n, numero, chave_ano) or 10**6, n.casefold()))


def proxima_errata(especie: Especie, numero: str, ano: str | None, nomes: set[str]) -> str:
    """O nome da próxima errata do ato: "... Errata.pdf" se a base não tem nenhuma; senão, a ordem
    seguinte à maior que existe ("... Errata 2.pdf"). Decisão de 01/12/2026."""
    chave_ano = especie.ano_da_chave(ano)
    existentes = erratas_na_base(especie, numero, ano, nomes)
    ordens = [especie.ordem_da_errata(n, numero, chave_ano) or 1 for n in existentes]
    return especie.nome_da_errata(numero, chave_ano, max(ordens, default=0) + 1)


def chave_no_lote(especie: Especie, numero: str, chave_ano: str | None) -> tuple[str, str, str | None]:
    return (especie.nome, numero.lstrip("0"), chave_ano)


def nota(publicacao: Publicacao) -> str | None:
    """A nota da errata de decreto; None sem a coluna."""
    from dbf_cepe.pipeline.normalizador import nota_da_publicacao

    if publicacao.coluna is None:
        return None
    return nota_da_publicacao(publicacao.data, publicacao.pagina, publicacao.coluna)


def contem_a_errata(texto_da_base: str, texto_errata: str) -> bool:
    """O texto do arquivo da base traz o texto desta errata (sem a linha "ERRATA"), na ordem e
    sem nada no meio, pela mesma régua da comparação com a base (`comparacao.palavras`)."""
    from dbf_cepe.pipeline.comparacao import palavras, sem_moldura_da_base

    corpo = texto_errata.lstrip().split("\n", 1)[1] if "\n" in texto_errata.strip() else ""
    procurado = palavras(corpo)
    if not procurado:
        return False
    separador = "\x1f"
    return separador + separador.join(procurado) + separador in (
        separador + separador.join(palavras(sem_moldura_da_base(texto_da_base))) + separador
    )
