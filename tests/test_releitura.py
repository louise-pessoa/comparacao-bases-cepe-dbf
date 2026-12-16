"""Releitura dos números que divergem (OCR_RELEITURA; decisão de 11/12/2026): o recorte do
número é lido de novo pelo RapidOCR (só ele desde 16/12/2026) e, se der o número do caderno, a
diferença é explicada.

Os testes sem marca usam um releitor simulado; os marcados `ocr`, o Tesseract instalado e o
RapidOCR do requirements.txt."""

from __future__ import annotations

import shutil
from dataclasses import replace

import pymupdf
import pytest

from conftest import AMOSTRAS, criar_pdf_imagem_de
from dbf_cepe.config import ConfiguracaoOcr, ErroConfiguracao, carregar_configuracao
from dbf_cepe.leitura.ocr import PaginaOcr, Palavra, criar_leitor
from dbf_cepe.leitura.reader import ler_pdf
from dbf_cepe.leitura.releitura import Origem, Releitor, _retangulo
from dbf_cepe.pipeline import comparacao
from dbf_cepe.pipeline.comparacao_ocr import (
    CONFERE,
    CONFERIR,
    CONFIRMA_A_BASE,
    DIVERGENTE,
    NUMERO_COM_CONFIANCA,
    NUMERO_RELEITURA_DIVERGENTE,
    comparar_com_ocr,
    decidir_em_periodo_ruim,
    julgar_releituras,
)

CADERNO = "DECRETO Nº 48.565, DE 23 DE JANEIRO DE 2020. Concede estímulo pelo prazo de 12 anos."
ORIGEM = Origem("base.pdf", 1, (100, 200, 120, 30), 300)


def ocr(texto: str, confianca: float = 95.0) -> list[tuple]:
    return [(p, confianca, ORIGEM) for p in texto.split()]


class ReleitorFalso:
    def __init__(self, *leituras: str):
        self.leituras = leituras
        self.pedidos: list[tuple] = []

    def __call__(self, origens):
        self.pedidos.append(tuple(origens))
        return self.leituras


def test_julgar_releituras():
    # Uma releitura só (a do RapidOCR), a regra desde 16/12/2026.
    assert julgar_releituras(["48.565,"], "48565", "48585") == CONFERE
    assert julgar_releituras(["48.585"], "48565", "48585") == CONFIRMA_A_BASE
    assert julgar_releituras(["48.555"], "48565", "48585") == DIVERGENTE
    assert julgar_releituras([""], "48565", "48585") == DIVERGENTE  # releitura vazia não decide
    # Com mais de uma releitura, vale a unanimidade.
    assert julgar_releituras(["48.565", "48565", "48.565,"], "48565", "48585") == CONFERE
    assert julgar_releituras(["48.585", "48585"], "48565", "48585") == CONFIRMA_A_BASE
    assert julgar_releituras(["48.565", "48585"], "48565", "48585") == DIVERGENTE
    assert julgar_releituras(["48.565", ""], "48565", "48585") == DIVERGENTE  # releitura vazia não vota


def test_releitura_com_o_numero_do_caderno_explica_o_numero():
    releitor = ReleitorFalso("48.565,")
    resultado = comparar_com_ocr(CADERNO, ocr(CADERNO.replace("48.565", "48.585")), releitor=releitor)
    assert resultado.sem_diferenca_de_verdade and resultado.relidos_conferem == 1
    assert releitor.pedidos == [(ORIGEM,)]


def test_releitura_que_confirma_a_base_continua_numero_lido_com_confianca():
    resultado = comparar_com_ocr(
        CADERNO, ocr(CADERNO.replace("12 anos", "15 anos")), releitor=ReleitorFalso("15")
    )
    assert [d.motivo for d in resultado.nao_explicadas] == [NUMERO_COM_CONFIANCA]
    assert resultado.relidos_confirmam_a_base == 1
    assert decidir_em_periodo_ruim(resultado) == CONFERIR


def test_releitura_com_um_terceiro_numero_nao_decide_nada():
    resultado = comparar_com_ocr(
        CADERNO, ocr(CADERNO.replace("48.565", "48.585")), releitor=ReleitorFalso("48.555")
    )
    assert [d.motivo for d in resultado.nao_explicadas] == [NUMERO_RELEITURA_DIVERGENTE]
    assert resultado.relidos_divergentes == 1
    # A releitura que discorda não rebaixa o número: no período ruim, continua indo para conferir
    # (um decreto diferente não passa como "não comparado").
    assert decidir_em_periodo_ruim(resultado) == CONFERIR
    # A diferença mostra o que a releitura leu, e o resultado guarda o número relido.
    assert str(resultado.nao_explicadas[0]).endswith("(releituras: 48.555)")
    assert resultado.relidos == (("48.565", "48.585", ("48.555",)),)


