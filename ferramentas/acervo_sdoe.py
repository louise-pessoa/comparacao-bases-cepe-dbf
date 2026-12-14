"""Ferramenta experimental: baixa do acervo digitalizado da CEPE (acervo.sdoe.com.br) as páginas
de um caderno do Diário Oficial dos anos sem PDF no site (até 2003) e, com --ocr, gera um
PDF pesquisável por dia (imagem + texto do Tesseract) e confere os CNPJs e CACEPEs dos decretos
pelo dígito verificador (ferramentas/acervo_ocr.py).

Por que existe (teste de 10/12/2026): o endereço de onde o lote baixa os cadernos
(captura.py) só tem edições a partir de 01/01/2004. As anteriores estão no acervo, um
visualizador de páginas escaneadas (DocReader/DocPro): cada mês é uma coleção (DO_199911),
cada dia uma pasta ("Dia 30") e cada página tem um número corrido no mês (pagfis). Não há PDF
nem texto: cada página é um JPEG de cerca de 140 dpi (1651 x 2013 no tamanho original).

Limites conhecidos (por isso é só uma ferramenta, fora do lote):
  - o OCR erra números com frequência: no Decreto de 29/11/1999 da DESTAK (PRODEPE), o CNPJ,
    os códigos NBM e as quantidades saíram errados mesmo com a imagem ampliada 2x; o texto
    corrido sai quase todo certo ampliado. CNPJ e CACEPE são relidos e conferidos pelo dígito
    verificador (conferencia.csv); NBM, quantidades e o resto do texto não têm como ser
    conferidos assim. Nada daqui deve ir para a base sem conferência humana da imagem;
  - o acervo pode não ter todos os dias do mês (novembro de 1999 tem 18 pastas). Ele vai além
    de 1999 (1998 e 1990 também respondem);
  - o layout de 1999 (jornal em colunas, capa com notícias) não passa pelo separador do lote.

Como o visualizador funciona (sem navegador): a página do mês traz o formulário ASP.NET; um
POST com o clique na pasta do dia (__EVENTTARGET=T1) devolve a página inicial do dia e os
cadernos dele com a página inicial de cada um (marcadores "1999/11/30;LXXVI-223;PODER
EXECUTIVO"); um POST do Timer1 com a página (hPagFis) devolve o caminho da imagem no cache,
no tamanho pedido em HiddenSize. O servidor guarda o tamanho no estado do formulário: a primeira
página do dia pede o formulário duas vezes (para descobrir o tamanho original e pedi-lo); as
seguintes reusam esse formulário trocando só hPagFis. O caminho traz o número da página
("I0001990-..."), conferido a cada página.

Velocidade: o OCR de cada página começa assim que ela é baixada, em paralelo com o download das
seguintes (a pausa entre páginas deixa o processador livre); o PDF e a conferência de um dia
ficam prontos enquanto o dia seguinte é baixado.

Uso (da raiz do repositório; usa o proxy e o SSL do .env, como a captura):
    python -m ferramentas.acervo_sdoe --mes 1999-11 --listar
    python -m ferramentas.acervo_sdoe --mes 1999-11 --dia 30 --ocr
    python -m ferramentas.acervo_sdoe --mes 1999-11 --ocr            # todos os dias do mês

Saída (padrão dados/acervo_sdoe/AAAA-MM): AAAAMMDD_PoderExecutivo/pNNNN.jpg (as páginas) e, com
--ocr, AAAAMMDD_PoderExecutivo.pdf (pesquisável), AAAAMMDD_PoderExecutivo.txt,
AAAAMMDD_PoderExecutivo.conferencia.json e conferencia.csv (os CNPJs e CACEPEs dos decretos de
todos os dias da pasta, com a situação: confere, corrigido ou revisar). Página já baixada não é
baixada de novo, e o OCR de um dia já feito é reaproveitado.
"""

from __future__ import annotations

import argparse
import html
import http.cookiejar
import logging
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ferramentas import acervo_ocr
from ferramentas.acervo_ocr import decretos_no_texto

