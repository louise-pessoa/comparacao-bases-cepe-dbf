"""Modo `--conferir`: revisa os PDFs de `dados/conferir duplicata` pelo terminal.

Para cada PDF (uma publicação do Diário cujo número a base já tinha, com texto
diferente), mostra as diferenças para o arquivo da base e pergunta o que fazer. Quando o
arquivo da base não está no registro de publicações (a base da DBF, montada antes dele):

    (d) usar o texto do Diário: o arquivo da base é copiado para a pasta de cópias de
        segurança (`dados/substituidos`, com data e hora no nome) e substituído pelo PDF
        do Diário, com conferência e devolução do antigo se algo falhar
        (`armazenamento.substituir_na_base`); o PDF sai da conferência;
    (b) manter a base: o PDF sai da conferência e a base não é tocada;

Quando todos os arquivos do número estão no registro (a base nova, montada só com o Diário;
regra 6 de `republicacao.py`, decisão de 29/12/2026), as duas publicações são do Diário:

    (d) é republicação: o PDF é gravado com o nome da republicação ("Decreto N
        (republicação).pdf"), com as renomeações da regra 1 quando ele é o mais antigo, e a
        operação fica anotada no registro como no lote (`armazenamento.recuperar_operacao`);

E sempre:

    (e) PDF gerado errado (corte ou mistura na separação, leitura errada): o PDF vai para a
        pasta de erros e a base não é tocada; separar o caderno de novo traz a publicação outra
        vez (`registro.PDF_GERADO_ERRADO`);
    (v) ver todas as diferenças;
    (p) pular: o PDF fica para a próxima vez.

A decisão vai para o registro de publicações (`decisao`, `decidido_em`). Com (d), a
publicação passa a "gravado" com o nome do arquivo da base: daí em diante o lote sabe a
data dele (republicações futuras seguem a regra normal). Com `--simular`, só mostra as
diferenças de todos, sem perguntar nem mexer em nada.

Uma queda entre a troca na base e a gravação do registro deixa o PDF na conferência: na
próxima vez ele aparece com texto idêntico ao da base e basta escolher de novo.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from dbf_cepe import saida
from dbf_cepe.config import Configuracao, ErroConfiguracao
from dbf_cepe.leitura.identificador import StatusIdentificacao, identificar
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.pipeline import armazenamento
from dbf_cepe.pipeline.comparacao import Comparacao, comparar_por_ocr, comparar_textos, leitor_ocr, sem_moldura_da_base
from dbf_cepe.pipeline.duplicidade import chave_nome, listar_nomes
from dbf_cepe.pipeline.registro import (
    CONFERIR, GRAVADO, PDF_GERADO_ERRADO, REPUBLICACAO_CONFIRMADA, Entrada, ErroRegistro, Registro,
)
from dbf_cepe.pipeline.republicacao import Acao, Plano, planejar
from dbf_cepe.pipeline.serie import ano_sem_serie
from dbf_cepe.regras.especies import Especie

log = logging.getLogger("pipeline")

DIARIO = "usar o texto do Diário"
BASE = "manter a base"
REPUBLICACAO = "é republicação"
ERRADO = "PDF gerado errado"
PULADO = "pulado"
ILEGIVEL = "não identificado"

MANTIDA_A_BASE = "mantida a base"


@dataclass
class Item:
    pdf: Path
    especie: Especie | None = None
    numero: str | None = None
    ano: str | None = None  # só na espécie que usa ano no nome (`Especie.ano_da_chave`)
    texto: str = ""
    nome_base: str | None = None  # arquivo deste número na base (None: a base não tem)
    comparacao: Comparacao | None = None  # None: sem arquivo na base
    entrada: Entrada | None = None  # a publicação no registro
    erro: str = ""
    nome_no_texto: str = ""  # o nome que o texto do PDF produz (sem a série do edital)
    # Base nova (regra 6): todos os arquivos do número estão no registro; o plano de gravar
    # este PDF como republicação, se a pessoa confirmar.
    republicacao: Plano | None = None


def _arquivo_da_base(especie: Especie, numero: str, nomes: set[str], ano: str | None = None) -> str | None:
    padrao = especie.nome_arquivo(numero, ano)
    por_chave = {chave_nome(n): n for n in nomes}
    if chave_nome(padrao) in por_chave:
        return por_chave[chave_nome(padrao)]
    familia = sorted(n for n in nomes if especie.e_da_familia(n, numero, ano))
    return familia[0] if familia else None


def preparar(
    pdf: Path, pasta_dbf: Path, nomes_na_base: set[str], registro: Registro, cfg: Configuracao | None = None
) -> Item:
    """O PDF da conferência, identificado e comparado com o arquivo da base. Com `cfg` e o OCR
    ativo, a base em imagem ou com texto ilegível é lida por OCR (`comparacao.comparar_por_ocr`)."""
    item = Item(pdf, entrada=registro.entrada_da_conferencia(pdf.name))
    leitura = ler_pdf(pdf)
    if leitura.status is not StatusLeitura.OK:
        item.erro = f"o PDF não pôde ser lido ({leitura.status.value})"
        return item
    ident = identificar(leitura.texto)
    if ident.status is not StatusIdentificacao.IDENTIFICADO or ident.especie is None or ident.numero is None:
        item.erro = f"o PDF não se identifica como um ato ({ident.detalhe})"
        return item
    item.especie, item.numero, item.ano, item.texto = ident.especie, ident.numero, ident.chave_ano, leitura.texto
    item.nome_base = _arquivo_da_base(ident.especie, ident.numero, nomes_na_base, item.ano)
    item.nome_no_texto = ident.especie.nome_do_ato(ident.numero, ano_sem_serie(item.ano)) or ident.nome_padrao
    item.republicacao = _plano_da_republicacao(item, nomes_na_base, registro)
    if item.nome_base is not None:
        base = ler_pdf(pasta_dbf / item.nome_base)
        if base.status is StatusLeitura.OK:
            item.comparacao = comparar_textos(leitura.texto, sem_moldura_da_base(base.texto), limite=None)
        elif base.status is StatusLeitura.IMAGEM and cfg is not None and (leitor := leitor_ocr(cfg)) is not None:
            # Sem o ano: na conferência a regra do período ruim não vale, a pessoa vê as diferenças.
            item.comparacao = comparar_por_ocr(leitura.texto, pasta_dbf / item.nome_base, leitor)
        else:
            item.comparacao = Comparacao(lido=False, detalhe=f"{base.status.value}: {base.detalhe}")
    return item


def _plano_da_republicacao(item: Item, nomes_na_base: set[str], registro: Registro) -> Plano | None:
    """Com todos os arquivos do número no registro (base nova), o plano de gravar este PDF como
    republicação confirmada; None se a base tem arquivo dele sem registro (caso da base da DBF)."""
    entrada = item.entrada
    if entrada is None or item.especie is None or item.numero is None:
        return None
    if not registro.gravadas(entrada.especie, entrada.numero, entrada.ano):
        return None
    sem_esta = Registro(registro.caminho, [e for e in registro.entradas if e is not entrada])
    plano = planejar(
        item.especie, entrada.numero, entrada.publicacao, entrada.hash, sem_esta, nomes_na_base,
        lambda _nome: False, ano=entrada.ano, republicacao_confirmada=True,
    )
    return plano if plano.acao is Acao.GRAVAR else None


def _trecho(trecho: str) -> str:
    return trecho.replace("[caderno:", "[Diário:")


def descrever(item: Item, todas: bool = False, mostrar: int = 3) -> list[str]:
    origem = (
        f"Diário de {item.entrada.publicacao}" if item.entrada else "publicação sem registro"
    )
    linhas = [f"{item.pdf.name} — {origem} × base ({item.nome_base or 'sem arquivo na base'})"]
    c = item.comparacao
    if c is None:
        linhas.append("      a base não tem arquivo deste número")
    elif not c.lido:
        linhas.append(f"      o PDF da base não tem texto para comparar ({c.detalhe}); o do Diário está no PDF da conferência")
    elif c.por_ocr:
        linhas.append(
            f"      {c.detalhe}: "
            + ("nenhuma diferença que o OCR não explique" if c.identico
               else f"{c.total_trechos} diferença(s) que o OCR não explica (o resto é ruído do OCR)")
        )
        trechos = c.trechos if todas else c.trechos[:mostrar]
        linhas += [f"      {_trecho(t)}" for t in trechos]
        if len(trechos) < len(c.trechos):
            linhas.append(f"      ... e mais {len(c.trechos) - len(trechos)} (v para ver todas)")
    elif c.identico:
        linhas.append("      texto idêntico ao da base")
    else:
        linhas.append(
            f"      similaridade {c.similaridade:.2%}: {c.total_trechos} diferença(s); "
            f"{c.so_no_ato} elemento(s) só no Diário, {c.so_na_base} só na base"
        )
        trechos = c.trechos if todas else c.trechos[:mostrar]
        linhas += [f"      {_trecho(t)}" for t in trechos]
        if len(trechos) < len(c.trechos):
            linhas.append(f"      ... e mais {len(c.trechos) - len(trechos)} (v para ver todas)")
    return linhas


def _opcoes(item: Item) -> dict[str, str]:
    opcoes = {}
    if item.republicacao is not None:
        plano = item.republicacao
        renomeia = "; ".join(f"{de} -> {para}" for de, para in plano.renomeacoes)
        opcoes["d"] = f"{REPUBLICACAO} — grava como {plano.nome_final}" + (f" (antes, {renomeia})" if renomeia else "")
    else:
        if item.nome_base is not None:
            opcoes["d"] = f"{DIARIO} — substitui {item.nome_base} na base (cópia em dados/substituidos)"
        opcoes["b"] = f"{BASE} — apaga o PDF da conferência"
    opcoes["e"] = f"{ERRADO} — o PDF vai para a pasta de erros; a base não é tocada"
    if item.comparacao is not None and item.comparacao.lido and item.comparacao.trechos:
        opcoes["v"] = "ver todas as diferenças"
    opcoes["p"] = "pular por enquanto"
    return opcoes


def _gravar_republicacao(cfg: Configuracao, registro: Registro, item: Item) -> str:
    """(d) na base nova: grava o PDF como republicação, como o lote grava (operação anotada
    no registro antes de tocar na base; renomeações desfeitas se a gravação falhar)."""
    assert cfg.pasta_dbf is not None and item.republicacao is not None and item.entrada is not None
    plano, entrada = item.republicacao, item.entrada
    nome = plano.nome_final or ""
    nova = replace(entrada, situacao=GRAVADO, arquivo=nome, decisao=REPUBLICACAO_CONFIRMADA,
                   decidido_em=datetime.now().isoformat(timespec="seconds"))
    registro.operacao_em_andamento = {
        "especie": entrada.especie, "numero": entrada.numero, "ano": entrada.ano,
        "renomeacoes": [list(par) for par in plano.renomeacoes], "gravar": nome,
        "nova_entrada": nova.para_dict(),
    }
    registro.salvar()
    try:
        armazenamento.armazenar_com_renomeacoes(
            item.pdf, nome, cfg.pasta_dbf, item.pdf, plano.renomeacoes, item.nome_no_texto
        )
    except armazenamento.RenomeacaoNaoDesfeita:
        raise  # a operação fica no registro: o próximo lote a desfaz ou conclui
    except armazenamento.ErroArmazenamento:
        registro.operacao_em_andamento = None
        registro.salvar()
        raise
    for de, para in plano.renomeacoes:
        registro.renomear(entrada.especie, entrada.numero, entrada.ano, de, para)
        log.info("renomeado na base: %s -> %s", de, para)
    registro.concluir(nova)
    registro.operacao_em_andamento = None
    registro.salvar()
    log.info("Decisão: %s, gravado como %s", REPUBLICACAO, nome)
    return REPUBLICACAO


def _mandar_para_erros(cfg: Configuracao, registro: Registro, item: Item) -> str:
    """(e): o PDF vai para a pasta de erros (sem sobrescrever) e a decisão fica no registro."""
    try:
        final = armazenamento.mover_sem_sobrescrever(item.pdf, cfg.pasta_erros)
    except OSError as erro:
        raise armazenamento.ErroArmazenamento(f"não foi possível mover para {cfg.pasta_erros}: {erro}") from erro
    if item.entrada is not None:
        registro.decidir(item.entrada, CONFERIR, final.name, PDF_GERADO_ERRADO)
        registro.salvar()
    log.info("Decisão: %s, movido para %s", ERRADO, final)
    return ERRADO


def _decidir(cfg: Configuracao, registro: Registro, item: Item, escolha: str) -> str:
    assert cfg.pasta_dbf is not None
    if escolha == "e":
        return _mandar_para_erros(cfg, registro, item)
    if escolha == "d" and item.republicacao is not None:
        return _gravar_republicacao(cfg, registro, item)
    if escolha == "d":
        assert item.nome_base is not None and item.especie is not None and item.numero is not None
        copia = armazenamento.substituir_na_base(
            item.pdf, item.nome_base, cfg.pasta_dbf, cfg.substituidos, item.especie.nome_arquivo(item.numero, item.ano)
        )
        decisao = f"substituída pelo Diário (cópia do arquivo antigo: {copia.name})"
        if item.entrada is not None:
            registro.decidir(item.entrada, GRAVADO, item.nome_base, decisao)
            registro.salvar()
        armazenamento.descartar_se_existir(item.pdf)
        log.info("Decisão: %s, %s", DIARIO, decisao)
        return DIARIO
    if item.entrada is not None:
        registro.decidir(item.entrada, CONFERIR, item.entrada.arquivo, MANTIDA_A_BASE)
        registro.salvar()
    armazenamento.descartar_se_existir(item.pdf)
    log.info("Decisão: %s", BASE)
    return BASE


def conferir(
    cfg: Configuracao,
    simular: bool = False,
    perguntar: Callable[[str], str] = input,
    escrever: Callable[[str], None] | None = None,
) -> Counter[str]:
    """Percorre a pasta de conferência; devolve quantos ficaram com cada decisão. O que se
    mostra de cada PDF vai para `escrever` (por padrão, o log: terminal e pipeline.log)."""
    with saida.rodada(log, "CONFERIR DUPLICATA (SIMULAÇÃO)" if simular else "CONFERIR DUPLICATA"):
        return _conferir(cfg, simular, perguntar, escrever or _no_log)


def _no_log(texto: str) -> None:
    if texto:
        log.info("%s", texto)
    else:
        saida.linha_em_branco(log)


def _conferir(
    cfg: Configuracao, simular: bool, perguntar: Callable[[str], str], escrever: Callable[[str], None],
) -> Counter[str]:
    if cfg.pasta_dbf is None:
        raise ErroConfiguracao("PASTA_DBF não está definida: sem a base não há o que conferir.")
    registro = Registro.carregar(cfg.registro)  # ilegível: ErroRegistro, nada é tocado
    if registro.operacao_em_andamento is not None and not simular:
        raise ErroRegistro(
            "O registro tem uma operação que não terminou; rode o lote (python main.py) para "
            "desfazê-la ou concluí-la antes de conferir."
        )
    pdfs = sorted(p for p in cfg.conferir_duplicata.glob("*.pdf")) if cfg.conferir_duplicata.is_dir() else []
    resumo: Counter[str] = Counter()
    if not pdfs:
        escrever(f"Nada para conferir em {cfg.conferir_duplicata}.")
        saida.fechar(log)
        log.info("Nada para conferir.")
        return resumo
    leitor_ocr(cfg)  # configuração do OCR inválida: erro antes de começar
    nomes = listar_nomes(cfg.pasta_dbf)
    escrever(f"{len(pdfs)} PDF(s) para conferir em {cfg.conferir_duplicata}.")
    if simular:
        escrever("[SIMULAÇÃO: só mostra as diferenças]")
    for posicao, pdf in enumerate(pdfs, start=1):
        item = preparar(pdf, cfg.pasta_dbf, nomes, registro, cfg)
        saida.bloco(log, f"{posicao} de {len(pdfs)}", chave=pdf.name)
        if item.erro:
            log.error("%s: %s", pdf.name, item.erro)
            resumo[ILEGIVEL] += 1
            continue
        for linha in descrever(item):
            escrever(linha)
        if item.entrada is None:
            log.warning("esta publicação não está no registro; a decisão não será anotada")
        if simular:
            resumo[PULADO] += 1
            continue
        resumo[_perguntar(cfg, registro, item, perguntar, escrever)] += 1
    saida.fechar(log)
    for decisao, n in resumo.most_common():
        log.info("%5d  %s", n, decisao)
    return resumo


def _perguntar(
    cfg: Configuracao, registro: Registro, item: Item,
    perguntar: Callable[[str], str], escrever: Callable[[str], None],
) -> str:
    opcoes = _opcoes(item)
    for letra, texto in opcoes.items():
        escrever(f"  ({letra}) {texto}")
    while True:
        try:
            escolha = perguntar("> ").strip().lower()
        except EOFError:
            return PULADO
        if escolha in ("", "p"):
            return PULADO
        if escolha == "v" and "v" in opcoes:
            for linha in descrever(item, todas=True)[2:]:
                escrever(linha)
            continue
        if escolha in ("d", "b", "e") and escolha in opcoes:
            try:
                return _decidir(cfg, registro, item, escolha)
            except armazenamento.ErroArmazenamento as erro:
                log.error("falha ao gravar: %s. O PDF continua na conferência.", erro)
                return PULADO
        escrever(f"  responda {', '.join(opcoes)}")