def test_sem_releitor_ou_sem_origem_nada_muda():
    trocado = CADERNO.replace("48.565", "48.585")
    sem_origem = [(p, 95.0) for p in trocado.split()]
    for resultado in (comparar_com_ocr(CADERNO, ocr(trocado)),
                      comparar_com_ocr(CADERNO, sem_origem, releitor=ReleitorFalso("48.565"))):
        assert [d.motivo for d in resultado.nao_explicadas] == [NUMERO_COM_CONFIANCA]
        assert resultado.relidos_conferem == resultado.relidos_divergentes == 0


def test_numero_lido_com_pouca_confianca_nao_e_relido():
    releitor = ReleitorFalso("48.565")
    trocado = [(p, 60.0 if p.startswith("48") else 95.0, ORIGEM) for p in CADERNO.replace("48.565", "48.585").split()]
    comparar_com_ocr(CADERNO, trocado, releitor=releitor)
    assert releitor.pedidos == []


def test_retangulo_da_releitura():
    caixa = _retangulo([Origem("a.pdf", 1, (300, 600, 150, 30), 300)])
    assert caixa is not None
    assert caixa.x0 == pytest.approx((300 - 7.5) * 72 / 300) and caixa.y1 == pytest.approx((630 + 10.5) * 72 / 300)
    assert _retangulo([Origem("a.pdf", 1, (0, 0, 10, 30), 300), Origem("a.pdf", 2, (20, 0, 10, 30), 300)]) is None
    assert _retangulo([Origem("a.pdf", 1, (0, 0, 10, 30), 300), Origem("a.pdf", 1, (0, 90, 10, 30), 300)]) is None


def test_config_da_releitura(tmp_path, monkeypatch):
    monkeypatch.delenv("OCR_RELEITURA", raising=False)
    env = tmp_path / ".env"
    env.write_text("OCR_RELEITURA=sim\n", encoding="utf-8")
    assert ConfiguracaoOcr().releitura is False
    assert carregar_configuracao(env).ocr.releitura is True
    env.write_text("OCR_RELEITURA=talvez\n", encoding="utf-8")
    with pytest.raises(ErroConfiguracao, match="OCR_RELEITURA"):
        carregar_configuracao(env)


class LeitorFalso:
    versao = "5.3.4"

    def __init__(self, texto: str, releitura: bool):
        self.cfg = ConfiguracaoOcr(releitura=releitura, periodo_ruim=())
        self.texto = texto

    def ler(self, pdf, numero, ajustes=None) -> PaginaOcr:
        palavras = tuple(Palavra(p, 95.0, (10 * i, 10, 9, 9), (1, 1, 1)) for i, p in enumerate(self.texto.split()))
        return PaginaOcr(self.texto, palavras, self.versao)


def test_comparar_por_ocr_usa_a_releitura_so_com_ocr_releitura(tmp_path, monkeypatch):
    from conftest import criar_pdf_imagem

    pdf = criar_pdf_imagem(tmp_path / "Decreto 48565.pdf")
    texto_base = (CADERNO.replace("48.565", "48.585") + " ") * 3
    releitor = ReleitorFalso("48.565")
    monkeypatch.setattr(comparacao, "_releitor", lambda leitor: releitor)
    sem = comparacao.comparar_por_ocr(CADERNO * 3, pdf, LeitorFalso(texto_base, releitura=False))
    assert not sem.identico and releitor.pedidos == []
    com = comparacao.comparar_por_ocr(CADERNO * 3, pdf, LeitorFalso(texto_base, releitura=True))
    assert releitor.pedidos and com.identico and "conferem com o caderno" in com.detalhe


class MotorFalso:
    """No lugar do RapidOCR: guarda o tamanho de cada recorte e devolve um texto fixo."""

    def __init__(self, texto: str):
        self.texto = texto
        self.recortes: list[tuple[int, int]] = []

    def reconhecer(self, imagem):
        self.recortes.append(imagem.size)
        return self.texto, 99.0