__all__ = ["decretos_no_texto"]  # reexportado: era daqui antes do acervo_ocr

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
NOME_DA_CONFERENCIA = "conferencia.csv"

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
# "AAAA/MM/DD;edição;caderno", digitado à mão; variações achadas de 1999 a 2003:
#   - o dia do caderno do município: "06_07" (a edição dos dias 6 e 7, na pasta do dia 07/01/1999)
#     e "01_" (01/06/1999); vale o último dia escrito;
#   - a data como DD/MM/AA em todo o setembro de 2001 ("04/09/01;LXXVIII-167;PODER EXECUTIVO");
#   - um ";" a mais na edição ("1999/08/13;LXXVI;151;PODER EXECUTIVO") e uma vírgula no lugar do
#     último ";" ("2003/02/22;LXXX-39,PODER EXECUTIVO"): o caderno é o último campo.
_MARCADOR = re.compile(
    r"(?P<data>\d{4}/\d{2}/[\d_]*\d{2}[\d_]*|\d{2}/\d{2}/\d{2});(?P<edicao>.*)[;,](?P<nome>[^;,]+)"
)
_DIA_DO_MARCADOR = re.compile(r"\d{2}")


def _data_do_marcador(campo: str) -> str:
    """"AAAA/MM/DD" do campo de data do marcador (ver `_MARCADOR`)."""
    partes = campo.split("/")
    if len(partes[0]) == 4:
        return f"{partes[0]}/{partes[1]}/{_DIA_DO_MARCADOR.findall(partes[2])[-1]}"
    dia, mes, ano = partes
    return f"{'19' if int(ano) >= 50 else '20'}{ano}/{mes}/{dia}"
_IMAGEM = re.compile(r"cache/\d+/I(\d+)-[0-9A-Z]-\d-(\d+)-(\d+)-(\d+)-(\d+)\.JPG")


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


# O nome do caderno no marcador é digitado: "PODER EXCUTIVO" (18 e 20/11/1999), "P0DER EXECUTIVO"
# (04/07/2000), "PODER JUDICIARIO". Ele é comparado sem acentos, espaços e pontuação, com 0 lido
# como O e esta semelhança mínima (um erro de digitação; "PODER LEGISLATIVO" fica bem abaixo).
SEMELHANCA_DO_NOME_DO_CADERNO = 0.9


def _chave_do_caderno(nome: str) -> str:
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", nome) if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", sem_acento.casefold().replace("0", "o"))


def caderno_pedido(cadernos: list[Caderno], pedido: str) -> Caderno | None:
    """O caderno do dia com o nome `pedido`: o de nome igual (sem acentos, espaços e pontuação)
    ou, se não houver, o único de nome parecido (`SEMELHANCA_DO_NOME_DO_CADERNO`). Volta com o
    nome pedido, que dá o nome dos arquivos."""
    chave = _chave_do_caderno(pedido)
    iguais = [c for c in cadernos if _chave_do_caderno(c.nome) == chave]
    parecidos = iguais or [
        c for c in cadernos
        if SequenceMatcher(None, _chave_do_caderno(c.nome), chave).ratio() >= SEMELHANCA_DO_NOME_DO_CADERNO
    ]
    return replace(parecidos[0], nome=pedido.upper()) if len(parecidos) == 1 else None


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
    marcadores = [_MARCADOR.fullmatch(linha) for linha in linhas]
    legiveis = [m for m in marcadores if m]
    bloco = _INICIOS.search(resposta)
    inicios = [int(p) for p in _PAGFIS.findall(bloco.group(1))] if bloco else []
    if not legiveis or len(linhas) != len(inicios):
        raise ErroAcervo(f"marcadores do dia ilegíveis ({len(linhas)} linhas, {len(legiveis)} legíveis, "
                         f"{len(inicios)} páginas)")
    data = _data_do_marcador(legiveis[0]["data"])
    # Cada linha da tabela é um caderno, na ordem das páginas de início; a linha fora do formato
    # entra com o texto dela como nome (o alinhamento com as páginas não depende do formato).
    cadernos = [
        Caderno(m["nome"].strip() if m else linha, m["edicao"].strip() if m else "", inicio,
                proximo - 1 if proximo else None)
        for linha, m, inicio, proximo in zip(linhas, marcadores, inicios, [*inicios[1:], None], strict=True)
    ]
    return data, cadernos


def imagem_da_resposta(resposta: str) -> tuple[str, tuple[int, int]]:
    """O caminho da imagem no cache e o tamanho original da página (largura, altura)."""
    achado = _IMAGEM.search(resposta)
    if achado is None:
        raise ErroAcervo("a resposta não traz a imagem da página")
    altura, largura = int(achado.group(4)), int(achado.group(5))
    return achado.group(0), (largura, altura)


