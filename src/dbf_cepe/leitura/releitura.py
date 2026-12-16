"""Releitura de um trecho da página (um número) pelo RapidOCR, para conferir a leitura do Tesseract.

Em que etapa entra: etapa 3 (comparação com a base em imagem). Estudo de 11/12/2026
(docs/plano_ocr.md, "Releitura dos números"): nas digitalizações de 2018 a 2020, o Tesseract lê
a página inteira e troca algarismos com confiança alta ("2019" -> "2018"). Quando o número do
caderno e o da base divergem, o recorte do número é lido de novo pelo RapidOCR
(`leitura/rapido.py`), outro modelo, outro tipo de erro. Quem decide o que a releitura quer dizer
é `pipeline/comparacao_ocr.py`.

Só o RapidOCR (decisão de 16/12/2026): até então o recorte era relido também pelo Tesseract em 3
variantes, e a diferença só era explicada se as 4 releituras dessem o número do caderno. Na
medição de 2020 com o tessdata_best (58 pares; 46 números relidos no mesmo decreto, 279 no
controle de números diferentes), o RapidOCR deu o número do caderno em 43 de 46 e confirmou a
leitura da base em 255 de 279 no controle; as variantes do Tesseract deram o caderno em 4 a 12 de
46 e repetiam o erro da base quase tanto quanto acertavam, e a unanimidade só se formou 3 vezes.

Recebe as origens das palavras do OCR (PDF, página, caixa em pixels e o dpi em que a caixa foi
medida); devolve as leituras (uma: a do RapidOCR), ou None quando o trecho não dá para reler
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

from dbf_cepe.leitura.ocr import ErroOcr

# Resolução do recorte para o RapidOCR. Nas amostras de 11/12/2026 (48 números de decretos
# digitalizados), ele acertou os 48 a 300, 400 e 600 dpi.
DPI_DO_RAPIDOCR = 400
# O nome de cada releitura, na ordem em que o `Releitor` as devolve.
NOMES_DAS_RELEITURAS = ("RapidOCR",)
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


def _recorte(pagina: pymupdf.Page, retangulo: pymupdf.Rect, dpi: int):
    from PIL import Image

    pixmap = pagina.get_pixmap(dpi=dpi, clip=retangulo & pagina.rect, colorspace=pymupdf.csGRAY, alpha=False)
    return Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)


class Releitor:
    """Relê trechos com o `motor` (o RapidOCR, `rapido.MotorRapido`)."""

    def __init__(self, motor) -> None:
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
                recorte = _recorte(pagina, retangulo, DPI_DO_RAPIDOCR)
            return (self.motor.reconhecer(recorte)[0],)
        except ErroOcr:
            return None
        except Exception:  # PDF que não abre, página que não existe
            return None
