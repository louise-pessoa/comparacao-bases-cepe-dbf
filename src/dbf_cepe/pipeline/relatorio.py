"""Modo `--separar` (relatório dos cadernos): lista os atos de cada caderno, o tipo, o programa
da DBF e se já existem na base; com `--gravar`, grava os inéditos em pendentes; com
`--comparar`, compara o texto com o PDF da base. Chamado por `main.py`."""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from dbf_cepe.pipeline import comparacao
from dbf_cepe.config import (
    Configuracao,
    ErroConfiguracao,
)
from dbf_cepe.pipeline.duplicidade import (
    PastaDbfIndisponivel, carregar_indice, chave_nome, ja_existe, listar_nomes, recusar_vazia_com_registro,
)
from dbf_cepe.pipeline.publicacao import Publicacao, hash_do_texto
from dbf_cepe.pipeline.registro import Registro
from dbf_cepe.pipeline.republicacao import Acao, planejar
from dbf_cepe.pipeline.serie import LeitorDeSeries, erratas_do_numero, resolver, serie_do_texto
from dbf_cepe.pipeline.exportador import ErroExportacao, gravar_pdf_do_ato
from dbf_cepe.leitura.cascata import LEITURAS_DIVERGENTES, aplicar_cascata
from dbf_cepe.leitura.identificador import identificar
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.leitura import criterio
from dbf_cepe.pipeline import limpeza
from dbf_cepe import saida
from dbf_cepe.regras.especies import DECRETO
from dbf_cepe.regras.programas import cita_programa_so_no_corpo, programas_do_ato
from dbf_cepe.leitura.separador import (
    AtoSeparado, ErrataSeparada, ErroSeparacao, ResultadoSeparacao, data_do_caderno, separar_caderno,
)
from dbf_cepe.pipeline import errata as modulo_errata

log = logging.getLogger("pipeline")

JA_EXISTE_BASE_IMAGEM = "já existe na DBF (PDF da base é imagem ou ilegível; não comparado)"
# Decreto de norma do programa (tipo ALTERACAO_NORMA) que a base não tem: não é gravado.
NORMA_SEM_EMPRESA = "NORMA SEM EMPRESA"


@dataclass
class ResumoRelatorio:
    """Acumule contagens, situações e comparações exibidas no relatório da separação."""
    cadernos: int = 0
    atos: int = 0
    avisos: int = 0  # pontos de atenção (cabeçalho suspeito, fecho ausente, repetido...)
    falhas: int = 0  # atos que não puderam ser gravados em dados/pendentes
    situacoes: Counter[str] = field(default_factory=Counter)
    comparacoes: list[tuple[str, comparacao.Comparacao]] = field(default_factory=list)
    # Decretos de programa da DBF que nenhum nível da leitura em cascata aprovou (revisão
    # manual): "Decreto N.pdf (caderno, p. X): motivos".
    reprovados_dbf: list[str] = field(default_factory=list)
    # Editais da DBF de número que colide na base e cuja série não deu para decidir (revisão
    # manual, pipeline/serie.py): "Edital NNN-AAAA.pdf (caderno, p. X): motivo".
    series_a_conferir: list[str] = field(default_factory=list)


@dataclass
class SeriesDaBase:
    """Nomes reais da base e leitor da série dos arquivos (editais de mesmo número)."""

    nomes: set[str]
    leitor: LeitorDeSeries


def _carregar_indice_do_relatorio(
    cfg: Configuracao, gravar: bool, permitir_pasta_vazia: bool = False
) -> set[str] | None:
    """Índice da base da DBF. No relatório puro, a falta dela só gera aviso; ao
    gravar é erro, porque sem ela um ato que a DBF já tem seria gravado."""
    if cfg.pasta_dbf is None:
        if gravar:
            raise ErroConfiguracao(
                "PASTA_DBF não está definida: sem a base da DBF não dá para saber "
                "quais atos já existem, então nada será gravado."
            )
        log.warning("PASTA_DBF não definida; não dá para dizer o que já existe.")
        return None
    try:
        return carregar_indice(cfg.pasta_dbf, permitir_pasta_vazia)
    except PastaDbfIndisponivel as erro:
        if gravar:
            raise
        log.warning("Base da DBF indisponível; não dá para dizer o que já existe: %s", erro)
        return None


