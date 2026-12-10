"""Ferramenta experimental: baixa do acervo digitalizado da CEPE (acervo.sdoe.com.br) as páginas
de um caderno do Diário Oficial dos anos sem PDF no site (até 2003) e, com --ocr, gera um
PDF pesquisável por dia (imagem + texto do Tesseract).

Por que existe (teste de 10/12/2026): o endereço de onde o lote baixa os cadernos
(captura.py) só tem edições a partir de 01/01/2004. As anteriores estão no acervo, um
visualizador de páginas escaneadas (DocReader/DocPro): cada mês é uma coleção (DO_199911),
cada dia uma pasta ("Dia 30") e cada página tem um número corrido no mês (pagfis). Não há PDF
nem texto: cada página é um JPEG de cerca de 140 dpi (1651 x 2013 no tamanho original).

Limites conhecidos (por isso é só uma ferramenta, fora do lote):
  - o OCR erra números com frequência: no Decreto de 29/11/1999 da DESTAK (PRODEPE), o CNPJ,
    os códigos NBM e as quantidades saíram errados mesmo com a imagem ampliada 2x; o texto
    corrido sai quase todo certo ampliado. Nada daqui deve ir para a base sem conferência
    humana da imagem;
  - o acervo pode não ter todos os dias do mês (novembro de 1999 tem 18 pastas). Ele vai além
    de 1999 (1998 e 1990 também respondem);
  - o layout de 1999 (jornal em colunas, capa com notícias) não passa pelo separador do lote.

Como o visualizador funciona (sem navegador): a página do mês traz o formulário ASP.NET; um
POST com o clique na pasta do dia (__EVENTTARGET=T1) devolve a página inicial do dia e os
cadernos dele com a página inicial de cada um (marcadores "1999/11/30;LXXVI-223;PODER
EXECUTIVO"); um POST do Timer1 com a página (hPagFis) devolve o caminho da imagem no cache,
no tamanho pedido em HiddenSize.

Uso (da raiz do repositório; usa o proxy e o SSL do .env, como a captura):
    python -m ferramentas.acervo_sdoe --mes 1999-11 --listar
    python -m ferramentas.acervo_sdoe --mes 1999-11 --dia 30 --ocr
    python -m ferramentas.acervo_sdoe --mes 1999-11 --ocr            # todos os dias do mês

Saída (padrão dados/acervo_sdoe/AAAA-MM): AAAAMMDD_PoderExecutivo/pNNNN.jpg (as páginas) e, com
--ocr, AAAAMMDD_PoderExecutivo.pdf (pesquisável) e AAAAMMDD_PoderExecutivo.txt. Página já
baixada não é baixada de novo. No fim, lista os números de decreto achados no texto do OCR.
"""

from __future__ import annotations

import argparse
import html
import http.cookiejar
import io
import logging
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HOST = "acervo.sdoe.com.br"
URL_DO_LEITOR = f"https://{HOST}/docreader/docreader.aspx"
# O visualizador (ASP.NET) só aceita o POST parcial de quem parece um navegador; a ferramenta
# continua se identificando no fim.
USER_AGENT = "Mozilla/5.0 (compatible; comparacao-bases-CEPE-DBF; DBF/SEFAZ-PE)"
TIMEOUT_SEGUNDOS = 60
TENTATIVAS = 3
PAUSA_PADRAO = 2.0  # segundos entre páginas: cortesia com o servidor do acervo
MAX_BYTES_POR_PAGINA = 20 * 1024 * 1024
TAMANHO_DA_JANELA = "1244x620"  # o do visualizador num navegador comum
CADERNO_PADRAO = "PODER EXECUTIVO"
# Ampliação antes do OCR: com 2x, o texto corrido do teste de 30/11/1999 saiu quase todo certo
# (sem ampliar: "GOMÉRCIO", "Bnanciamento", "conto" por "cento").
AMPLIACAO_DO_OCR = 2
DPI_DO_ACERVO = 140

log = logging.getLogger("acervo_sdoe")