def imagem_confere(caminho: str, pagina: int, tamanho: tuple[int, int]) -> bool:
    """O caminho da imagem é o da `pagina`, mostrada no tamanho original `tamanho`."""
    achado = _IMAGEM.search(caminho)
    largura, altura = tamanho
    return (achado is not None and int(achado.group(1)) == pagina
            and (int(achado.group(2)), int(achado.group(3))) == (altura, largura))


# ----------------------------------------------------------------------------
# Rede
# ----------------------------------------------------------------------------


def _erro_do_servidor(erro: urllib.error.HTTPError) -> str:
    """A mensagem de um erro 5xx do acervo, com o título da página de erro (em 11/12/2026: "The
    current identity (IIS APPPOOL\\DefaultAppPool) does not have write access to ... Temporary
    ASP.NET Files", configuração do servidor deles, em todos os meses)."""
    try:
        pagina = erro.read(64 * 1024).decode("utf-8", errors="replace")
    except OSError:
        pagina = ""
    titulo = re.search(r"<title>(.*?)</title>", pagina, re.DOTALL | re.IGNORECASE)
    detalhe = f": {' '.join(html.unescape(titulo.group(1)).split())[:200]}" if titulo else ""
    return (f"o servidor do acervo deu erro HTTP {erro.code}{detalhe}. O problema é do site "
            f"(https://{HOST}), não do lote: tente mais tarde")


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
        # O formulário que já entregou uma página do dia no tamanho original: (mês, dia), URL e
        # campos. As outras páginas do dia saem dele trocando só hPagFis.
        self._formulario: tuple[tuple[str, int], str, dict[str, str]] | None = None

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
        try:
            with self._opener.open(urllib.request.Request(url, data=corpo, headers=cabecalhos),
                                   timeout=TIMEOUT_SEGUNDOS) as resposta:
                if resposta.status != 200:
                    raise ErroAcervo(f"HTTP {resposta.status} em {url}")
                return resposta.read(MAX_BYTES_POR_PAGINA + 1)
        except urllib.error.HTTPError as erro:
            if erro.code < 500:
                raise
            raise ErroAcervo(_erro_do_servidor(erro)) from erro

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
        """Clica na pasta do dia na árvore e lê os cadernos dele, com até `TENTATIVAS` tentativas
        quando a resposta vem sem nenhum marcador (o servidor às vezes responde vazio: 05/04/2001)."""
        for tentativa in range(1, TENTATIVAS + 1):
            try:
                return self._cadernos(mes, dia)
            except ErroAcervo as erro:
                if "(0 linhas" not in str(erro) or tentativa == TENTATIVAS:
                    raise
                time.sleep(self.pausa * tentativa)
        raise AssertionError("inalcançável")

    def _cadernos(self, mes: str, dia: int) -> tuple[str, list[Caderno]]:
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

    def _imagem(self, url: str, tamanho: str) -> tuple[str, tuple[int, int], dict[str, str]]:
        """Abre a página (formulário novo: o servidor guarda o tamanho pedido no estado do
        formulário) e pede a imagem cabendo em `tamanho` (largura x altura). Devolve também os
        campos enviados, para pedir outras páginas com o mesmo formulário."""
        campos = campos_do_formulario(self._texto(url))
        campos.update({"ScriptManager1": "DocumentoUpdatePanel|Timer1", "__EVENTTARGET": "Timer1",
                       "__EVENTARGUMENT": "", "__ASYNCPOST": "true", "HiddenSize": tamanho})
        caminho, original = imagem_da_resposta(self._texto(url, campos))
        return caminho, original, campos

    def baixar_pagina(self, mes: str, dia: int, pagina: int, destino: Path) -> None:
        """Grava a imagem da página no tamanho original (JPEG) em `destino`, com até
        `TENTATIVAS` tentativas (o visualizador às vezes responde sem a imagem)."""
        for tentativa in range(1, TENTATIVAS + 1):
            try:
                self._baixar_pagina(mes, dia, pagina, destino)
                return
            except (ErroAcervo, OSError) as erro:
                self._formulario = None  # a próxima tentativa abre a página do zero
                if tentativa == TENTATIVAS:
                    raise ErroAcervo(f"página {pagina}: {erro}") from erro
                log.warning("  página %d: %s; tentando de novo", pagina, erro)
                time.sleep(self.pausa * 2 * tentativa)

    def _pelo_formulario_do_dia(self, mes: str, dia: int, pagina: int) -> str | None:
        """O caminho da imagem pedido com o formulário de outra página do mesmo dia (um pedido a
        menos). None: sem formulário do dia, ou a resposta não é a página no tamanho original."""
        if self._formulario is None or self._formulario[0] != (mes, dia):
            return None
        _, url, campos = self._formulario
        try:
            caminho, original = imagem_da_resposta(self._texto(url, {**campos, "hPagFis": str(pagina)}))
        except ErroAcervo:
            caminho, original = "", (0, 0)
        if not imagem_confere(caminho, pagina, original):
            self._formulario = None
            return None
        return caminho

    def _pela_pagina(self, mes: str, dia: int, pagina: int) -> str:
        """O caminho da imagem abrindo a página do zero: pede no tamanho da janela, que revela o
        tamanho original, e de novo no original se veio reduzida."""
        url = self.url(mes, dia, pagina)
        caminho, (largura, altura), campos = self._imagem(url, TAMANHO_DA_JANELA)
        if not imagem_confere(caminho, pagina, (largura, altura)):
            caminho, _, campos = self._imagem(url, f"{largura}x{altura}")
            if not imagem_confere(caminho, pagina, (largura, altura)):
                raise ErroAcervo(f"o acervo não entregou a página {pagina} no tamanho original "
                                 f"({largura}x{altura}): {caminho}")
        self._formulario = ((mes, dia), url, campos)
        return caminho

    def _baixar_pagina(self, mes: str, dia: int, pagina: int, destino: Path) -> None:
        caminho = self._pelo_formulario_do_dia(mes, dia, pagina) or self._pela_pagina(mes, dia, pagina)
        dados = self._abrir(f"https://{HOST}/docreader/{caminho}")
        if len(dados) > MAX_BYTES_POR_PAGINA or not dados.startswith(b"\xff\xd8"):
            raise ErroAcervo(f"a imagem da página {pagina} não é um JPEG válido")
        parcial = destino.with_name(destino.name + ".part")
        parcial.write_bytes(dados)
        parcial.replace(destino)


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
    conferidos: int = 0  # CNPJs e CACEPEs que passam no dígito verificador como lidos
    corrigidos: int = 0  # ... que a releitura corrigiu
    a_revisar: int = 0  # números sem leitura segura e pés de decreto sob o carimbo
    conferencia: Path | None = None  # o conferencia.csv da pasta

    @property
    def total_de_decretos(self) -> int:
        return sum(len(n) for n in self.decretos.values())

    def registrar_dia(self, data: str, texto: str, itens: list[acervo_ocr.ItemDeConferencia]) -> None:
        self.decretos[data] = decretos_no_texto(texto)
        self.conferidos += sum(i.situacao == acervo_ocr.CONFERE for i in itens)
        self.corrigidos += sum(i.situacao == acervo_ocr.CORRIGIDO for i in itens)
        self.a_revisar += sum(i.a_revisar for i in itens)


