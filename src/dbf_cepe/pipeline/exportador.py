"""Etapa 1b (saída) — grava cada decreto separado como um PDF em `dados/pendentes`.

Cada decreto do caderno que a DBF ainda não tem vira um PDF próprio, de um ato
só, que segue o fluxo normal (etapa 2 em diante). Este PDF é INTERMEDIÁRIO: só
carrega o texto do decreto, sem o layout dos modelos da DBF (isso é a etapa 4).

Por que gerar um PDF novo em vez de recortar o do caderno: as páginas do Diário
têm várias colunas e os decretos começam no meio delas, então um recorte da
página traria texto de decretos vizinhos.

Segurança: o PDF é escrito em um arquivo ".part", relido com o mesmo leitor da
etapa 2 e só é renomeado se o texto relido for idêntico ao do decreto
(ignorando quebras de linha) e o número identificado for o esperado. Qualquer
diferença (por exemplo, um caractere que a fonte não tem) vira erro, e nenhum
arquivo fica para trás. Nunca sobrescreve um arquivo existente.

A fonte é a Liberation Sans (licença SIL OFL 1.1), versionada em `fontes/`
junto com o texto da licença.

No edital, cada linha do Diário é UMA linha do PDF (30/11/2026): a linha que não cabe na largura
sai com a fonte menor, em vez de quebrar em duas. Assim o tamanho das linhas que a etapa 4 lê é o
do Diário, e o layout do edital remonta os parágrafos pela largura (`normalizador`). No decreto a
linha longa continua quebrando: o layout dele separa parágrafos pela pontuação, e manter as
linhas mudaria o PDF normalizado de 16 dos 60 decretos da DBF medidos (os do pontilhado).
"""

from __future__ import annotations

import gc
from pathlib import Path

from fpdf import FPDF

from dbf_cepe.leitura.identificador import StatusIdentificacao, identificar
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.leitura.separador import AtoSeparado, ErrataSeparada
from dbf_cepe.pipeline.comparacao import comparar_textos, palavras
from dbf_cepe.pipeline.publicacao import Publicacao, metadados

PASTA_FONTES = Path(__file__).resolve().parents[1] / "recursos" / "fontes"
FONTE_REGULAR = "LiberationSans-Regular.ttf"
FONTE_NEGRITO = "LiberationSans-Bold.ttf"

_MARGEM_MM = 20
_TAMANHO_TITULO = 12
_TAMANHO_TEXTO = 10
_ALTURA_LINHA = 5
_ESPACO_LINHA_VAZIA = 3
_MENOR_FONTE = 4  # abaixo disto, a linha quebra (nunca visto: as linhas do Diário cabem com 7 a 8)


class ErroExportacao(Exception):
    """O PDF do decreto não pôde ser gerado ou não passou na conferência."""


def _remover(caminho: Path) -> None:
    try:
        caminho.unlink(missing_ok=True)
    except PermissionError:  # Windows: identificador do PyMuPDF ainda aberto
        gc.collect()
        try:
            caminho.unlink(missing_ok=True)
        except OSError:
            pass