class ErroAcervo(Exception):
    """Resposta inesperada do acervo."""


# ----------------------------------------------------------------------------
# Leitura das respostas do visualizador
# ----------------------------------------------------------------------------

_INPUT = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
_ATRIBUTO = re.compile(r'\b(name|value|type)="([^"]*)"', re.IGNORECASE)
_PASTA_DO_DIA = re.compile(r'<span class="rtIn">\s*Dia (\d{2})\s*</span>')
_PAGINA_ATUAL = re.compile(r'id="hPagFis" value="(\d+)"')
_INICIOS = re.compile(r'"_clientKeyValues":\{(.*?)\}\}', re.DOTALL)
_PAGFIS = re.compile(r'"PagFis":"(\d+)"')
_LINHA_DO_GRID = re.compile(r'<tr[^>]*class="rg(?:Alt)?Row[^"]*"[^>]*>(.*?)</tr>', re.DOTALL)
_MARCADOR = re.compile(r"(\d{4})/(\d{2})/(\d{2});([^;]*);(.+)")
_IMAGEM = re.compile(r"cache/\d+/I\d+-[0-9A-Z]-\d-(\d+)-(\d+)-(\d+)-(\d+)\.JPG")
# Título do decreto (em maiúsculas, no começo da linha), não o decreto citado no texto.
_DECRETO = re.compile(r"^\W{0,3}DECRETO\s+N\S{0,2}\s*([0-9][0-9.+]{3,7})", re.MULTILINE)


@dataclass(frozen=True)
class Caderno:
    """Um caderno de um dia no acervo: nome ("PODER EXECUTIVO") e páginas (pagfis)."""

    nome: str
    edicao: str
    primeira: int
    ultima: int | None  # None: o último caderno do dia (o fim não aparece nos marcadores)

    @property
    def nome_de_arquivo(self) -> str:
        return "".join(p.capitalize() for p in re.findall(r"\w+", self.nome))


def campos_do_formulario(pagina: str) -> dict[str, str]:
    """Os campos hidden e de texto do formulário ASP.NET, como o navegador os enviaria."""
    campos: dict[str, str] = {}
    for tag in _INPUT.findall(pagina):
        atributos = {k.lower(): html.unescape(v) for k, v in _ATRIBUTO.findall(tag)}
        if "name" in atributos and atributos.get("type", "text").lower() in ("hidden", "text"):
            campos[atributos["name"]] = atributos.get("value", "")
    return campos


def dias_do_mes(pagina: str) -> list[int]:
    """Os dias com pasta no acervo, na ordem da árvore de pastas (o índice é o do clique). O
    nome da pasta aberta também aparece fora da árvore, num <span id="PastaTxt">."""
    return [int(d) for d in _PASTA_DO_DIA.findall(pagina)]


def cadernos_do_dia(resposta: str) -> tuple[str, list[Caderno]]:
    """A data ("1999/11/30") e os cadernos do dia, dos marcadores da resposta."""
    linhas = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", x)).split()) for x in _LINHA_DO_GRID.findall(resposta)]
    marcadores = [m for m in (_MARCADOR.fullmatch(linha) for linha in linhas) if m]
    bloco = _INICIOS.search(resposta)
    inicios = [int(p) for p in _PAGFIS.findall(bloco.group(1))] if bloco else []
    if not marcadores or len(marcadores) != len(inicios):
        raise ErroAcervo(f"marcadores do dia ilegíveis ({len(marcadores)} linhas, {len(inicios)} páginas)")
    data = "/".join(marcadores[0].group(1, 2, 3))
    cadernos = [
        Caderno(m.group(5).strip(), m.group(4).strip(), inicio, proximo - 1 if proximo else None)
        for m, inicio, proximo in zip(marcadores, inicios, [*inicios[1:], None], strict=True)
    ]
    return data, cadernos