@dataclass(frozen=True)
class _Dia:
    data: str
    nome: str  # AAAAMMDD_PoderExecutivo
    paginas: list[Path]


def _arquivos_do_dia(saida: Path, nome: str) -> tuple[Path, Path, Path]:
    return saida / f"{nome}.pdf", saida / f"{nome}.txt", saida / f"{nome}.conferencia.json"


def _ocr_reaproveitado(saida: Path, dia: _Dia) -> tuple[str, list[acervo_ocr.ItemDeConferencia]] | None:
    """O texto e a conferência do dia, se o OCR dele já está feito: o PDF, o .txt e a conferência
    (na versão atual) existem, e o PDF tem todas as páginas e é mais novo que elas."""
    import pymupdf

    pdf, txt, conferencia = _arquivos_do_dia(saida, dia.nome)
    if not (pdf.exists() and txt.exists() and conferencia.exists()):
        return None
    if pdf.stat().st_mtime < max(p.stat().st_mtime for p in dia.paginas):
        return None
    itens = acervo_ocr.ler_conferencia_do_dia(conferencia)
    if itens is None:
        return None
    try:
        with acervo_ocr.TRAVA_DO_PYMUPDF, pymupdf.open(pdf) as documento:
            if documento.page_count != len(dia.paginas):
                return None
    except Exception:  # PDF quebrado: refaz
        return None
    return txt.read_text(encoding="utf-8"), itens