def _montar_pdf(ato: AtoSeparado | ErrataSeparada, pasta_fontes: Path) -> FPDF:
    regular, negrito = pasta_fontes / FONTE_REGULAR, pasta_fontes / FONTE_NEGRITO
    for fonte in (regular, negrito):
        if not fonte.is_file():
            raise ErroExportacao(
                f"fonte não encontrada: {fonte}. A pasta 'fontes/' do projeto precisa "
                f"conter {FONTE_REGULAR} e {FONTE_NEGRITO}."
            )
    pdf = FPDF(format="A4")
    pdf.set_margins(_MARGEM_MM, _MARGEM_MM, _MARGEM_MM)
    pdf.set_auto_page_break(True, _MARGEM_MM)
    pdf.add_font("Liberation", "", str(regular))
    pdf.add_font("Liberation", "B", str(negrito))
    pdf.set_title(f"{ato.especie.nome} {ato.numero}")
    if ato.data_publicacao is not None and ato.caderno:
        # A data do caderno acompanha o ato até a etapa 5 (ver publicacao.py).
        publicacao = Publicacao(
            ato.data_publicacao, ato.caderno, ato.pagina_inicial,
            getattr(ato, "marcado_como_republicacao", False), getattr(ato, "coluna", None),
        )
        pdf.set_keywords(metadados(publicacao))
    pdf.add_page()
    for posicao, linha in enumerate(ato.texto.split("\n")):
        if not linha.strip():
            pdf.ln(_ESPACO_LINHA_VAZIA)
            continue
        estilo, tamanho = ("B", _TAMANHO_TITULO) if posicao == 0 else ("", _TAMANHO_TEXTO)
        pdf.set_font("Liberation", estilo, tamanho)
        if ato.especie.layout == "edital":
            pdf.set_font_size(_corpo_que_cabe(pdf, linha, tamanho))
        pdf.multi_cell(0, _ALTURA_LINHA, linha, new_x="LMARGIN", new_y="NEXT")
    return pdf


def _corpo_que_cabe(pdf: FPDF, linha: str, tamanho: float) -> float:
    """Corpo da fonte para a linha caber numa linha só do PDF (a do Diário)."""
    largura = pdf.w - pdf.l_margin - pdf.r_margin - 2 * pdf.c_margin
    necessaria = pdf.get_string_width(linha)
    if necessaria <= largura * 0.98:
        return tamanho
    return max(_MENOR_FONTE, int(tamanho * largura * 0.97 / necessaria * 10) / 10)


def _conferir(parcial: Path, ato: AtoSeparado | ErrataSeparada) -> None:
    leitura = ler_pdf(parcial)
    if leitura.status is not StatusLeitura.OK:
        raise ErroExportacao(f"PDF gerado não pôde ser relido ({leitura.status.value}): {leitura.detalhe}")
    ident = identificar(leitura.texto)
    if isinstance(ato, ErrataSeparada):
        # A errata não é um ato identificável: confere que o lote vai lê-la como errata do mesmo ato.
        from dbf_cepe.pipeline.errata import referido_do_texto

        referido = referido_do_texto(leitura.texto)
        if referido is None or (referido.especie, referido.numero) != (ato.especie, ato.numero):
            raise ErroExportacao(f"PDF gerado não se lê como a errata de {ato.especie.nome} {ato.numero}")
    elif ident.status is not StatusIdentificacao.IDENTIFICADO or ident.numero != ato.numero:
        raise ErroExportacao(
            f"PDF gerado foi identificado como {ident.numero!r} ({ident.status.value}), "
            f"esperado {ato.numero!r}"
        )
    # Mesmos elementos da comparação com a base: espaços, quebras de linha e pontilhado não
    # contam (uma linha de pontos longa é quebrada pelo gerador e volta com um espaço no meio).
    if palavras(leitura.texto) != palavras(ato.texto):
        diferenca = comparar_textos(ato.texto, leitura.texto).trechos[:1]
        raise ErroExportacao(
            "o texto do PDF gerado difere do texto do decreto (caractere sem glifo na fonte?): "
            + (diferenca[0].replace("caderno:", "decreto:").replace("base:", "PDF:") if diferenca else "")
        )


def gravar_pdf_do_ato(
    ato: AtoSeparado | ErrataSeparada, destino: Path, pasta_fontes: Path = PASTA_FONTES
) -> Path:
    """Grava o ato (ou a errata) em `destino` (um arquivo .pdf que ainda não existe)."""
    if destino.exists():
        raise ErroExportacao(f"{destino.name} já existe; não será sobrescrito")
    parcial = destino.with_name(destino.name + ".part")
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        _montar_pdf(ato, pasta_fontes).output(str(parcial))
        _conferir(parcial, ato)
        parcial.replace(destino)
    except ErroExportacao:
        _remover(parcial)
        raise
    except Exception as erro:
        _remover(parcial)
        raise ErroExportacao(f"{type(erro).__name__}: {erro}") from erro
    return destino