def imagem_da_resposta(resposta: str) -> tuple[str, tuple[int, int]]:
    """O caminho da imagem no cache e o tamanho original da página (largura, altura)."""
    achado = _IMAGEM.search(resposta)
    if achado is None:
        raise ErroAcervo("a resposta não traz a imagem da página")
    altura, largura = int(achado.group(3)), int(achado.group(4))
    return achado.group(0), (largura, altura)


def decretos_no_texto(texto: str) -> list[str]:
    """Os números dos títulos de decreto no texto do OCR ("21.878"), na ordem, sem repetir. O
    OCR pode trocar dígitos ("2+.880"): é só uma pista de onde procurar na imagem."""
    vistos: list[str] = []
    for numero in (n.rstrip(".") for n in _DECRETO.findall(texto)):
        if numero not in vistos:
            vistos.append(numero)
    return vistos


# ----------------------------------------------------------------------------
# Rede
# ----------------------------------------------------------------------------


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise ErroAcervo(f"redirecionamento recusado ({code}) para {newurl}")


class Acervo:
    """Sessão com o visualizador do acervo (cookies, proxy e SSL como na captura)."""

    def __init__(self, proxy: str | None = None, ssl_estrito: bool = True, pausa: float = PAUSA_PADRAO) -> None:
        from dbf_cepe.captura import _contexto_ssl

        manipuladores: list[Any] = [
            _SemRedirecionamento(),
            urllib.request.HTTPSHandler(context=_contexto_ssl(ssl_estrito)),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        ]
        if proxy:
            manipuladores.insert(0, urllib.request.ProxyHandler({"https": proxy, "http": proxy}))
        self._opener = urllib.request.build_opener(*manipuladores)
        self.pausa = pausa

    def _abrir(self, url: str, dados: dict[str, str] | None = None) -> bytes:
        partes = urllib.parse.urlsplit(url)
        if partes.scheme != "https" or partes.hostname != HOST:
            raise ErroAcervo(f"URL fora do acervo: {url}")
        cabecalhos = {"User-Agent": USER_AGENT}
        corpo = None
        if dados is not None:
            corpo = urllib.parse.urlencode(dados).encode()
            cabecalhos.update({"X-Requested-With": "XMLHttpRequest", "X-MicrosoftAjax": "Delta=true",
                               "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
        with self._opener.open(urllib.request.Request(url, data=corpo, headers=cabecalhos),
                               timeout=TIMEOUT_SEGUNDOS) as resposta:
            if resposta.status != 200:
                raise ErroAcervo(f"HTTP {resposta.status} em {url}")
            return resposta.read(MAX_BYTES_POR_PAGINA + 1)

    def _texto(self, url: str, dados: dict[str, str] | None = None) -> str:
        return self._abrir(url, dados).decode("utf-8", errors="replace")

    @staticmethod
    def url(mes: str, dia: int | None = None, pagina: int | None = None) -> str:
        parametros = {"bib": f"DO_{mes.replace('-', '')}"}
        if dia is not None:
            parametros["pasta"] = f"Dia {dia:02d}"
        if pagina is not None:
            parametros["pagfis"] = str(pagina)
        return f"{URL_DO_LEITOR}?{urllib.parse.urlencode(parametros)}"

    def dias(self, mes: str) -> list[int]:
        dias = dias_do_mes(self._texto(self.url(mes)))
        if not dias:
            raise ErroAcervo(f"o acervo não tem pastas em {mes}")
        return dias

    def cadernos(self, mes: str, dia: int) -> tuple[str, list[Caderno]]:
        """Clica na pasta do dia na árvore e lê os cadernos dele."""
        url = self.url(mes)
        pagina = self._texto(url)
        dias = dias_do_mes(pagina)
        if dia not in dias:
            raise ErroAcervo(f"o acervo não tem o dia {dia:02d} em {mes} (tem {', '.join(f'{d:02d}' for d in dias)})")
        indice = str(dias.index(dia))
        campos = campos_do_formulario(pagina)
        campos.update({
            "ScriptManager1": "PastasUpdatePanel|T1", "__EVENTTARGET": "T1", "__ASYNCPOST": "true",
            "__EVENTARGUMENT": '{"commandName":"Click","index":"%s"}' % indice,
            "T1_ClientState": '{"expandedNodes":[],"collapsedNodes":[],"logEntries":[],"selectedNodes":["%s"],'
                              '"checkedNodes":[],"scrollPosition":0}' % indice,
        })
        return cadernos_do_dia(self._texto(url, campos))

    def _imagem(self, url: str, tamanho: str) -> tuple[str, tuple[int, int]]:
        """Abre a página (formulário novo: o servidor guarda o tamanho pedido na sessão do
        formulário) e pede a imagem cabendo em `tamanho` (largura x altura)."""
        campos = campos_do_formulario(self._texto(url))
        campos.update({"ScriptManager1": "DocumentoUpdatePanel|Timer1", "__EVENTTARGET": "Timer1",
                       "__EVENTARGUMENT": "", "__ASYNCPOST": "true", "HiddenSize": tamanho})
        return imagem_da_resposta(self._texto(url, campos))

    def baixar_pagina(self, mes: str, dia: int, pagina: int, destino: Path) -> None:
        """Grava a imagem da página no tamanho original (JPEG) em `destino`, com até
        `TENTATIVAS` tentativas (o visualizador às vezes responde sem a imagem)."""
        for tentativa in range(1, TENTATIVAS + 1):
            try:
                self._baixar_pagina(mes, dia, pagina, destino)
                return
            except (ErroAcervo, OSError) as erro:
                if tentativa == TENTATIVAS:
                    raise ErroAcervo(f"página {pagina}: {erro}") from erro
                log.warning("  página %d: %s; tentando de novo", pagina, erro)
                time.sleep(self.pausa * 2 * tentativa)

    def _baixar_pagina(self, mes: str, dia: int, pagina: int, destino: Path) -> None:
        url = self.url(mes, dia, pagina)
        caminho, (largura, altura) = self._imagem(url, TAMANHO_DA_JANELA)
        original = f"{largura}x{altura}"
        if f"-{altura:06d}-{largura:06d}-" not in caminho:  # veio reduzida: pede o tamanho original
            caminho, _ = self._imagem(url, original)
            if f"-{altura:06d}-{largura:06d}-" not in caminho:
                raise ErroAcervo(f"o acervo não entregou a página no tamanho original ({original})")
        dados = self._abrir(f"https://{HOST}/docreader/{caminho}")
        if len(dados) > MAX_BYTES_POR_PAGINA or not dados.startswith(b"\xff\xd8"):
            raise ErroAcervo(f"a imagem da página {pagina} não é um JPEG válido")
        parcial = destino.with_name(destino.name + ".part")
        parcial.write_bytes(dados)
        parcial.replace(destino)


# ----------------------------------------------------------------------------
# OCR
# ----------------------------------------------------------------------------


def pdf_pesquisavel(paginas: list[Path], destino_pdf: Path, destino_txt: Path, cfg_ocr) -> str:
    """Um PDF com a imagem de cada página e o texto do OCR por cima; devolve o texto."""
    import pymupdf
    from PIL import Image

    from dbf_cepe.leitura import ocr

    executavel = ocr.localizar_tesseract(cfg_ocr)
    if executavel is None:
        raise ErroAcervo("Tesseract não encontrado: instale-o ou informe TESSERACT_CMD no .env (ver docs/uso.md)")
    pytesseract = ocr._pytesseract(executavel)
    # Uma thread por chamada: com várias, o Tesseract fica muito mais lento numa máquina ocupada.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    config = f"--dpi {DPI_DO_ACERVO * AMPLIACAO_DO_OCR}"

    def ler(caminho: Path) -> bytes:
        with Image.open(caminho) as original:
            imagem = original.convert("L")
            imagem = imagem.resize((imagem.width * AMPLIACAO_DO_OCR, imagem.height * AMPLIACAO_DO_OCR), Image.LANCZOS)
        return pytesseract.image_to_pdf_or_hocr(imagem, lang=cfg_ocr.idioma, config=config, extension="pdf")

    documento, textos = pymupdf.open(), []
    # Cada chamada do Tesseract é um processo à parte: várias páginas ao mesmo tempo, na ordem.
    with ocr._tessdata(cfg_ocr), ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as executor:
        for pdf in executor.map(ler, paginas):
            with pymupdf.open(stream=io.BytesIO(pdf), filetype="pdf") as pagina:
                textos.append(pagina[0].get_text("text"))
                documento.insert_pdf(pagina)
    parcial = destino_pdf.with_name(destino_pdf.name + ".part")
    documento.save(parcial, garbage=3, deflate=True)
    documento.close()
    parcial.replace(destino_pdf)
    texto = "\n\f".join(textos)
    destino_txt.write_text(texto, encoding="utf-8")
    return texto


# ----------------------------------------------------------------------------
# Um mês
# ----------------------------------------------------------------------------


@dataclass
class ResultadoDoMes:
    """O que se fez num mês do acervo (usado também pelo lote_historico)."""

    dias: list[str] = field(default_factory=list)  # as datas processadas ("1999/11/30")
    paginas: int = 0
    baixadas: int = 0
    decretos: dict[str, list[str]] = field(default_factory=dict)  # data -> números no OCR
    avisos: list[str] = field(default_factory=list)

    @property
    def total_de_decretos(self) -> int:
        return sum(len(n) for n in self.decretos.values())


def _ocr_em_dia(pdf: Path, txt: Path, paginas: list[Path]) -> bool:
    """O PDF pesquisável do dia já existe, com todas as páginas e mais novo que elas."""
    import pymupdf

    if not (pdf.exists() and txt.exists()):
        return False
    if pdf.stat().st_mtime < max(p.stat().st_mtime for p in paginas):
        return False
    try:
        with pymupdf.open(pdf) as documento:
            return documento.page_count == len(paginas)
    except Exception:  # PDF quebrado: refaz
        return False


def processar_mes(
    acervo: Acervo,
    mes: str,
    saida: Path,
    *,
    dias: list[int] | None = None,
    caderno: str = CADERNO_PADRAO,
    ocr: bool = True,
    cfg_ocr=None,
    registro: logging.Logger = log,
) -> ResultadoDoMes:
    """Baixa as páginas do `caderno` de cada dia do mês (ou só de `dias`) em `saida` e, com
    `ocr`, gera o PDF pesquisável e o .txt de cada dia. Página já baixada não é baixada de
    novo, e o OCR de um dia já feito é reaproveitado. Levanta ErroAcervo/OSError."""
    resultado = ResultadoDoMes()
    for dia in dias or acervo.dias(mes):
        data, cadernos = acervo.cadernos(mes, dia)
        escolhido = next((c for c in cadernos if c.nome.casefold() == caderno.casefold()), None)
        if escolhido is None:
            resultado.avisos.append(f"{data}: sem o caderno {caderno} (tem {', '.join(c.nome for c in cadernos)})")
            registro.warning("%s", resultado.avisos[-1])
            continue
        if escolhido.ultima is None:
            resultado.avisos.append(f"{data}: {escolhido.nome} é o último caderno do dia; o fim dele não aparece "
                                    "no acervo, pulado")
            registro.warning("%s", resultado.avisos[-1])
            continue
        nome = f"{data.replace('/', '')}_{escolhido.nome_de_arquivo}"
        pasta = saida / nome
        pasta.mkdir(parents=True, exist_ok=True)
        paginas = [pasta / f"p{n:04d}.jpg" for n in range(escolhido.primeira, escolhido.ultima + 1)]
        faltam = [p for p in paginas if not p.exists()]
        registro.info("%s: %s, páginas %d a %d (%d a baixar)", data, escolhido.nome, escolhido.primeira,
                      escolhido.ultima, len(faltam))
        for caminho in faltam:
            acervo.baixar_pagina(mes, dia, int(caminho.stem[1:]), caminho)
            resultado.baixadas += 1
            time.sleep(acervo.pausa)
        resultado.dias.append(data)
        resultado.paginas += len(paginas)
        if ocr:
            pdf, txt = saida / f"{nome}.pdf", saida / f"{nome}.txt"
            if _ocr_em_dia(pdf, txt, paginas):
                texto = txt.read_text(encoding="utf-8")
            else:
                if cfg_ocr is None:
                    from dbf_cepe.config import ConfiguracaoOcr

                    cfg_ocr = ConfiguracaoOcr()
                texto = pdf_pesquisavel(paginas, pdf, txt, cfg_ocr)
            resultado.decretos[data] = decretos_no_texto(texto)
            registro.info("  OCR: %s.pdf; decretos no texto: %s", nome, ", ".join(resultado.decretos[data]) or "nenhum")
    return resultado


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------


def _mes(texto: str) -> str:
    if not re.fullmatch(r"(19\d\d|200[0-3])-(0[1-9]|1[0-2])", texto) or texto < "1916-01":
        raise argparse.ArgumentTypeError(
            f"mês inválido: {texto!r} (use AAAA-MM até 2003-12; de 2004 em diante, o lote baixa os PDFs)")
    return texto


def abrir_acervo(cfg, pausa: float = PAUSA_PADRAO) -> Acervo:
    """Sessão com o acervo usando o proxy (HTTPS_PROXY, também "auto") e o SSL de `cfg`."""
    from dbf_cepe import proxy

    endereco = cfg.proxy_https
    if endereco == proxy.VALOR_AUTOMATICO:
        endereco = proxy.resolver_proxy(endereco, URL_DO_LEITOR)
    return Acervo(endereco, cfg.ssl_estrito, max(pausa, 0.5))


def _configuracao():
    """Proxy, SSL e OCR do .env (como a captura). Sem .env válido, os padrões."""
    from dbf_cepe import proxy
    from dbf_cepe.config import ConfiguracaoOcr, ErroConfiguracao, carregar_configuracao

    try:
        cfg = carregar_configuracao()
    except ErroConfiguracao as erro:
        log.warning("configuração não carregada (%s); sem proxy e com o OCR padrão", erro)
        return None, True, ConfiguracaoOcr()
    endereco = cfg.proxy_https
    if endereco == proxy.VALOR_AUTOMATICO:
        endereco = proxy.resolver_proxy(endereco, URL_DO_LEITOR)
    return endereco, cfg.ssl_estrito, cfg.ocr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mes", type=_mes, required=True, help="AAAA-MM, até 2003-12")
    parser.add_argument("--dia", type=int, action="append", help="só este dia (pode repetir); padrão: todos")
    parser.add_argument("--caderno", default=CADERNO_PADRAO, help=f"nome do caderno (padrão: {CADERNO_PADRAO})")
    parser.add_argument("--saida", type=Path, help="pasta de saída (padrão: dados/acervo_sdoe/AAAA-MM)")
    parser.add_argument("--ocr", action="store_true", help="gera o PDF pesquisável e o .txt de cada dia")
    parser.add_argument("--listar", action="store_true", help="só lista os dias e cadernos, sem baixar")
    parser.add_argument("--pausa", type=float, default=PAUSA_PADRAO, help="segundos entre páginas")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    endereco_proxy, ssl_estrito, cfg_ocr = _configuracao()
    acervo = Acervo(endereco_proxy, ssl_estrito, max(args.pausa, 0.5))
    saida = args.saida or Path("dados") / "acervo_sdoe" / args.mes
    try:
        if args.listar:
            for dia in args.dia or acervo.dias(args.mes):
                data, cadernos = acervo.cadernos(args.mes, dia)
                log.info("%s: %s", data, "; ".join(
                    f"{c.nome} ({c.edicao}) p. {c.primeira}-{c.ultima or '?'}" for c in cadernos))
            return 0
        processar_mes(acervo, args.mes, saida, dias=args.dia, caderno=args.caderno, ocr=args.ocr, cfg_ocr=cfg_ocr)
    except (ErroAcervo, OSError) as erro:
        log.error("ERRO: %s", erro)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