@dataclass
class ContextoDaGravacao:
    """Para `--gravar` com cadernos datados: o registro de publicações (só lido) e os
    nomes reais da base."""

    registro: Registro
    nomes_na_base: set[str]
    # Textos (hash) de cada número nos cadernos desta execução: dois textos diferentes do
    # mesmo número são sinal de republicação (ver republicacao.planejar).
    textos_no_lote: dict[tuple[str, str, str | None], set[str]] = field(default_factory=dict)


# Erratas (fase 5): situação da errata gravada em pendentes, no log e no manifesto.
ERRATA_GRAVADA = "ERRATA"


def _relatar_caderno(
    cfg: Configuracao,
    caderno: Path,
    indice: set[str] | None,
    gravar: bool,
    resumo: ResumoRelatorio,
    comparar: bool = False,
    contexto: ContextoDaGravacao | None = None,
    resultado: ResultadoSeparacao | None = None,
    no_escopo: set[tuple[str, str, str | None]] | None = None,
    series: SeriesDaBase | None = None,
) -> None:
    # Cada ato passa pelo critério da leitura em cascata; o reprovado em todos os níveis
    # sai com um aviso (revisão manual).
    if resultado is None:
        resultado = _separar(caderno)
    saida.bloco(
        log, f"{caderno.name} ({resultado.paginas} p., {len(resultado.atos)} ato(s))", chave=caderno.name
    )
    resumo.cadernos += 1
    resumo.atos += len(resultado.atos)
    gravados: set[str] = set()
    falhas_antes = resumo.falhas
    decretos_dbf: list[dict[str, object]] = []  # para a limpeza dos cadernos (manifesto)
    for ato in resultado.atos:
        with saida.item(ato.nome_padrao or ato.rotulo):
            _relatar_ato(cfg, caderno, ato, indice, gravar, resumo, comparar, contexto, gravados, decretos_dbf,
                         series)
    for errata in resultado.erratas:
        with saida.item(errata.rotulo):
            _relatar_errata(cfg, errata, indice, gravar, resumo, contexto, no_escopo or set(), decretos_dbf)
    for aviso in resultado.avisos:
        log.warning("%s", aviso)
    resumo.avisos += len(resultado.avisos)
    if contexto is not None and data_do_caderno(caderno.name) is not None:
        # Só com --gravar (há contexto). O caderno foi processado até o fim: a limpeza (pipeline/limpeza.py) confere isto
        # antes de apagá-lo.
        limpeza.registrar_processamento(
            caderno, len(resultado.atos), decretos_dbf, resumo.falhas - falhas_antes,
            resultado.paginas_digitalizadas,
        )


# A leitura que confere com a base, entre duas divergentes: o mesmo limite do lote histórico
# para "o arquivo da base é este ato" (ferramentas/lote_historico.py, SIMILARIDADE_MINIMA).
SIMILARIDADE_PARA_A_BASE_DECIDIR = 0.95


def _decidido_pela_base(cfg: Configuracao, ato: AtoSeparado, indice: set[str], resumo: ResumoRelatorio) -> AtoSeparado:
    """Leituras divergentes (leitura/cascata.py) de um ato que a base já tem: vale a leitura que
    confere com o arquivo da base (decisão de 07/12/2026: a base decide). Nenhuma, ou as duas:
    continua reprovado, com a semelhança de cada uma no aviso."""
    nome = ato.nome_padrao
    if nome is None or ato.leitura_por_coluna is None or not ja_existe(indice, nome):
        return ato
    assert cfg.pasta_dbf is not None
    leituras = {"leitura normal": ato.texto, "leitura por coluna": ato.leitura_por_coluna}
    comparadas = {k: comparacao.comparar_com_base(t, cfg.pasta_dbf / nome, cfg) for k, t in leituras.items()}
    if not all(c.lido for c in comparadas.values()):
        return ato
    conferem = [k for k, c in comparadas.items() if c.identico or c.similaridade >= SIMILARIDADE_PARA_A_BASE_DECIDIR]
    semelhancas = ", ".join(f"{k} {c.similaridade:.0%}" for k, c in comparadas.items())
    if len(conferem) != 1:
        aviso = f"leituras divergentes; nenhuma confere com {nome} da base ({semelhancas})"
        return replace(ato, avisos=(*ato.avisos, aviso))
    (escolhida,) = conferem
    saida.aviso(log, "leituras divergentes: vale a %s, que confere com %s da base (%s)", escolhida, nome, semelhancas)
    resumo.avisos += 1
    return replace(
        ato, texto=leituras[escolhida], nivel_de_leitura=1 if escolhida == "leitura normal" else 3, reprovacao=(),
        avisos=tuple(a for a in ato.avisos if "leitura por coluna aprovam, mas divergem" not in a),
    )