def _terminar_dia(leitor, executor: ThreadPoolExecutor, saida: Path, dia: _Dia,
                  fase_1: list[Future]) -> tuple[_Dia, str, list[acervo_ocr.ItemDeConferencia]]:
    """Espera a fase 1 das páginas do dia, faz a fase 2 nas páginas de decreto e grava o PDF, o
    .txt e a conferência (por último: é ela que marca o dia como feito)."""
    leituras = [futuro.result() for futuro in fase_1]
    fase_2 = {i: executor.submit(leitor.fase_2, dia.paginas[i], linhas)
              for i, linhas in acervo_ocr.paginas_da_fase_2(leituras).items()}
    releituras = {i: futuro.result() for i, futuro in fase_2.items()}
    itens = acervo_ocr.conferir_dia(dia.data, leituras, releituras)
    pdf, txt, conferencia = _arquivos_do_dia(saida, dia.nome)
    conferencia.unlink(missing_ok=True)
    texto = acervo_ocr.montar_pdf(leituras, pdf, txt)
    acervo_ocr.gravar_conferencia_do_dia(itens, conferencia)
    return dia, texto, itens


def _registrar(resultado: ResultadoDoMes, dia: _Dia, texto: str, itens: list[acervo_ocr.ItemDeConferencia],
               registro: logging.Logger) -> None:
    resultado.registrar_dia(dia.data, texto, itens)
    contagem = {s: sum(i.situacao == s for i in itens)
                for s in (acervo_ocr.CONFERE, acervo_ocr.CORRIGIDO, acervo_ocr.REVISAR)}
    registro.info("  OCR de %s: %s.pdf; decretos no texto: %s; CNPJ/CACEPE: %d confere(m), %d corrigido(s); "
                  "a revisar: %d", dia.data, dia.nome, ", ".join(resultado.decretos[dia.data]) or "nenhum",
                  contagem[acervo_ocr.CONFERE], contagem[acervo_ocr.CORRIGIDO], contagem[acervo_ocr.REVISAR])


def _colher(dias_no_ocr: list[Future], resultado: ResultadoDoMes, registro: logging.Logger, esperar: bool) -> None:
    """Registra, na ordem, os dias cujo OCR terminou (com `esperar`, todos)."""
    while dias_no_ocr and (esperar or dias_no_ocr[0].done()):
        try:
            dia, texto, itens = dias_no_ocr.pop(0).result()
        except acervo_ocr.ErroOcrDoAcervo as erro:
            raise ErroAcervo(f"OCR: {erro}") from erro
        _registrar(resultado, dia, texto, itens, registro)


