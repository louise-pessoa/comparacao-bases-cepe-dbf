"""Leitura por OCR com o RapidOCR (modelos PP-OCR do PaddleOCR rodando no onnxruntime).

Em que etapa entra: leitura (etapa 3, comparação com a base em imagem). Segundo motor de OCR,
ao lado do Tesseract (`leitura/ocr.py`), decidido em 11/12/2026:
  - na releitura dos números que divergem (`leitura/releitura.py`), como mais um voto;
  - na medição (`ferramentas/medir_ocr.py --motor rapidocr`), lendo a página inteira, para
    comparar os dois motores nos mesmos pares. O lote continua com o Tesseract.

Decisões e limites:
  - usa o modelo multilíngue (PP-OCRv6 small, com português) que vem DENTRO do pacote
    `rapidocr`: nada é baixado da internet. Os modelos de outras línguas o pacote baixaria
    do modelscope.cn, e este módulo nunca os pede;
  - a confiança do RapidOCR (0 a 1, por palavra) vira 0 a 100, mas não está na mesma escala
    da do Tesseract: os limites calibrados (90/95, 80) valem para o Tesseract;
  - roda só na máquina (CPU); a imagem vai ao modelo em memória. A telemetria do onnxruntime
    é desligada antes de carregar o modelo (`desligar_telemetria`);
  - só lê.
"""

from __future__ import annotations

import os
from importlib import metadata
from pathlib import Path

import pymupdf

from dbf_cepe.leitura.ocr import CacheOcr, ErroOcr, PaginaOcr, Palavra, montar_texto, sha256_do_arquivo

VERSAO_DO_CACHE = 1


def versao_do_rapidocr() -> str:
    """Versão do pacote rapidocr, ou levanta `ErroOcr` se ele não estiver instalado."""
    try:
        return metadata.version("rapidocr")
    except metadata.PackageNotFoundError as erro:
        raise ErroOcr("o pacote rapidocr não está instalado (pip install -r requirements.txt)") from erro


def desligar_telemetria() -> None:
    """Desliga o envio de eventos de uso do onnxruntime para a Microsoft (mobile.events.data.
    microsoft.com), ligado por padrão em algumas versões: em testes de 11/12/2026 houve tentativas
    de conexão a esse endereço. Nenhum texto ou imagem vai nesses eventos, mas o
    projeto não manda nada para fora da máquina. Chamado antes de carregar o modelo."""
    # O sistema de telemetria sobe quando a biblioteca é carregada: a variável tem de existir antes
    # do primeiro import do onnxruntime (a chamada abaixo sozinha não bastou no teste de 11/12/2026).
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    try:
        import onnxruntime
    except ImportError:
        return
    desligar = getattr(onnxruntime, "disable_telemetry_events", None)
    if desligar is not None:
        desligar()


class MotorRapido:
    """O RapidOCR, criado na primeira leitura (carregar o modelo leva um instante)."""

    def __init__(self) -> None:
        self.versao = versao_do_rapidocr()
        self._motor = None

    def _rapidocr(self):
        if self._motor is None:
            try:
                desligar_telemetria()
                from rapidocr import RapidOCR

                self._motor = RapidOCR(params={"Global.log_level": "critical", "Global.return_word_box": True})
            except Exception as erro:  # ImportError do onnxruntime/opencv, modelo quebrado
                raise ErroOcr(f"o RapidOCR não carregou: {type(erro).__name__}: {erro}") from erro
        return self._motor

    def reconhecer(self, imagem) -> tuple[str, float]:
        """Texto e confiança (0 a 100) de uma imagem com UMA linha de texto (um recorte), sem
        a detecção de linhas. `imagem`: PIL em tons de cinza."""
        import numpy as np

        try:
            resultado = self._rapidocr()(np.asarray(imagem), use_det=False, use_cls=False, use_rec=True)
        except ErroOcr:
            raise
        except Exception as erro:
            raise ErroOcr(f"RapidOCR: {type(erro).__name__}: {erro}") from erro
        textos = tuple(resultado.txts or ())
        notas = tuple(resultado.scores or ())
        if not textos:
            return "", 0.0
        return " ".join(textos), 100.0 * min(notas)

    def ler_imagem(self, imagem) -> tuple[str, tuple[Palavra, ...]]:
        """Página inteira: texto e palavras (confiança 0 a 100, caixa em pixels da imagem)."""
        import numpy as np

        try:
            resultado = self._rapidocr()(np.asarray(imagem))
        except ErroOcr:
            raise
        except Exception as erro:
            raise ErroOcr(f"RapidOCR: {type(erro).__name__}: {erro}") from erro
        dados: dict[str, list] = {k: [] for k in ("text", "conf", "left", "top", "width", "height",
                                                    "block_num", "par_num", "line_num")}
        for numero_linha, palavras_da_linha in enumerate(_palavras_por_linha(resultado), start=1):
            for texto, nota, pontos in palavras_da_linha:
                xs = [int(x) for x, _ in pontos]
                ys = [int(y) for _, y in pontos]
                dados["text"].append(texto)
                dados["conf"].append(100.0 * float(nota))
                dados["left"].append(min(xs))
                dados["top"].append(min(ys))
                dados["width"].append(max(xs) - min(xs))
                dados["height"].append(max(ys) - min(ys))
                # Um bloco por página: o RapidOCR não agrupa as linhas em blocos.
                dados["block_num"].append(1)
                dados["par_num"].append(1)
                dados["line_num"].append(numero_linha)
        return montar_texto(dados)