def _ano(ato: AtoSeparado) -> int | None:
    """Ano da publicação (período de digitalização ruim do OCR)."""
    return ato.data_publicacao.year if ato.data_publicacao else None


def _relatar_ato(
    cfg: Configuracao,
    caderno: Path,
    ato: AtoSeparado,
    indice: set[str] | None,
    gravar: bool,
    resumo: ResumoRelatorio,
    comparar: bool,
    contexto: ContextoDaGravacao | None,
    gravados: set[str],
    decretos_dbf: list[dict[str, object]],
    series: SeriesDaBase | None = None,
) -> None:
    # Edital de número que a base já tem em outra série: o nome ganha a série (pipeline/serie.py).
    chave_no_lote = (ato.especie.nome, ato.numero, ato.chave_ano)
    erro_de_serie, nomes_da_serie = None, None
    if series is not None and ato.especie.usa_ano and ato.chave_ano and ato.nivel_de_leitura is not None:
        if criterio.da_dbf(ato):
            especie = ato.especie
            resolucao = resolver(especie, ato.numero, ato.chave_ano, ato.texto, series.nomes,
                                 lambda n: series.leitor.serie_do_arquivo(especie, n))
            erro_de_serie, nomes_da_serie = resolucao.erro, resolucao.nomes
            if resolucao.aviso is not None:
                saida.aviso(log, "%s", resolucao.aviso)
                resumo.avisos += 1
            if resolucao.erro is None:
                ato = replace(ato, ano=resolucao.ano)
    if ato.reprovacao == (LEITURAS_DIVERGENTES,) and indice is not None and cfg.pasta_dbf is not None:
        ato = _decidido_pela_base(cfg, ato, indice, resumo)
    # Sem o ano que o nome exige (edital), o rótulo só serve ao log: o ato vai para revisão.
    nome = ato.nome_padrao or ato.rotulo
    ident = identificar(ato.texto)
    tipo = ident.tipo.nome if ident.tipo else "tipo não reconhecido"
    programas = programas_do_ato(ato.texto, ato.especie)
    e_da_dbf = criterio.da_dbf(ato)
    if ato.nivel_de_leitura is None and e_da_dbf:
        resumo.reprovados_dbf.append(
            f"{nome} ({caderno.name}, p. {ato.pagina_inicial}): {', '.join(ato.reprovacao)}"
        )
    paginas = (
        f"p. {ato.pagina_inicial}"
        if ato.pagina_inicial == ato.pagina_final
        else f"p. {ato.pagina_inicial}-{ato.pagina_final}"
    )
    if not e_da_dbf:
        situacao = "fora do escopo da DBF"
        if ato.especie.orgaos_do_escopo is not None and ato.orgao is None and programas:
            saida.aviso(
                log, "cita programa da DBF (%s), mas o cabeçalho não traz o órgão; "
                "tratado como fora do escopo, confira", "+".join(p.sigla for p in programas),
            )
            resumo.avisos += 1
        elif criterio.fora_por_ementa_sem_tipo(ato):
            saida.aviso(
                log, "cita um programa da DBF só nos considerandos e a ementa não tem tipo "
                "reconhecido; tratado como fora do escopo, confira",
            )
            resumo.avisos += 1
        elif cita_programa_so_no_corpo(ato.texto, ato.especie):
            saida.aviso(
                log, "cita um programa da DBF só no corpo do texto; confira se não é um ato da DBF"
            )
            resumo.avisos += 1
    elif ato.nome_padrao is None:
        situacao = "REVISÃO MANUAL (o nome do arquivo exige o ano e o cabeçalho não o traz; não gravado)"
    elif erro_de_serie is not None:
        situacao = f"{limpeza.REVISAO_MANUAL} ({erro_de_serie}; não gravado)"
        resumo.series_a_conferir.append(f"{nome} ({caderno.name}, p. {ato.pagina_inicial}): {erro_de_serie}")
    elif gravar and ato.nivel_de_leitura is None:
        # Nenhum nível da leitura em cascata aprovou o texto (cortado ou misturado):
        # não vai para pendentes, para não chegar à base com texto errado.
        situacao = f"REVISÃO MANUAL (reprovado no critério de leitura: {', '.join(ato.reprovacao)}; não gravado)"
    elif tipo == "ALTERACAO_NORMA" and not (indice is not None and ja_existe(indice, nome)):
        # Norma do programa, sem empresa (34.560/2010, 37.653/2011...): a base só guarda atos
        # de empresa e nenhum destes está nela (decisão de 03/12/2026). Não vai para pendentes.
        situacao = f"{NORMA_SEM_EMPRESA} (a base não guarda decreto de norma de programa; não gravado)"
        saida.aviso(log, "decreto de norma do programa, sem empresa: não gravado; confira se a base deveria tê-lo")
        resumo.avisos += 1
    elif gravar and indice is not None and ato.data_publicacao is not None and ato.caderno:
        situacao = _gravar_publicacao(cfg, ato, nome, contexto, resumo, chave_no_lote, nomes_da_serie)
    elif indice is not None and ja_existe(indice, nome):
        situacao = "já existe na DBF"
        if comparar and cfg.pasta_dbf is not None:
            situacao += _comparar_com_a_base(cfg.pasta_dbf / nome, nome, ato, resumo, cfg)
    elif indice is None:
        situacao = "base da DBF não consultada"
    elif gravar:
        situacao = _gravar_inedito(cfg, ato, nome, gravados, resumo)
    else:
        situacao = "INÉDITO"
    resumo.situacoes[situacao.split(" (")[0]] += 1
    if e_da_dbf:
        # A base em imagem sem comparação fica separada no manifesto: a limpeza guarda o caderno.
        no_manifesto = limpeza.BASE_EM_IMAGEM if situacao == JA_EXISTE_BASE_IMAGEM else situacao.split(" (")[0]
        anotacao: dict[str, object] = {"numero": ato.numero, "pagina": ato.pagina_inicial, "situacao": no_manifesto}
        if ato.especie is not DECRETO:  # o manifesto sem "especie" é de decreto
            anotacao.update(especie=ato.especie.nome, ano=ato.chave_ano)
        decretos_dbf.append(anotacao)
    programa = "+".join(p.sigla for p in programas) or "-"
    for aviso in ato.avisos:
        saida.aviso(log, "%s", aviso)
    resumo.avisos += bool(ato.avisos)
    saida.linha_do_item(log, "%s | %s | %s | %s | %s", nome, paginas, tipo, programa, situacao)


