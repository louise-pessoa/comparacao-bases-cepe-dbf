"""Releitura de um trecho da página (um número) por vários OCRs, para conferir uma leitura.

Em que etapa entra: etapa 3 (comparação com a base em imagem). Opção 1 e 2 do estudo de
11/12/2026 (docs/plano_ocr.md, "Releitura dos números"): nas digitalizações de 2018 a 2020, o
Tesseract lê a página inteira e troca algarismos com confiança alta ("2019" -> "2018"). Quando o
número do caderno e o da base divergem, o recorte do número é lido de novo:
  - pelo Tesseract em `VARIANTES_DO_TESSERACT` (resolução, tratamento da imagem e, em duas
    delas, só algarismos e separadores, `ALGARISMOS`), com uma linha só (`--psm 7`);
  - pelo RapidOCR (`leitura/rapido.py`), outro modelo, outro tipo de erro.
Quem decide o que as leituras querem dizer é `pipeline/comparacao_ocr.py` (unanimidade).

Recebe as origens das palavras do OCR (PDF, página, caixa em pixels e o dpi em que a caixa foi
medida); devolve as leituras, uma por motor/variante, ou None quando o trecho não dá para reler
(páginas diferentes, linhas diferentes, página girada, OCR que falhou).

Decisões e limites:
  - o recorte é redesenhado do PDF na resolução da variante (PyMuPDF, `clip`), a partir da imagem
    do PDF, não da imagem de 300 dpi da página já renderizada;
  - margem em volta da caixa (`MARGEM`): pequena na horizontal, para não pegar o número vizinho;
  - releituras guardadas em memória durante a execução (o mesmo número relido no controle);
  - só lê.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from dbf_cepe.leitura.ocr import ErroOcr, LeitorOcr, _pytesseract, _tessdata, tratar_imagem

# (dpi, tratamento da imagem, só algarismos) de cada releitura do Tesseract. Escolhidas em
# 11/12/2026 com 48 números de decretos de amostra digitalizados a 200 e 300 dpi (acertos do
# recorte): 400 dpi 47/48 (com e sem a lista de algarismos), 300 dpi binarizado 47/48; 300 dpi
# sem tratamento 44/48 e 600 dpi 44/48 (ampliar a imagem além da resolução dela piora: leu
# "60.980" num "60.930" limpo). O RapidOCR acertou os 48 a 300, 400 e 600 dpi.
VARIANTES_DO_TESSERACT: tuple[tuple[int, str, bool], ...] = (
    (400, "nenhum", True), (300, "binarizar", True), (400, "nenhum", False),
)
DPI_DO_RAPIDOCR = 400


def nomes_das_releituras(com_rapidocr: bool = True) -> tuple[str, ...]:
    """O nome de cada releitura, na ordem em que o `Releitor` as devolve."""
    nomes = tuple(
        f"Tesseract {dpi}{' binarizado' if tratamento != 'nenhum' else ''}{'' if so_algarismos else ' sem lista'}"
        for dpi, tratamento, so_algarismos in VARIANTES_DO_TESSERACT
    )
    return nomes + (("RapidOCR",) if com_rapidocr else ())
ALGARISMOS = "0123456789.,/-"
# Margem em volta da caixa, em frações da altura da linha (horizontal, vertical).
MARGEM = (0.25, 0.35)


@dataclass(frozen=True)
class Origem:
    """Onde está uma palavra do OCR: PDF, página (base 1) e caixa (x, y, largura, altura) em
    pixels de uma imagem da página renderizada em `dpi`."""
    pdf: str
    pagina: int
    caixa: tuple[int, int, int, int]
    dpi: int


def _retangulo(origens: Sequence[Origem]) -> pymupdf.Rect | None:
    """O retângulo (em pontos da página) que cobre as caixas, com margem; None se as caixas não
    estão numa mesma linha da mesma página do mesmo PDF."""
    primeira = origens[0]
    if any((o.pdf, o.pagina, o.dpi) != (primeira.pdf, primeira.pagina, primeira.dpi) for o in origens):
        return None
    x0 = min(o.caixa[0] for o in origens)
    y0 = min(o.caixa[1] for o in origens)
    x1 = max(o.caixa[0] + o.caixa[2] for o in origens)
    y1 = max(o.caixa[1] + o.caixa[3] for o in origens)
    altura = max(o.caixa[3] for o in origens)
    if altura <= 0 or y1 - y0 > 1.8 * altura:  # mais de uma linha
        return None
    escala = 72.0 / primeira.dpi
    dx, dy = MARGEM[0] * altura, MARGEM[1] * altura
    return pymupdf.Rect((x0 - dx) * escala, (y0 - dy) * escala, (x1 + dx) * escala, (y1 + dy) * escala)


def _recorte(pagina: pymupdf.Page, retangulo: pymupdf.Rect, dpi: int, tratamento: str):
    from PIL import Image

    pixmap = pagina.get_pixmap(dpi=dpi, clip=retangulo & pagina.rect, colorspace=pymupdf.csGRAY, alpha=False)
    imagem = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
    return tratar_imagem(imagem, tratamento)


class Releitor:
    """Relê trechos com o Tesseract do `leitor` e com o `motor` (RapidOCR). `motor` None: só o
    Tesseract (testes)."""

    def __init__(self, leitor: LeitorOcr, motor=None) -> None:
        self.leitor = leitor
        self.motor = motor
        self._guardadas: dict[tuple, tuple[str, ...] | None] = {}

    def __call__(self, origens: Sequence[Origem]) -> tuple[str, ...] | None:
        if not origens:
            return None
        retangulo = _retangulo(origens)
        if retangulo is None:
            return None
        chave = (origens[0].pdf, origens[0].pagina, tuple(round(v, 1) for v in retangulo))
        if chave not in self._guardadas:
            self._guardadas[chave] = self._reler(Path(origens[0].pdf), origens[0].pagina, retangulo)
        return self._guardadas[chave]

    def _reler(self, pdf: Path, numero_pagina: int, retangulo: pymupdf.Rect) -> tuple[str, ...] | None:
        try:
            with pymupdf.open(pdf) as doc:
                pagina = doc[numero_pagina - 1]
                if pagina.rotation:
                    return None  # a caixa do OCR está na página girada; o recorte não bateria
                imagens = [(_recorte(pagina, retangulo, dpi, tratamento), so_algarismos)
                           for dpi, tratamento, so_algarismos in VARIANTES_DO_TESSERACT]
                rapida = _recorte(pagina, retangulo, DPI_DO_RAPIDOCR, "nenhum") if self.motor is not None else None
            leituras = [self._tesseract(imagem, so_algarismos) for imagem, so_algarismos in imagens]
            if rapida is not None:
                leituras.append(self.motor.reconhecer(rapida)[0])
        except ErroOcr:
            return None
        except Exception:  # PDF que não abre, página que não existe
            return None
        return tuple(leituras)

    def _tesseract(self, imagem, so_algarismos: bool) -> str:
        pytesseract = _pytesseract(self.leitor.executavel)
        opcoes = "--oem 1 --psm 7" + (f" -c tessedit_char_whitelist={ALGARISMOS}" if so_algarismos else "")
        try:
            with _tessdata(self.leitor.cfg):
                return pytesseract.image_to_string(
                    imagem, lang=self.leitor.cfg.idioma, config=opcoes, timeout=self.leitor.cfg.timeout
                ).strip()
        except Exception as erro:
            raise ErroOcr(f"releitura: {type(erro).__name__}: {erro}") from erro