def _palavras_da_linha(texto: str, nota: float, pontos) -> list[tuple[str, float, list]]:
    """A caixa da linha dividida entre as palavras, pelo número de caracteres (quando o RapidOCR
    não dá a caixa de cada palavra)."""
    xs = [float(x) for x, _ in pontos]
    ys = [float(y) for _, y in pontos]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    palavras = texto.split()
    total = sum(len(p) for p in palavras) + max(len(palavras) - 1, 0)
    saida, inicio = [], 0
    for palavra in palavras:
        a = x0 + (x1 - x0) * inicio / total
        b = x0 + (x1 - x0) * (inicio + len(palavra)) / total
        saida.append((palavra, nota, [[a, y0], [b, y0], [b, y1], [a, y1]]))
        inicio += len(palavra) + 1
    return saida


def _palavras_por_linha(resultado) -> list[list[tuple[str, float, list]]]:
    """(texto, nota, 4 pontos) de cada palavra, linha a linha. O RapidOCR dá as caixas por
    palavra em `word_results` só quando consegue para todas as linhas; senão devolve ali objetos
    sem caixa, e as palavras saem da caixa da linha (`_palavras_da_linha`)."""
    linhas = list(resultado.word_results or ())
    caixas, textos, notas = resultado.boxes, resultado.txts or (), resultado.scores or ()
    saida = []
    for i, texto in enumerate(textos):
        linha = linhas[i] if i < len(linhas) else None
        if isinstance(linha, (tuple, list)) and linha and all(
            isinstance(p, (tuple, list)) and len(p) == 3 and p[2] is not None for p in linha
        ):
            saida.append([(str(t), float(n), b) for t, n, b in linha])
        elif caixas is not None and i < len(caixas):
            saida.append(_palavras_da_linha(str(texto), float(notas[i]), caixas[i]))
    return saida


class LeitorRapido:
    """Mesma interface do `ocr.LeitorOcr` (ler, cfg, versao, modelos), com o RapidOCR lendo a
    página inteira. Para a medição (`medir_ocr --motor rapidocr`); cache em disco opcional."""

    def __init__(self, cfg, cache: CacheOcr | None = None, motor: MotorRapido | None = None) -> None:
        self.cfg = cfg  # ConfiguracaoOcr: dpi e confiança crítica (esta só como referência)
        self.motor = motor or MotorRapido()
        self.versao = f"rapidocr {self.motor.versao}"
        self.modelos: dict[str, str] = {"rapidocr": "PP-OCRv6 small (multilíngue, do pacote)"}
        self.cache = cache

    def ler(self, caminho: Path, numero_pagina: int, ajustes=None) -> PaginaOcr:
        from PIL import Image

        caminho = Path(caminho)
        dpi = getattr(ajustes, "dpi", None) or self.cfg.dpi
        chave = {"formato": VERSAO_DO_CACHE, "motor": self.versao, "pdf": sha256_do_arquivo(caminho),
                 "pagina": numero_pagina, "dpi": dpi}
        if self.cache is not None and (guardado := self.cache.obter(chave)) is not None:
            return guardado
        try:
            with pymupdf.open(caminho) as doc:
                if not 1 <= numero_pagina <= doc.page_count:
                    raise ErroOcr(f"{caminho.name}: não há página {numero_pagina}")
                pixmap = doc[numero_pagina - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            imagem = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
        except ErroOcr:
            raise
        except Exception as erro:
            raise ErroOcr(f"{caminho.name}: {type(erro).__name__}: {erro}") from erro
        texto, palavras = self.motor.ler_imagem(imagem)
        lido = PaginaOcr(texto, palavras, self.versao)
        if self.cache is not None:
            try:
                self.cache.guardar(chave, lido)
            except OSError:
                pass
        return lido