def _relatar_errata(
    cfg: Configuracao,
    errata: ErrataSeparada,
    indice: set[str] | None,
    gravar: bool,
    resumo: ResumoRelatorio,
    contexto: ContextoDaGravacao | None,
    no_escopo: set[tuple[str, str, str | None]],
    decretos_dbf: list[dict[str, object]],
) -> None:
    """Errata de decreto ou edital (ver pipeline/errata.py)."""
    referido = modulo_errata.AtoReferido(errata.especie, errata.numero, errata.ano, errata.orgao)
    nomes = contexto.nomes_na_base if contexto is not None else indice
    entra, motivo = modulo_errata.escopo(referido, errata.texto, nomes, no_escopo)
    nome = errata.rotulo
    original = errata.nome_do_original or f"{errata.especie.nome} {errata.numero}"
    onde = f"p. {errata.pagina_inicial}, coluna {errata.coluna or '?'}"
    arquivada = _errata_arquivada(cfg, errata, nomes) if entra and nomes is not None else None
    if not entra:
        situacao = f"fora do escopo da DBF ({motivo})"
    elif arquivada is not None:
        situacao = f"já existe na DBF ({arquivada} traz esta errata)"
    elif errata.coluna is None:
        situacao = f"{limpeza.REVISAO_MANUAL} (a coluna da errata não foi achada na página; não gravada)"
    elif gravar and indice is not None and contexto is not None and errata.data_publicacao and errata.caderno:
        situacao = _gravar_errata(cfg, errata, motivo, contexto, resumo)
    elif indice is None:
        situacao = "base da DBF não consultada"
    else:
        situacao = f"{ERRATA_GRAVADA} ({motivo})"
    resumo.situacoes[situacao.split(" (")[0]] += 1
    if entra:
        decretos_dbf.append({
            "numero": errata.numero, "pagina": errata.pagina_inicial, "situacao": situacao.split(" (")[0],
            "especie": modulo_errata.especie_no_registro(errata.especie), "ano": errata.chave_ano,
        })
    if entra:  # o aviso de leitura (coluna não achada) só importa para a errata da DBF
        for aviso in errata.avisos:
            saida.aviso(log, "%s", aviso)
        resumo.avisos += bool(errata.avisos)
    saida.linha_do_item(log, "%s | %s | errata de %s | %s", nome, onde, original, situacao)