def _com_o_fim_pelo_dia_seguinte(acervo: Acervo, mes: str, dia: int, caderno: Caderno) -> Caderno:
    """O último caderno do dia (o único, às vezes: 15/06/2001, 02/01/2003) termina na página
    antes da primeira do dia seguinte do mês. No último dia do mês, fica sem fim (None)."""
    seguintes = [d for d in acervo.dias(mes) if d > dia]
    if not seguintes:
        return caderno
    _, do_seguinte = acervo.cadernos(mes, seguintes[0])
    fim = min(c.primeira for c in do_seguinte) - 1
    return replace(caderno, ultima=fim) if fim >= caderno.primeira else caderno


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
    leitor=None,
) -> ResultadoDoMes:
    """Baixa as páginas do `caderno` de cada dia do mês (ou só de `dias`) em `saida` e, com
    `ocr`, gera o PDF pesquisável, o .txt e a conferência de cada dia e o conferencia.csv da
    pasta. O OCR de cada página roda enquanto as seguintes são baixadas. Página já baixada não é
    baixada de novo, e o OCR de um dia já feito é reaproveitado. `leitor`: o OCR (padrão: o
    Tesseract de `cfg_ocr`). Levanta ErroAcervo/OSError; com erro no meio, os dias já baixados
    terminam o OCR antes (para serem reaproveitados na próxima vez)."""
    resultado = ResultadoDoMes()
    with ExitStack() as pilha:
        if ocr:
            if leitor is None:
                if cfg_ocr is None:
                    from dbf_cepe.config import ConfiguracaoOcr

                    cfg_ocr = ConfiguracaoOcr()
                try:
                    leitor = pilha.enter_context(acervo_ocr.abrir_leitor(cfg_ocr))
                except acervo_ocr.ErroOcrDoAcervo as erro:
                    raise ErroAcervo(str(erro)) from erro
            # O das páginas entra antes: ao sair (em ordem inversa), os dias terminam antes de ele fechar.
            paginas_no_ocr = pilha.enter_context(ThreadPoolExecutor(os.cpu_count() or 1, "acervo_ocr"))
            dias_em_andamento = pilha.enter_context(ThreadPoolExecutor(1, "acervo_dia"))
        dias_no_ocr: list[Future] = []
        do_dia: dict[Path, Future] = {}  # fase 1 das páginas do dia em andamento
        try:
            for dia in dias or acervo.dias(mes):
                data, cadernos = acervo.cadernos(mes, dia)
                escolhido = caderno_pedido(cadernos, caderno)
                if escolhido is None:
                    resultado.avisos.append(f"{data}: sem o caderno {caderno} (tem {', '.join(c.nome for c in cadernos)})")
                    registro.warning("%s", resultado.avisos[-1])
                    continue
                if escolhido.ultima is None:
                    escolhido = _com_o_fim_pelo_dia_seguinte(acervo, mes, dia, escolhido)
                if escolhido.ultima is None:
                    resultado.avisos.append(f"{data}: {escolhido.nome} é o último caderno do dia; o fim dele não "
                                            "aparece no acervo, pulado")
                    registro.warning("%s", resultado.avisos[-1])
                    continue
                nome = f"{data.replace('/', '')}_{escolhido.nome_de_arquivo}"
                pasta = saida / nome
                pasta.mkdir(parents=True, exist_ok=True)
                atual = _Dia(data, nome, [pasta / f"p{n:04d}.jpg" for n in range(escolhido.primeira, escolhido.ultima + 1)])
                faltam = [p for p in atual.paginas if not p.exists()]
                registro.info("%s: %s, páginas %d a %d (%d a baixar)", data, escolhido.nome, escolhido.primeira,
                              escolhido.ultima, len(faltam))
                feito = _ocr_reaproveitado(saida, atual) if ocr and not faltam else None
                fazer_ocr = ocr and feito is None
                do_dia = {p: paginas_no_ocr.submit(leitor.fase_1, p, int(p.stem[1:]))
                          for p in atual.paginas if p not in faltam} if fazer_ocr else {}
                for caminho in faltam:
                    acervo.baixar_pagina(mes, dia, int(caminho.stem[1:]), caminho)
                    resultado.baixadas += 1
                    if fazer_ocr:
                        do_dia[caminho] = paginas_no_ocr.submit(leitor.fase_1, caminho, int(caminho.stem[1:]))
                    time.sleep(acervo.pausa)
                resultado.dias.append(data)
                resultado.paginas += len(atual.paginas)
                if feito is not None:
                    _colher(dias_no_ocr, resultado, registro, esperar=True)  # mantém a ordem dos dias
                    _registrar(resultado, atual, *feito, registro)
                elif fazer_ocr:
                    dias_no_ocr.append(dias_em_andamento.submit(
                        _terminar_dia, leitor, paginas_no_ocr, saida, atual, [do_dia[p] for p in atual.paginas]))
                do_dia = {}
                _colher(dias_no_ocr, resultado, registro, esperar=False)
            if dias_no_ocr:
                registro.info("Terminando o OCR dos últimos dias...")
            _colher(dias_no_ocr, resultado, registro, esperar=True)
        except BaseException as erro:
            for futuro in do_dia.values():  # o dia que estava sendo baixado não termina
                futuro.cancel()
            if ocr and isinstance(erro, KeyboardInterrupt):
                paginas_no_ocr.shutdown(wait=False, cancel_futures=True)
            elif dias_no_ocr:
                registro.info("Terminando o OCR dos dias já baixados antes de parar...")
            raise
    if ocr and resultado.dias:
        resultado.conferencia = saida / NOME_DA_CONFERENCIA
        no_csv = acervo_ocr.gravar_csv_do_mes(saida, resultado.conferencia)
        registro.info("Conferência dos CNPJs e CACEPEs dos decretos: %s (%d item(ns) a revisar na pasta)",
                      resultado.conferencia, no_csv)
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