def test_releitor_le_o_recorte_so_com_o_rapidocr(tmp_path):
    from conftest import criar_pdf_imagem

    pdf = criar_pdf_imagem(tmp_path / "base.pdf")
    motor = MotorFalso("48.565")
    releitor = Releitor(motor)
    origem = Origem(str(pdf), 1, (300, 600, 150, 30), 300)
    assert releitor([origem]) == ("48.565",)
    assert releitor([origem]) == ("48.565",) and len(motor.recortes) == 1  # o mesmo recorte não é relido
    largura, _ = motor.recortes[0]
    assert largura == pytest.approx((150 + 2 * 7.5) * 400 / 300, abs=2)  # a 400 dpi, com a margem
    assert releitor([Origem(str(tmp_path / "nao.pdf"), 1, (0, 0, 10, 30), 300)]) is None  # PDF que não abre


# ----------------------------------------------------------------------------
# Tesseract e RapidOCR de verdade
# ----------------------------------------------------------------------------


@pytest.mark.ocr
@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract não instalado")
def test_releitura_real_corrige_o_numero_lido_errado(tmp_path):
    """O OCR da página leu um número; simula que ele o leu errado (troca o texto e mantém a
    caixa). A releitura do recorte pelo RapidOCR dá o número certo: confere com o caderno.
    E um caderno com outro número continua diferente."""
    from dbf_cepe.leitura.rapido import MotorRapido

    pdf = criar_pdf_imagem_de(AMOSTRAS / "Decreto 60929.pdf", tmp_path / "Decreto 60929.pdf", dpi=300)
    texto = ler_pdf(AMOSTRAS / "Decreto 60929.pdf").texto
    leitor = criar_leitor(ConfiguracaoOcr(), None)
    with pymupdf.open(pdf) as doc:
        lidas = [leitor.ler(pdf, n) for n in range(1, doc.page_count + 1)]
    palavras = comparacao.palavras_com_origem(pdf, lidas, leitor.cfg.dpi)
    alvo = next(i for i, p in enumerate(palavras) if p[0].rstrip(",.") == "60.929")
    errado = list(palavras)
    errado[alvo] = ("60.920", 96.0, palavras[alvo][2])
    releitor = Releitor(MotorRapido())
    assert comparar_com_ocr(texto, errado).nao_explicadas  # sem releitura: número diferente
    corrigido = comparar_com_ocr(texto, errado, releitor=releitor)
    assert corrigido.relidos_conferem >= 1, corrigido
    assert not any("60.920" in d.base for d in corrigido.nao_explicadas)
    outro = comparar_com_ocr(texto.replace("60.929", "60.951"), palavras, releitor=releitor)
    assert any(d.motivo == NUMERO_COM_CONFIANCA for d in outro.nao_explicadas)
    assert outro.relidos_conferem == 0


@pytest.mark.ocr
def test_rapidocr_le_a_pagina_com_caixa_e_confianca(tmp_path):
    from dbf_cepe.leitura.rapido import LeitorRapido

    pdf = criar_pdf_imagem_de(AMOSTRAS / "Decreto 60929.pdf", tmp_path / "Decreto 60929.pdf", dpi=300)
    lida = LeitorRapido(replace(ConfiguracaoOcr(), dpi=200)).ler(pdf, 1)
    assert "60.929" in lida.texto
    assert lida.palavras and all(0 <= p.confianca <= 100 and p.caixa[2] > 0 for p in lida.palavras)


def test_rapidocr_sem_caixa_por_palavra_divide_a_linha():
    """Quando o RapidOCR não acha a caixa de alguma palavra, devolve objetos sem caixa em
    word_results; as palavras saem da caixa da linha, pelo número de caracteres."""
    from types import SimpleNamespace

    from dbf_cepe.leitura.rapido import _palavras_por_linha

    resultado = SimpleNamespace(
        word_results=(object(), (("DE", 0.9, [[0, 0], [10, 0], [10, 5], [0, 5]]),)),
        boxes=[[[0, 0], [110, 0], [110, 20], [0, 20]], [[0, 30], [10, 30], [10, 35], [0, 35]]],
        txts=("DECRETO 12.345", "DE"), scores=(0.8, 0.9),
    )
    linhas = _palavras_por_linha(resultado)
    assert [[p[0] for p in linha] for linha in linhas] == [["DECRETO", "12.345"], ["DE"]]
    decreto, numero = linhas[0]
    assert decreto[2][0][0] == 0 and numero[2][1][0] == pytest.approx(110) and numero[1] == 0.8
    assert decreto[2][1][0] == pytest.approx(110 * 7 / 14)