def _errata_arquivada(cfg: Configuracao, errata: ErrataSeparada, nomes: set[str]) -> str | None:
    """O arquivo de errata da base que já traz o texto desta errata, ou None. A base com outra
    errata do mesmo ato não impede a gravação: esta vira a próxima ("Errata 2"; o lote decide)."""
    if cfg.pasta_dbf is None:
        return None
    especie, ano = errata.especie, errata.chave_ano
    existentes = (
        erratas_do_numero(especie, errata.numero, ano, nomes) if especie.usa_ano and ano  # com a série no nome
        else modulo_errata.erratas_na_base(especie, errata.numero, errata.ano, nomes)
    )
    for existente in existentes:
        leitura = ler_pdf(cfg.pasta_dbf / existente)
        if leitura.status is StatusLeitura.OK and modulo_errata.contem_a_errata(leitura.texto, errata.texto):
            return existente
    return None


def _gravar_errata(
    cfg: Configuracao, errata: ErrataSeparada, motivo: str, contexto: ContextoDaGravacao, resumo: ResumoRelatorio
) -> str:
    assert errata.nome_padrao is not None and errata.data_publicacao is not None and errata.caderno
    publicacao = Publicacao(errata.data_publicacao, errata.caderno, errata.pagina_inicial, coluna=errata.coluna)
    especie_registro = modulo_errata.especie_no_registro(errata.especie)
    if contexto.registro.ja_registrada(especie_registro, errata.numero, errata.chave_ano, publicacao):
        return "já registrado (mesma publicação)"
    destino = cfg.pasta_temp / nome_em_pendentes(errata.nome_padrao, errata)
    if destino.exists():
        return f"{ERRATA_GRAVADA} (já está em pendentes)"
    try:
        gravar_pdf_do_ato(errata, destino)
    except ErroExportacao as erro:
        log.error("%s | falha ao gravar em pendentes: %s", errata.nome_padrao, erro)
        resumo.falhas += 1
        return f"{ERRATA_GRAVADA} (FALHA ao gravar)"
    return f"{ERRATA_GRAVADA} (gravada em pendentes: {motivo})"


def _descrever(comparado: comparacao.Comparacao) -> str:
    if not comparado.lido:
        return f" (PDF da base não lido: {comparado.detalhe})"
    if comparado.por_ocr:
        if comparado.identico:
            return f" ({comparado.detalhe}: nenhuma diferença que o OCR não explique)"
        return f" ({comparado.detalhe}: {comparado.total_trechos} diferença(s) que o OCR não explica)"
    if comparado.identico:
        return " (texto idêntico ao da base)"
    return (
        f" (texto difere da base: similaridade {comparado.similaridade:.2%}, "
        f"{comparado.so_no_ato} elemento(s) só no caderno, {comparado.so_na_base} só na base)"
    )


