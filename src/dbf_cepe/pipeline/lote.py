"""Modo lote (etapas 2 a 5): processa os PDFs da pasta temporária (PASTA_TEMP), um ato por
PDF: identificação -> duplicidade/republicação -> normalização -> gravação na base da DBF.
Chamado por `main.py` (python main.py [--simular]).

Duas passagens:
  1. lê a publicação (data do caderno, caderno, página) de cada PDF de pendentes, que
     vem nos metadados gravados por `--separar --gravar` (ver publicacao.py), e ordena
     o lote cronologicamente (data; no mesmo dia, normal antes de Extra; página);
  2. processa nessa ordem. Para um PDF com publicação, a etapa 3 segue a regra de
     republicação (republicacao.py) com o registro de publicações (registro.py): o
     nome final é decidido antes de gerar e gravar; arquivos da base podem ser
     renomeados para abrir o lugar de uma publicação mais antiga (com desfazer).
     Um PDF sem publicação (posto à mão em pendentes) segue a regra antiga: nome
     padrão, descartado se a base já o tiver.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from dbf_cepe.config import (
    Configuracao,
    ErroConfiguracao,
    validar_configuracao,
)
from dbf_cepe.leitura.identificador import Identificacao, StatusIdentificacao, identificar
from dbf_cepe.leitura.reader import ResultadoLeitura, StatusLeitura, ler_pdf
from dbf_cepe.pipeline import armazenamento, comparacao, normalizador
from dbf_cepe.pipeline import errata as modulo_errata
from dbf_cepe.pipeline.armazenamento import (
    ArquivoJaExiste,
    ErroArmazenamento,
    GravacaoDivergente,
    RenomeacaoNaoDesfeita,
)
from dbf_cepe.pipeline.duplicidade import chave_nome, ja_existe, listar_nomes, recusar_vazia_com_registro
from dbf_cepe.pipeline.normalizador import ErroNormalizacao
from dbf_cepe.pipeline.publicacao import Publicacao, hash_do_texto, ler_do_pdf
from dbf_cepe.pipeline.registro import (
    BASE_IMAGEM, CONFERIR, DUPLICATA, DUPLICATA_OCR, GRAVADO, Entrada, ErroRegistro, Registro,
)
from dbf_cepe.pipeline.republicacao import Acao, Plano, planejar
from dbf_cepe.pipeline.serie import (
    LeitorDeSeries, Resolucao, alvo_da_errata, ano_sem_serie, erratas_a_renomear, erratas_do_numero, resolver,
    serie_do_texto,
)
from dbf_cepe import saida

log = logging.getLogger("pipeline")


class Destino(Enum):
    """Nomeie o destino de cada PDF após identificação, normalização e gravação."""
    DESCARTADO_OUTRA_ESPECIE = "descartado (outra espécie)"
    DESCARTADO_DUPLICADO = "descartado (já existe na DBF)"
    ENVIADO_OCR = "enviado para leitura tesseract"
    ENVIADO_ERROS = "enviado para erros (revisão manual)"
    ENVIADO_CONFERIR = "enviado para conferir duplicata (pasta local)"
    FALHA_AO_GRAVAR = "mantido na pasta temporária (falha ao gravar na DBF)"
    CONCLUIDO = "normalizado e armazenado na DBF"


# Destinos que pedem uma ação de alguém saem como [AVISO]; a falha ao gravar, como [ERRO].
_NIVEL = {
    Destino.ENVIADO_ERROS: logging.WARNING,
    Destino.ENVIADO_CONFERIR: logging.WARNING,
    Destino.FALHA_AO_GRAVAR: logging.ERROR,
}


@dataclass
class EstadoDoLote:
    """O que o lote sabe da base e do registro; atualizado a cada gravação (também
    na simulação, só em memória, para o PDF seguinte ver o efeito do anterior)."""

    registro: Registro
    nomes_na_base: set[str]  # nomes reais (para renomear e achar republicações)
    vistos_no_lote: set[str] = field(default_factory=set)  # PDFs sem publicação
    # Série dos editais de mesmo número (pipeline/serie.py); None: não confere (testes antigos).
    series: LeitorDeSeries | None = None
    ultimo_gravado: str | None = None  # o nome que a última gravação usou na base
    # Na simulação, o nome antigo de cada arquivo "renomeado" (só em memória): é por ele que se lê.
    nome_real: dict[str, str] = field(default_factory=dict)
    # Na simulação, o texto de cada errata "gravada" (só em memória): a errata seguinte do mesmo
    # ato é comparada com ele, já que o arquivo não existe.
    erratas_simuladas: dict[str, str] = field(default_factory=dict)

    def caminho(self, pasta_dbf: Path, nome: str) -> Path:
        return pasta_dbf / self.nome_real.get(nome, nome)

    @property
    def indice(self) -> set[str]:
        return {chave_nome(nome) for nome in self.nomes_na_base}

    def renomear(self, de: str, para: str) -> None:
        self.nomes_na_base = {n for n in self.nomes_na_base if chave_nome(n) != chave_nome(de)} | {para}


def _texto_da_errata_na_base(leitura: ResultadoLeitura) -> str | None:
    """O texto de um arquivo de errata da base, ou None se não há como ler a errata nele. O
    arquivo de errata de decreto cujo original é imagem começa pelas páginas-imagem do original
    e termina nas páginas de texto da errata (`gerar_pdf_da_errata`): vale o texto destas."""
    if leitura.status is StatusLeitura.OK:
        return leitura.texto
    digitalizadas = leitura.paginas_digitalizadas
    if (
        leitura.status is StatusLeitura.IMAGEM
        and digitalizadas
        and digitalizadas == tuple(range(1, len(digitalizadas) + 1))
        and len(digitalizadas) < leitura.paginas
    ):
        return leitura.texto
    return None


def _mover(
    pdf: Path, pasta: Path, destino: Destino, motivo: str, simular: bool
) -> Destino:
    novo = armazenamento.mover_sem_sobrescrever(pdf, pasta, simular)
    saida.linha_do_item(log, "%s | %s | %s | %s", pdf.name, destino.value, motivo, novo.name,
                        nivel=_NIVEL.get(destino, logging.INFO))
    return destino


def _descartar(pdf: Path, destino: Destino, motivo: str, simular: bool) -> Destino:
    armazenamento.descartar(pdf, simular)
    saida.linha_do_item(log, "%s | %s | %s", pdf.name, destino.value, motivo)
    return destino


def _salvar(registro: Registro, simular: bool) -> None:
    if not simular:
        registro.salvar()


def processar_arquivo(
    pdf: Path,
    cfg: Configuracao,
    estado: EstadoDoLote,
    simular: bool,
    publicacao: Publicacao | None = None,
) -> Destino:
    """Decide o destino de um PDF. As etapas são marcadas nos comentários."""
    # --- Etapa 2: leitura -------------------------------------------------
    leitura = ler_pdf(pdf)
    if leitura.status is StatusLeitura.CORROMPIDO:
        return _mover(
            pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS, leitura.detalhe, simular
        )
    if leitura.status is StatusLeitura.IMAGEM:
        return _mover(pdf, cfg.pasta_ocr, Destino.ENVIADO_OCR, leitura.detalhe, simular)

    # --- Errata (fase 5): começa por "ERRATA" e corrige um ato de espécie ativa ---
    referido = modulo_errata.referido_do_texto(leitura.texto)
    if referido is not None:
        return _processar_errata(pdf, cfg, estado, simular, leitura.texto, referido, publicacao)

    # --- Etapa 2: identificação -------------------------------------------
    ident = identificar(leitura.texto)
    if ident.status is StatusIdentificacao.OUTRA_ESPECIE:
        return _descartar(pdf, Destino.DESCARTADO_OUTRA_ESPECIE, ident.detalhe, simular)
    if ident.status is not StatusIdentificacao.IDENTIFICADO:
        return _mover(
            pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS, ident.detalhe, simular
        )

    # --- Etapa 3: edital de mesmo número em outra série (sufixo só na colisão) ---
    resolucao = _resolver_serie(estado, ident, leitura.texto)
    if resolucao is not None:
        if resolucao.erro is not None:
            return _mover(pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS,
                          f"{ident.nome_padrao}: {resolucao.erro}", simular)
        if resolucao.aviso is not None:
            saida.aviso(log, "%s", resolucao.aviso)
        ident = replace(ident, ano=resolucao.ano)

    nomes_na_base = resolucao.nomes if resolucao is not None else estado.nomes_na_base
    estado.ultimo_gravado = None
    if publicacao is not None:
        destino = _com_publicacao(pdf, cfg, estado, simular, ident, leitura.texto, publicacao, nomes_na_base)
    else:
        destino = _sem_publicacao(pdf, cfg, estado, simular, ident)
    if destino is Destino.CONCLUIDO and estado.series is not None and ident.especie is not None:
        estado.series.anotar_gravado(estado.ultimo_gravado or "", serie_do_texto(leitura.texto, ident.especie))
        if ident.numero is not None and ident.especie.usa_ano and ident.chave_ano:
            # O edital gravado pode ter criado a colisão: as erratas do número ganham a série.
            renomeacoes = _erratas_a_renomear(estado, ident.especie, ident.numero, ano_sem_serie(ident.chave_ano))
            for problema in renomeacoes.problemas:
                saida.aviso(log, "errata sem a série no nome, a conferir: %s", problema)
            falha = _renomear_erratas(cfg, estado, simular, renomeacoes.pares)
            if falha is not None:
                log.error("%s", falha)
    return destino


def _erratas_a_renomear(estado: EstadoDoLote, especie, numero: str, ano: str | None):
    leitor = estado.series
    assert leitor is not None
    return erratas_a_renomear(especie, numero, ano, estado.nomes_na_base,
                              lambda n: leitor.serie_do_arquivo(especie, n), leitor.texto_do_arquivo)


def _renomear_erratas(
    cfg: Configuracao, estado: EstadoDoLote, simular: bool, pares: list[tuple[str, str, str]]
) -> str | None:
    """Dá a série às erratas antigas do número (pipeline/serie.py, `erratas_a_renomear`). Cada
    renomeação vale sozinha (os dois nomes são certos para a base): se uma falha, as anteriores
    ficam e a próxima execução tenta de novo as que faltaram. Devolve a falha, ou None."""
    assert cfg.pasta_dbf is not None
    for de, para, chave in pares:
        if estado.series is not None:
            estado.series.renomeado(de, para)
        if not simular:
            try:
                armazenamento.renomear_na_base(cfg.pasta_dbf, de, para)
            except ErroArmazenamento as erro:
                return f"não foi possível dar a série à errata {de} ({para}): {erro}"
        else:
            estado.nome_real[para] = estado.nome_real.pop(de, de)
        estado.renomear(de, para)
        estado.registro.renomear_errata(de, para, chave)
        _salvar(estado.registro, simular)
        saida.detalhe(log, "renomeado na DBF: %s -> %s (o número tem editais em mais de uma série)", de, para)
    return None


def _resolver_serie(estado: EstadoDoLote, ident: Identificacao, texto: str) -> Resolucao | None:
    especie, numero = ident.especie, ident.numero
    if estado.series is None or especie is None or numero is None or not especie.usa_ano:
        return None
    leitor = estado.series
    return resolver(especie, numero, ident.chave_ano, texto, estado.nomes_na_base,
                    lambda nome: leitor.serie_do_arquivo(especie, nome))


def _sem_publicacao(pdf: Path, cfg: Configuracao, estado: EstadoDoLote, simular: bool, ident: Identificacao) -> Destino:
    nome = ident.nome_padrao

    # --- Etapa 3: duplicidade (PDF sem publicação: regra antiga) ------------
    # (o "visto no lote" vem antes: o primeiro já entrou em `estado.indice`)
    if chave_nome(nome) in estado.vistos_no_lote:
        return _mover(
            pdf,
            cfg.pasta_erros,
            Destino.ENVIADO_ERROS,
            f"{nome} aparece mais de uma vez no lote",
            simular,
        )
    if ja_existe(estado.indice, nome):
        return _descartar(pdf, Destino.DESCARTADO_DUPLICADO, nome, simular)
    if ident.tipo is None:
        return _sem_tipo(pdf, cfg, nome, ident, simular)
    estado.vistos_no_lote.add(chave_nome(nome))
    return _normalizar_e_gravar(pdf, cfg, estado, simular, ident, nome, ())


def _processar_errata(
    pdf: Path,
    cfg: Configuracao,
    estado: EstadoDoLote,
    simular: bool,
    texto: str,
    referido: modulo_errata.AtoReferido,
    publicacao: Publicacao | None,
) -> Destino:
    """Grava "Decreto N Errata.pdf" / "Edital NNN-AAAA Errata.pdf" (ver pipeline/errata.py)."""
    especie, numero, ano = referido.especie, referido.numero, referido.chave_ano
    nome = referido.nome_da_errata
    rotulo = nome or f"errata de {especie.nome} {numero}"
    assert cfg.pasta_dbf is not None

    def revisao(motivo: str) -> Destino:
        return _mover(pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS, f"{rotulo}: {motivo}", simular)

    if nome is None:
        return revisao("a errata não traz o ano do ato referido")
    # Edital de número com mais de uma série na base (pipeline/serie.py): a errata segue o nome do
    # edital que ela corrige ("Edital 016-2011 PEAP Errata.pdf"). Já na base, ela pode estar com o
    # nome de qualquer edital do número ("Edital 016-2011 Errata.pdf", posto à mão).
    erratas_existentes = modulo_errata.erratas_na_base(especie, numero, ano, estado.nomes_na_base)
    erro_do_alvo = None
    if estado.series is not None and especie.usa_ano and ano:
        leitor = estado.series
        alvo = alvo_da_errata(
            especie, numero, ano, texto, estado.nomes_na_base,
            lambda n: leitor.serie_do_arquivo(especie, n), leitor.texto_do_arquivo,
        )
        erratas_existentes = erratas_do_numero(especie, numero, ano, estado.nomes_na_base)
        erro_do_alvo = alvo.erro
        if alvo.aviso is not None:
            saida.aviso(log, "%s", alvo.aviso)
        ano = alvo.ano
    if publicacao is None:
        return revisao("errata sem a publicação nos metadados do PDF (posto à mão em pendentes?)")
    especie_registro = modulo_errata.especie_no_registro(especie)
    if estado.registro.ja_registrada(especie_registro, numero, ano, publicacao):
        return _descartar(pdf, Destino.DESCARTADO_DUPLICADO, f"{nome}: publicação de {publicacao} já registrada", simular)
    hash_texto = hash_do_texto(texto)

    def entrada(situacao: str, arquivo: str | None) -> Entrada:
        return Entrada(especie_registro, numero, ano, publicacao, hash_texto, arquivo, situacao)

    # Erratas do ato já na base: a mesma (descarta) ou outras (esta vira a próxima: "Errata 2").
    for existente in erratas_existentes:
        texto_existente = estado.erratas_simuladas.get(existente)
        if texto_existente is None:
            texto_existente = _texto_da_errata_na_base(ler_pdf(estado.caminho(cfg.pasta_dbf, existente)))
        if texto_existente is None:
            return revisao(f"{existente} da base não tem texto legível; confira se é esta errata")
        if modulo_errata.contem_a_errata(texto_existente, texto):
            estado.registro.adicionar(entrada(DUPLICATA, None))
            _salvar(estado.registro, simular)
            return _descartar(pdf, Destino.DESCARTADO_DUPLICADO, f"{existente} já traz esta errata", simular)
    if erro_do_alvo is not None:
        return revisao(erro_do_alvo)  # não está na base e não dá para saber de qual edital é
    if estado.series is not None and especie.usa_ano and ano:
        # As erratas antigas do número sem a série no nome ganham a série antes: é com elas que
        # esta é contada ("Edital 016-2011 PEAP Errata 2.pdf" depois da "PEAP Errata").
        renomeacoes = _erratas_a_renomear(estado, especie, numero, ano_sem_serie(ano))
        if renomeacoes.problemas:
            return revisao(
                "a base tem erratas deste número sem a série no nome e não deu para saber de qual edital "
                f"são ({'; '.join(renomeacoes.problemas)}); renomeie-as à mão com a série"
            )
        falha = _renomear_erratas(cfg, estado, simular, renomeacoes.pares)
        if falha is not None:
            log.error("%s | %s | %s", pdf.name, Destino.FALHA_AO_GRAVAR.value, falha)
            return Destino.FALHA_AO_GRAVAR
    nome = modulo_errata.proxima_errata(especie, numero, ano, estado.nomes_na_base)

    texto_do_original, nota, original_em_imagem = None, "", None
    if especie.layout != "edital":
        originais = modulo_errata.arquivos_do_original(especie, numero, ano, estado.nomes_na_base)
        if not originais:
            return revisao(f"o original ({especie.nome_arquivo(numero, ano)}) não está na base")
        leitura = ler_pdf(cfg.pasta_dbf / originais[0])
        if leitura.status is StatusLeitura.IMAGEM:
            # Sem texto para reescrever: o arquivo da errata copia as páginas do original
            # (decisão de 09/12/2026).
            original_em_imagem = cfg.pasta_dbf / originais[0]
        elif leitura.status is not StatusLeitura.OK:
            return revisao(f"{originais[0]} da base não tem texto legível ({leitura.status.value})")
        else:
            texto_do_original = comparacao.sem_moldura_da_base(leitura.texto)
        nota = modulo_errata.nota(publicacao) or ""
        if not nota:
            return revisao("a coluna da errata não está nos metadados do PDF")

    try:
        gerado = normalizador.gerar_pdf_da_errata(
            texto, especie, cfg.pasta_normalizados, nome, nota, texto_do_original, simular,
            original_em_imagem=original_em_imagem,
        )
    except ErroNormalizacao as erro:
        return revisao(f"normalização falhou ({erro})")

    def conferir(arquivo: Path, descricao: str) -> None:
        relido = _texto_da_errata_na_base(ler_pdf(arquivo))
        if relido is None or not modulo_errata.contem_a_errata(relido, texto):
            raise GravacaoDivergente(f"{descricao} não traz o texto da errata")

    try:
        armazenamento.armazenar(gerado, nome, cfg.pasta_dbf, pdf, simular, conferencia=conferir)
    except ArquivoJaExiste:
        armazenamento.descartar_se_existir(gerado)
        log.error("%s | %s | %s apareceu na DBF durante o lote", pdf.name, Destino.FALHA_AO_GRAVAR.value, nome)
        return Destino.FALHA_AO_GRAVAR
    except GravacaoDivergente as erro:
        return revisao(f"gravação na DBF não confere ({erro})")
    except ErroArmazenamento as erro:
        log.error("%s | %s | %s: %s", pdf.name, Destino.FALHA_AO_GRAVAR.value, nome, erro)
        return Destino.FALHA_AO_GRAVAR
    estado.nomes_na_base.add(nome)
    if simular:
        estado.erratas_simuladas[nome] = texto
    estado.registro.adicionar(entrada(GRAVADO, nome))
    _salvar(estado.registro, simular)
    saida.linha_do_item(log, "%s | %s | %s (errata de %s)", pdf.name, Destino.CONCLUIDO.value, nome,
                        especie.nome_arquivo(numero, ano))
    return Destino.CONCLUIDO


def _sem_tipo(pdf: Path, cfg: Configuracao, nome: str, ident: Identificacao, simular: bool) -> Destino:
    return _mover(
        pdf,
        cfg.pasta_erros,
        Destino.ENVIADO_ERROS,
        f"{nome}: tipo do ato não reconhecido ({ident.detalhe})",
        simular,
    )


def _com_publicacao(
    pdf: Path,
    cfg: Configuracao,
    estado: EstadoDoLote,
    simular: bool,
    ident: Identificacao,
    texto: str,
    publicacao: Publicacao,
    nomes_na_base: set[str] | None = None,
) -> Destino:
    """Etapa 3 com a regra de republicação. Uma republicação nunca é descartada
    como duplicata só por ter o mesmo número de um arquivo da base."""
    especie, numero = ident.especie, ident.numero
    assert especie is not None and numero is not None
    hash_texto = hash_do_texto(texto)
    pasta_dbf = cfg.pasta_dbf
    assert pasta_dbf is not None

    lidos_por_ocr: set[str] = set()

    def identico(nome: str) -> bool | None:
        comparado = comparacao.comparar_com_base(texto, pasta_dbf / nome, cfg, publicacao.data.year)
        if comparado.por_ocr:
            lidos_por_ocr.add(nome)
            for trecho in comparado.trechos:
                saida.detalhe(log, "%s lido por OCR | diferença: %s", nome, trecho)
        return comparado.identico if comparado.lido else None

    ano = ident.chave_ano
    plano = planejar(
        especie, numero, publicacao, hash_texto, estado.registro,
        estado.nomes_na_base if nomes_na_base is None else nomes_na_base, identico, ano=ano,
    )
    for aviso in plano.avisos:
        saida.aviso(log, "%s", aviso)

    def entrada(situacao: str, arquivo: str | None) -> Entrada:
        return Entrada(especie.nome, numero, ano, publicacao, hash_texto, arquivo, situacao)

    if plano.acao is Acao.JA_REGISTRADA:
        return _descartar(pdf, Destino.DESCARTADO_DUPLICADO, plano.motivo, simular)
    if plano.acao in (Acao.DUPLICATA, Acao.BASE_IMAGEM):
        por_ocr = plano.arquivo_identico is not None and plano.arquivo_identico in lidos_por_ocr
        situacao = BASE_IMAGEM if plano.acao is Acao.BASE_IMAGEM else DUPLICATA_OCR if por_ocr else DUPLICATA
        estado.registro.adicionar(entrada(situacao, None))
        _salvar(estado.registro, simular)
        motivo = plano.motivo + (" (base lida por OCR, sem diferença)" if por_ocr else "")
        return _descartar(pdf, Destino.DESCARTADO_DUPLICADO, motivo, simular)
    if ident.tipo is None:
        return _sem_tipo(pdf, cfg, ident.nome_padrao, ident, simular)
    if plano.acao is Acao.CONFERIR:
        return _conferir(pdf, cfg, estado, simular, ident, plano, entrada)
    return _normalizar_e_gravar(pdf, cfg, estado, simular, ident, plano.nome_final or "", plano.renomeacoes,
                                plano=plano, nova_entrada=entrada(GRAVADO, plano.nome_final))


def _normalizar(pdf: Path, cfg: Configuracao, ident: Identificacao, nome: str, simular: bool) -> Path:
    return normalizador.gerar_pdf_normalizado(pdf, ident, cfg.pasta_normalizados, simular, nome_saida=nome)


def _conferir(
    pdf: Path,
    cfg: Configuracao,
    estado: EstadoDoLote,
    simular: bool,
    ident: Identificacao,
    plano: Plano,
    entrada,
) -> Destino:
    """Arquivo da base sem registro e com texto diferente: gera o PDF normalizado com
    "(conferir duplicata)" no nome e o põe na pasta LOCAL de conferência. Nada na base."""
    nome = plano.nome_final or ""
    try:
        gerado = _normalizar(pdf, cfg, ident, nome, simular)
    except ErroNormalizacao as erro:
        return _mover(pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS, f"{nome}: normalização falhou ({erro})", simular)
    final = armazenamento.mover_sem_sobrescrever(gerado, cfg.conferir_duplicata, simular)
    estado.registro.adicionar(entrada(CONFERIR, final.name))
    _salvar(estado.registro, simular)
    armazenamento.descartar(pdf, simular)
    saida.linha_do_item(log, "%s | %s | %s | %s", pdf.name, Destino.ENVIADO_CONFERIR.value, plano.motivo,
                        final.name, nivel=_NIVEL[Destino.ENVIADO_CONFERIR])
    return Destino.ENVIADO_CONFERIR


def _normalizar_e_gravar(
    pdf: Path,
    cfg: Configuracao,
    estado: EstadoDoLote,
    simular: bool,
    ident: Identificacao,
    nome: str,
    renomeacoes: tuple[tuple[str, str], ...],
    plano: Plano | None = None,
    nova_entrada: Entrada | None = None,
) -> Destino:
    especie, numero = ident.especie, ident.numero
    assert especie is not None and numero is not None and cfg.pasta_dbf is not None
    # O PDF gerado se identifica pelo cabeçalho, sem a série que o nome pode ter (pipeline/serie.py).
    nome_no_texto = especie.nome_do_ato(numero, ano_sem_serie(ident.ano)) or ident.nome_padrao

    # --- Etapa 4: normalização --------------------------------------------
    try:
        pdf_gerado = _normalizar(pdf, cfg, ident, nome, simular)
    except ErroNormalizacao as erro:
        return _mover(
            pdf,
            cfg.pasta_erros,
            Destino.ENVIADO_ERROS,
            f"{nome}: normalização falhou ({erro})",
            simular,
        )

    # --- Etapa 5: armazenamento -------------------------------------------
    registro = estado.registro
    try:
        if simular:
            if not renomeacoes:  # com renomeações, o nome só fica livre depois delas
                armazenamento.armazenar(pdf_gerado, nome, cfg.pasta_dbf, pdf, True, nome_no_texto)
        elif nova_entrada is None:
            armazenamento.armazenar(pdf_gerado, nome, cfg.pasta_dbf, pdf, False, nome_no_texto)
        else:
            # Anota a operação ANTES de tocar na base: se o programa cair no meio, a
            # próxima execução a desfaz ou conclui (armazenamento.recuperar_operacao).
            registro.operacao_em_andamento = {
                "especie": especie.nome,
                "numero": numero,
                "ano": ident.chave_ano,
                "renomeacoes": [list(par) for par in renomeacoes],
                "gravar": nome,
                "nova_entrada": nova_entrada.para_dict(),
            }
            registro.salvar()
            armazenamento.armazenar_com_renomeacoes(
                pdf_gerado, nome, cfg.pasta_dbf, pdf, renomeacoes, nome_no_texto
            )
    except RenomeacaoNaoDesfeita as erro:
        # O registro continua com a operação anotada: a próxima execução tenta desfazer.
        saida.linha_do_item(log, "%s | %s | %s: %s", pdf.name, Destino.FALHA_AO_GRAVAR.value, nome, erro,
                            nivel=logging.ERROR)
        return Destino.FALHA_AO_GRAVAR
    except ArquivoJaExiste:
        _encerrar_operacao(registro, simular)
        # Outra pessoa salvou o mesmo nome depois da etapa 3.
        armazenamento.descartar_se_existir(pdf_gerado)
        if nova_entrada is not None:
            # Com publicação, o nome tomado não prova duplicata: o PDF fica para o próximo lote.
            saida.linha_do_item(log, "%s | %s | %s apareceu na DBF durante o lote", pdf.name,
                                Destino.FALHA_AO_GRAVAR.value, nome, nivel=logging.ERROR)
            return Destino.FALHA_AO_GRAVAR
        return _descartar(
            pdf, Destino.DESCARTADO_DUPLICADO, f"{nome} (surgiu na DBF durante o lote)", simular
        )
    except GravacaoDivergente as erro:
        _encerrar_operacao(registro, simular)
        return _mover(
            pdf,
            cfg.pasta_erros,
            Destino.ENVIADO_ERROS,
            f"{nome}: gravação na DBF não confere ({erro})",
            simular,
        )
    except ErroArmazenamento as erro:
        _encerrar_operacao(registro, simular)
        # Falha de E/S (drive indisponível, sem permissão...): o original fica em
        # pendentes e o próximo lote tenta de novo.
        saida.linha_do_item(log, "%s | %s | %s: %s", pdf.name, Destino.FALHA_AO_GRAVAR.value, nome, erro,
                            nivel=logging.ERROR)
        return Destino.FALHA_AO_GRAVAR

    # Gravado: atualiza o que se sabe da base e o registro.
    for de, para in renomeacoes:
        estado.renomear(de, para)
        saida.detalhe(log, "renomeado na DBF: %s -> %s", de, para)
        if nova_entrada is not None:
            registro.renomear(especie.nome, numero, ident.chave_ano, de, para)
    estado.nomes_na_base.add(nome)
    estado.ultimo_gravado = nome
    if nova_entrada is not None:
        registro.adicionar(nova_entrada)
        registro.operacao_em_andamento = None
        _salvar(registro, simular)
    tipo = ident.tipo.nome if ident.tipo else "-"
    extra = f"; {plano.motivo}" if plano is not None and plano.republicacao else ""
    saida.linha_do_item(log, "%s | %s | %s (%s)%s", pdf.name, Destino.CONCLUIDO.value, nome, tipo, extra)
    return Destino.CONCLUIDO


def _encerrar_operacao(registro: Registro, simular: bool) -> None:
    """A gravação falhou e as renomeações foram desfeitas: a operação não existe mais."""
    if registro.operacao_em_andamento is not None:
        registro.operacao_em_andamento = None
        _salvar(registro, simular)


def listar_pdfs(pasta: Path) -> list[Path]:
    """Liste somente PDFs diretamente na pasta temporária, em ordem estável."""
    if not pasta.is_dir():
        return []
    return sorted(
        p for p in pasta.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"
    )


def ordenar_por_publicacao(pdfs: list[Path]) -> list[tuple[Path, Publicacao | None]]:
    """Passagem 1: a publicação de cada PDF e a ordem cronológica do lote. Os PDFs
    sem publicação vêm depois, em ordem de nome (como antes)."""
    com_data = [(pdf, ler_do_pdf(pdf)) for pdf in pdfs]
    return sorted(
        com_data,
        key=lambda par: (0, par[1].chave, par[0].name) if par[1] else (1, (), par[0].name),  # type: ignore[union-attr]
    )


def _anunciar_ocr(cfg: Configuracao) -> None:
    """Cria o leitor de OCR (erro de configuração aparece aqui, antes de tudo) e diz no log se
    os PDFs da base em imagem serão lidos por OCR."""
    leitor = comparacao.leitor_ocr(cfg)
    if leitor is None:
        log.info("OCR desligado ou Tesseract não encontrado: PDF da base em imagem conta como já existente.")
    else:
        log.info("OCR ativo (Tesseract %s): PDF da base em imagem ou ilegível é lido por OCR.", leitor.versao)


def executar(
    cfg: Configuracao, simular: bool = False, permitir_pasta_vazia: bool = False
) -> Counter[Destino]:
    """Processa o lote e devolve a contagem por destino."""
    if cfg.pasta_dbf is None:
        raise ErroConfiguracao(
            "PASTA_DBF não está definida. Copie .env.example para .env e "
            "informe a pasta da base da DBF."
        )

    # Defesa em profundidade: `executar` também é chamada fora do `main`, e é
    # ela que descarta arquivos.
    validar_configuracao(cfg)

    with saida.rodada(log, "LOTE (SIMULAÇÃO)" if simular else "LOTE"):
        resumo = _executar(cfg, simular, permitir_pasta_vazia)
    return resumo


def _executar(cfg: Configuracao, simular: bool, permitir_pasta_vazia: bool) -> Counter[Destino]:
    assert cfg.pasta_dbf is not None
    if simular:
        log.info("[SIMULAÇÃO: nada será movido ou apagado]")
    _anunciar_ocr(cfg)
    nomes_na_base = listar_nomes(cfg.pasta_dbf, permitir_pasta_vazia)
    registro = Registro.carregar(cfg.registro)  # ilegível: ErroRegistro, nada é tocado
    recusar_vazia_com_registro(nomes_na_base, registro, cfg.pasta_dbf)
    if registro.operacao_em_andamento is not None:
        if simular:
            raise ErroRegistro(
                "O registro de publicações tem uma operação que não terminou (queda na execução "
                "anterior). Rode sem --simular para desfazê-la ou concluí-la antes."
            )
        log.warning("Operação interrompida na execução anterior: %s",
                    armazenamento.recuperar_operacao(registro, cfg.pasta_dbf))
        nomes_na_base = listar_nomes(cfg.pasta_dbf, permitir_pasta_vazia)
    pdfs = ordenar_por_publicacao(listar_pdfs(cfg.pasta_temp))
    log.info(
        "%d PDF(s) em %s (%d com data de publicação); %d arquivo(s) na base da DBF.",
        len(pdfs),
        cfg.pasta_temp,
        sum(1 for _, publicacao in pdfs if publicacao),
        len(nomes_na_base),
    )

    resumo: Counter[Destino] = Counter()
    estado = EstadoDoLote(registro, set(nomes_na_base), series=LeitorDeSeries(cfg.pasta_dbf))
    saida.bloco(log, f"PDFs EM PENDENTES ({len(pdfs)})")
    for pdf, publicacao in pdfs:
        with saida.item(pdf.name):
            try:
                destino = processar_arquivo(pdf, cfg, estado, simular, publicacao)
            except ErroRegistro:
                raise  # sem registro confiável, nada mais é gravado
            except Exception as erro:  # uma falha não interrompe o restante do lote
                log.exception("%s | falha inesperada: %s", pdf.name, erro)
                try:
                    destino = _mover(
                        pdf, cfg.pasta_erros, Destino.ENVIADO_ERROS, str(erro), simular
                    )
                except Exception:
                    log.exception("%s | não foi possível isolar o arquivo", pdf.name)
                    continue
        resumo[destino] += 1

    saida.fechar(log)
    for destino, quantidade in resumo.most_common():
        log.info("%5d  %s", quantidade, destino.value)
    return resumo