def _comparar_com_a_base(
    pdf_base: Path, nome: str, ato: AtoSeparado, resumo: ResumoRelatorio, cfg: Configuracao | None = None
) -> str:
    comparado = comparacao.comparar_com_base(ato.texto, pdf_base, cfg, _ano(ato))
    resumo.comparacoes.append((nome, comparado))
    for trecho in comparado.trechos:
        saida.detalhe(log, "diferença: %s", trecho)
    if comparado.total_trechos > len(comparado.trechos):
        saida.detalhe(log, "... e mais %d diferença(s)", comparado.total_trechos - len(comparado.trechos))
    return _descrever(comparado)


def _resumir_comparacoes(resumo: ResumoRelatorio) -> None:
    if not resumo.comparacoes:
        return
    lidas = [(n, c) for n, c in resumo.comparacoes if c.lido and not c.por_ocr]
    por_ocr = [(n, c) for n, c in resumo.comparacoes if c.lido and c.por_ocr]
    saida.bloco(log, f"COMPARAÇÃO COM A BASE ({len(resumo.comparacoes)} decreto(s) que já existem)")
    log.info("%5d  texto idêntico", sum(c.identico for _, c in lidas))
    faixas = ((0.99, "similaridade de 99% a menos de 100%"), (0.95, "similaridade de 95% a menos de 99%"), (0.0, "similaridade abaixo de 95%"))
    restantes = [(n, c) for n, c in lidas if not c.identico]
    for piso, titulo in faixas:
        da_faixa = [(n, c) for n, c in restantes if c.similaridade >= piso]
        log.info("%5d  %s", len(da_faixa), titulo)
        restantes = [(n, c) for n, c in restantes if c.similaridade < piso]
    if por_ocr:
        log.info("%5d  base lida por OCR, sem diferença que o OCR não explique", sum(c.identico for _, c in por_ocr))
        log.info("%5d  base lida por OCR, com diferença (vai para conferir)", sum(not c.identico for _, c in por_ocr))
    so_ruido = sum(c.so_ruido_no_periodo_ruim for _, c in resumo.comparacoes)
    if so_ruido:
        log.info("%5d  base lida por OCR no período ruim, só ruído (não comparado)", so_ruido)
    log.info("%5d  PDF da base não lido", len(resumo.comparacoes) - len(lidas) - len(por_ocr) - so_ruido)
    diferentes = sorted((par for par in lidas if not par[1].identico), key=lambda par: par[1].similaridade)
    if diferentes:
        log.info("Menos parecidos:")
    for nome, comparado in diferentes[:20]:
        log.info("  %6.2f%%  %s", comparado.similaridade * 100, nome)


def nome_em_pendentes(nome: str, ato: AtoSeparado | ErrataSeparada, serie: str | None = None) -> str:
    """Nome do PDF intermediário com a publicação: 'Decreto 61055 - 20260715_ResumoDiario p3.pdf'.
    Duas publicações do mesmo número (mesmo caderno ou não) não colidem em pendentes; dois
    editais do mesmo número na mesma página, com a série: '... p15 PRODEAUTO.pdf'."""
    raiz, _, extensao = nome.rpartition(".")
    caderno = (ato.caderno or "").rpartition(".")[0] or (ato.caderno or "")
    return f"{raiz} - {caderno} p{ato.pagina_inicial}{' ' + serie if serie else ''}.{extensao}"


def _separar(caderno: Path) -> ResultadoSeparacao:
    return aplicar_cascata(separar_caderno(caderno), caderno)


def _textos_no_lote(resultados: list[ResultadoSeparacao]) -> dict[tuple[str, str, str | None], set[str]]:
    textos: dict[tuple[str, str, str | None], set[str]] = {}
    for resultado in resultados:
        for ato in resultado.atos:
            textos.setdefault((ato.especie.nome, ato.numero, ato.chave_ano), set()).add(hash_do_texto(ato.texto))
    return textos


def _gravar_publicacao(
    cfg: Configuracao,
    ato: AtoSeparado,
    nome: str,
    contexto: ContextoDaGravacao | None,
    resumo: ResumoRelatorio,
    chave_no_lote: tuple[str, str, str | None] | None = None,
    nomes_na_base: set[str] | None = None,
) -> str:
    """`--gravar` de um ato com data de publicação: a regra de republicação decide se ele
    segue para pendentes (o lote decide o nome final de novo, com a base daquele momento)."""
    assert contexto is not None and cfg.pasta_dbf is not None and ato.data_publicacao and ato.caderno
    pasta_dbf = cfg.pasta_dbf
    publicacao = Publicacao(ato.data_publicacao, ato.caderno, ato.pagina_inicial, ato.marcado_como_republicacao)

    lidos_por_ocr: set[str] = set()

    def identico(nome_base: str) -> bool | None:
        comparado = comparacao.comparar_com_base(ato.texto, pasta_dbf / nome_base, cfg, _ano(ato))
        if comparado.por_ocr:
            lidos_por_ocr.add(nome_base)
        return comparado.identico if comparado.lido else None

    chave = chave_no_lote or (ato.especie.nome, ato.numero, ato.chave_ano)
    outros_textos = contexto.textos_no_lote.get(chave, set())
    plano = planejar(
        ato.especie, ato.numero, publicacao, hash_do_texto(ato.texto), contexto.registro,
        contexto.nomes_na_base if nomes_na_base is None else nomes_na_base, identico, ano=ato.chave_ano, outra_publicacao_no_lote=len(outros_textos) > 1,
    )
    for aviso in plano.avisos:
        saida.aviso(log, "%s", aviso)
    if plano.acao is Acao.JA_REGISTRADA:
        return "já registrado (mesma publicação)"
    if plano.acao is Acao.DUPLICATA:
        if plano.arquivo_identico in lidos_por_ocr:
            return "já existe na DBF (base lida por OCR, sem diferença)"
        return "já existe na DBF (texto idêntico)"
    if plano.acao is Acao.BASE_IMAGEM:
        return JA_EXISTE_BASE_IMAGEM
    rotulo = (
        "CONFERIR DUPLICATA" if plano.acao is Acao.CONFERIR
        else "REPUBLICAÇÃO" if plano.republicacao
        else "ANTERIOR À DA BASE" if plano.renomeacoes
        else "INÉDITO"
    )
    # Dois editais do mesmo número no lote (séries de 2011): a série no nome intermediário evita
    # que o segundo pareça "já está em pendentes". O lote decide o nome final pelo texto.
    serie = serie_do_texto(ato.texto, ato.especie) if ato.especie.usa_ano and len(outros_textos) > 1 else None
    destino = cfg.pasta_temp / nome_em_pendentes(nome, ato, serie)
    if destino.exists():
        return f"{rotulo} (já está em pendentes)"
    try:
        gravar_pdf_do_ato(ato, destino)
    except ErroExportacao as erro:
        saida.erro(log, "falha ao gravar em pendentes: %s", erro)
        resumo.falhas += 1
        return f"{rotulo} (FALHA ao gravar)"
    return f"{rotulo} (gravado em pendentes: {plano.motivo})"


def _gravar_inedito(
    cfg: Configuracao, ato: AtoSeparado, nome: str, gravados: set[str], resumo: ResumoRelatorio
) -> str:
    destino = cfg.pasta_temp / nome
    if chave_nome(nome) in gravados:
        saida.aviso(
            log, "repetido neste caderno, que não tem data no nome (AAAAMMDD_...); "
            "só a primeira ocorrência foi gravada",
        )
        resumo.avisos += 1
        return "INÉDITO (repetido no caderno, não gravado)"
    if destino.exists():
        return "INÉDITO (já está em pendentes)"
    try:
        gravar_pdf_do_ato(ato, destino)
    except ErroExportacao as erro:
        saida.erro(log, "falha ao gravar em pendentes: %s", erro)
        resumo.falhas += 1
        return "INÉDITO (FALHA ao gravar)"
    gravados.add(chave_nome(nome))
    return "INÉDITO (gravado em pendentes)"


def relatorio_dos_cadernos(
    cfg: Configuracao,
    caminho: Path,
    gravar: bool = False,
    permitir_pasta_vazia: bool = False,
    comparar: bool = False,
) -> ResumoRelatorio:
    """Lista os atos de um caderno (ou de todos os PDFs de uma pasta) e o
    que o pipeline faz com cada um.

    Sem `gravar`, só lê: nada é gravado, movido ou apagado. Com `gravar`, cada
    ato de programa da DBF que a base ainda não tem vira um PDF em
    `cfg.pasta_temp` (a pasta pendentes), sem sobrescrever nada.
    """
    if caminho.is_dir():
        cadernos = sorted(p for p in caminho.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
        if not cadernos:
            raise ErroSeparacao(f"nenhum PDF na pasta {caminho}")
    else:
        cadernos = [caminho]
    opcoes = " + ".join(o for o, ligada in (("GRAVAR", gravar), ("COMPARAR", comparar)) if ligada)
    with saida.rodada(log, "SEPARAR CADERNOS" + (f" ({opcoes})" if opcoes else "")):
        return _relatorio(cfg, caminho, cadernos, gravar, permitir_pasta_vazia, comparar)


def _relatorio(
    cfg: Configuracao,
    caminho: Path,
    cadernos: list[Path],
    gravar: bool,
    permitir_pasta_vazia: bool,
    comparar: bool,
) -> ResumoRelatorio:
    log.info(
        "%d caderno(s) em %s; %s.", len(cadernos), caminho,
        "grava os inéditos em pendentes" if gravar else "só leitura",
    )
    indice = _carregar_indice_do_relatorio(cfg, gravar, permitir_pasta_vazia)
    contexto = None
    if gravar and cfg.pasta_dbf is not None:
        registro = Registro.carregar(cfg.registro)  # ilegível: ErroRegistro (nada é gravado)
        if registro.operacao_em_andamento is not None:
            log.warning("O registro tem uma operação interrompida; o próximo lote a desfaz ou conclui.")
        nomes_na_base = listar_nomes(cfg.pasta_dbf, permitir_pasta_vazia)
        recusar_vazia_com_registro(nomes_na_base, registro, cfg.pasta_dbf)
        contexto = ContextoDaGravacao(registro, nomes_na_base)
    if cfg.pasta_dbf is not None and (gravar or comparar):
        comparacao.leitor_ocr(cfg)  # configuração do OCR inválida: erro agora, antes de separar
    resumo = ResumoRelatorio()
    # Primeiro separa todos os cadernos: com --gravar, a decisão de cada ato depende de o
    # mesmo número aparecer com outro texto em outro caderno do lote.
    resultados = [_separar(caderno) for caderno in cadernos]
    if contexto is not None:
        contexto.textos_no_lote = _textos_no_lote(resultados)
    # Atos da DBF nos cadernos desta rodada: sinal de escopo da errata que os corrige.
    no_escopo = {
        modulo_errata.chave_no_lote(a.especie, a.numero, a.chave_ano)
        for r in resultados for a in r.atos if criterio.da_dbf(a)
    }
    series = None
    if cfg.pasta_dbf is not None and indice is not None:
        nomes = contexto.nomes_na_base if contexto is not None else listar_nomes(cfg.pasta_dbf, permitir_pasta_vazia)
        series = SeriesDaBase(nomes, LeitorDeSeries(cfg.pasta_dbf))
    for caderno, resultado in zip(cadernos, resultados):
        _relatar_caderno(cfg, caderno, indice, gravar, resumo, comparar, contexto, resultado, no_escopo, series)
    _resumir_comparacoes(resumo)
    saida.fechar(log)
    log.info("Total: %d caderno(s), %d ato(s).", resumo.cadernos, resumo.atos)
    for situacao, quantidade in resumo.situacoes.most_common():
        log.info("%5d  %s", quantidade, situacao)
    if resumo.falhas:
        log.error("%d ato(s) não puderam ser gravados em pendentes.", resumo.falhas)
    return resumo
