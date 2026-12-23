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

Download e OCR separados (decisão de 14/12/2026; antes andavam juntos, e um timeout do OCR na
página 994 de 1999-04 parou o download do mês): `baixar_mes` só usa a rede e anota em
dias_do_acervo.json cada dia com todas as páginas baixadas; `fazer_ocr_do_mes` só lê a pasta. No
lote, o OCR roda depois do download de todos os meses da rodada, e um erro de OCR não é falha de
download: o dia fica pendente e é refeito na vez seguinte, sem baixar de novo. No OCR, as páginas
são lidas em paralelo (OCR_PROCESSOS; padrão: metade dos processadores lógicos) e a fase 1 de um dia
roda enquanto o anterior termina; a página que passa do tempo é lida de novo no fim, com um limite
maior. Quando mais de uma página de um dia passa do tempo, o PC não está dando conta: daí em diante,
o OCR lê metade das páginas por vez (decisão de 16/12/2026: com um Tesseract por processador lógico,
centenas de páginas de 1999-05 a 1999-07 passaram dos 120 s e foram relidas uma por uma, e a rodada
levou 9h23).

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
import http.client
import http.cookiejar
import json
import logging
import os
import re
import ssl
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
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
# Conexão que cai sem resposta ("Remote end closed connection without response", 16/12/2026, em
# 1999-06 e 1999-07 seguidos): o pedido é feito de novo depois destas pausas (segundos), até
# len(PAUSAS_DA_REDE) + 1 vezes. As pausas crescem: o acervo fica fora do ar por minutos, não segundos.
PAUSAS_DA_REDE = (15, 60, 180)
PAUSA_PADRAO = 2.0  # segundos entre páginas: cortesia com o servidor do acervo
MAX_BYTES_POR_PAGINA = 20 * 1024 * 1024
TAMANHO_DA_JANELA = "1244x620"  # o do visualizador num navegador comum
CADERNO_PADRAO = "PODER EXECUTIVO"
NOME_DA_CONFERENCIA = "conferencia.csv"

log = logging.getLogger("acervo_sdoe")


class ErroAcervo(Exception):
    """Resposta inesperada do acervo."""


class ErroDeRede(ErroAcervo):
    """O acervo não respondeu (conexão caiu ou passou do tempo) em nenhuma das tentativas."""


class SiteForaDoAr(ErroDeRede):
    """O servidor do acervo respondeu com erro 5xx (503 Service Unavailable, por exemplo) em todas
    as tentativas: o site está fora do ar, e insistir nos outros meses não adianta."""


class PossivelBloqueio(ErroAcervo):
    """O acervo recusou o pedido (HTTP 403) ou pediu para ir mais devagar (HTTP 429): pode ser
    bloqueio do nosso endereço por excesso de pedidos. Não se tenta de novo, e o lote para a
    rodada (insistir só piora)."""


# Respostas que indicam recusa do nosso endereço, e não falha do site.
CODIGOS_DE_BLOQUEIO = (403, 429)


class _ErroDoServidor(ErroAcervo):
    """Uma resposta 5xx (vale tentar de novo); `espera`: o Retry-After dela, em segundos, se veio."""

    def __init__(self, mensagem: str, espera: float | None = None) -> None:
        super().__init__(mensagem)
        self.espera = espera


ESPERA_MAXIMA = 600  # segundos: o Retry-After do site, acima disso, não é seguido


# ----------------------------------------------------------------------------
# Leitura das respostas do visualizador
# ----------------------------------------------------------------------------

_INPUT = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
_ATRIBUTO = re.compile(r'\b(name|value|type)="([^"]*)"', re.IGNORECASE)
_PASTA_DO_DIA = re.compile(r'<span class="rtIn">\s*Dia (\d{2})\s*</span>')
_PAGINA_ATUAL = re.compile(r'id="hPagFis" value="(\d+)"')
_TOTAL_DA_PASTA = re.compile(r'id="PagTotalLbl"[^>]*>\s*/\s*(\d+)\s*<')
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
    # Digitalizado fora de ordem: o caderno seguinte do dia começa numa página antes da dele (o
    # Poder Executivo de 26/07/2001 começa na 1755, depois do fim do mês, e o seguinte na 1346).
    # O fim (ultima é None) sai da posição dele na pasta do dia: Acervo.fim_pela_pasta.
    fora_de_ordem: bool = False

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
    # Cada linha da tabela é um caderno, na ordem da pasta do dia; a linha fora do formato entra
    # com o texto dela como nome (o alinhamento com as páginas não depende do formato). O caderno
    # termina antes do primeiro início maior que o dele entre os seguintes. Se o seguinte começa
    # numa página antes da dele, ele foi digitalizado fora de ordem (ver Caderno.fora_de_ordem).
    cadernos = []
    for i, (linha, m, inicio) in enumerate(zip(linhas, marcadores, inicios, strict=True)):
        seguintes = inicios[i + 1:]
        fora_de_ordem = bool(seguintes) and seguintes[0] <= inicio
        maiores = [p for p in seguintes if p > inicio]
        ultima = min(maiores) - 1 if maiores and not fora_de_ordem else None
        cadernos.append(Caderno(m["nome"].strip() if m else linha, m["edicao"].strip() if m else "", inicio,
                                ultima, fora_de_ordem))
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


def _retry_after(erro: urllib.error.HTTPError) -> float | None:
    """O Retry-After da resposta, em segundos (só a forma em segundos; a data é ignorada)."""
    valor = (erro.headers.get("Retry-After") if erro.headers else None) or ""
    return float(valor) if valor.strip().isdigit() else None


def _falha_passageira(erro: BaseException) -> bool:
    """Conexão que caiu, foi recusada ou passou do tempo (vale tentar de novo). Não é: o erro HTTP
    (a resposta veio) e o certificado recusado (tentar de novo não muda nada)."""
    if isinstance(erro, urllib.error.HTTPError):
        return False
    if isinstance(erro, urllib.error.URLError):
        motivo = erro.reason
        if isinstance(motivo, ssl.SSLCertVerificationError):
            return False
        return isinstance(motivo, (OSError, http.client.HTTPException))
    return isinstance(erro, (ConnectionError, TimeoutError, http.client.HTTPException))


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
        """O corpo da resposta (até MAX_BYTES_POR_PAGINA + 1 bytes). Conexão que cai ou passa do
        tempo, e erro 5xx do servidor (503 em 16 e 17/12/2026, o dia todo), são pedidos de novo
        depois de cada pausa de PAUSAS_DA_REDE (ou do Retry-After do site, até ESPERA_MAXIMA); sem
        resposta em todas, ErroDeRede; com 5xx em todas, SiteForaDoAr. Os pedidos do visualizador
        só leem (o POST também), então repetir é seguro."""
        for tentativa, pausa in enumerate((*PAUSAS_DA_REDE, None), start=1):
            try:
                return self._abrir_uma_vez(url, dados)
            except _ErroDoServidor as erro:
                if pausa is None:
                    raise SiteForaDoAr(f"{erro} (em {tentativa} tentativas)") from erro
                espera = max(pausa, min(erro.espera or 0, ESPERA_MAXIMA))
                log.warning("  o servidor do acervo deu erro (%s); tentando de novo em %d s", erro, espera)
                time.sleep(espera)
            except (OSError, http.client.HTTPException) as erro:  # HTTPException: a leitura do corpo
                if not _falha_passageira(erro):
                    raise
                if pausa is None:
                    raise ErroDeRede(f"o acervo não respondeu em {tentativa} tentativas ({erro}). O problema é "
                                     f"da conexão com o site (https://{HOST}), não do lote: tente mais tarde") from erro
                log.warning("  o acervo não respondeu (%s); tentando de novo em %d s", erro, pausa)
                time.sleep(pausa)
        raise AssertionError("inalcançável")

    def _abrir_uma_vez(self, url: str, dados: dict[str, str] | None = None) -> bytes:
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
            if erro.code in CODIGOS_DE_BLOQUEIO:
                espera = _retry_after(erro)
                raise PossivelBloqueio(
                    f"o acervo recusou o pedido (HTTP {erro.code}"
                    + (f", pediu {espera:.0f} s de espera" if espera else "")
                    + "): pode ser bloqueio por excesso de pedidos. Pare os downloads do acervo por "
                    "algumas horas antes de tentar de novo") from erro
            if erro.code < 500:
                raise
            raise _ErroDoServidor(_erro_do_servidor(erro), _retry_after(erro)) from erro

    def _texto(self, url: str, dados: dict[str, str] | None = None) -> str:
        return self._abrir(url, dados).decode("utf-8", errors="replace")

    def fim_pela_pasta(self, mes: str, dia: int, caderno: Caderno) -> Caderno:
        """O caderno digitalizado fora de ordem com o fim (ultima) achado pela posição na pasta do
        dia: a pasta lista as páginas dos cadernos na ordem dos marcadores, cada um em sequência
        (a de 26/07/2001: 1755 a 1766, o Poder Executivo, e depois 1346 a 1413). Só para o caderno
        que abre a pasta (o Poder Executivo, nos casos vistos); outro fica sem fim (None). Busca
        binária pela última posição que ainda segue a sequência dele: uns 7 pedidos."""
        url = self.url(mes, dia)
        pagina = self._texto(url)
        abre, total = _PAGINA_ATUAL.search(pagina), _TOTAL_DA_PASTA.search(pagina)
        if not abre or not total:
            raise ErroAcervo(f"a pasta do dia {dia:02d} de {mes} não diz a página aberta ou o total de páginas")
        if int(abre.group(1)) != caderno.primeira:
            return caderno
        campos = campos_do_formulario(pagina)

        def pagina_na_posicao(posicao: int) -> int:
            time.sleep(self.pausa)
            resposta = self._texto(url, {**campos, "ScriptManager1": "PagUpdatePanel|PagAtualTxt",
                                         "__EVENTTARGET": "PagAtualTxt", "__EVENTARGUMENT": "",
                                         "__ASYNCPOST": "true", "PagAtualTxt": str(posicao)})
            achada = _PAGINA_ATUAL.search(resposta)
            if not achada:
                raise ErroAcervo(f"a pasta do dia {dia:02d} de {mes} não disse a página da posição {posicao}")
            return int(achada.group(1))

        dentro, fora = 1, int(total.group(1)) + 1  # a posição 1 é a primeira dele; fora: já passou
        while fora - dentro > 1:
            meio = (dentro + fora) // 2
            if pagina_na_posicao(meio) == caderno.primeira + meio - 1:
                dentro = meio
            else:
                fora = meio
        return replace(caderno, ultima=caderno.primeira + dentro - 1)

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
            except ErroDeRede as erro:  # já tentou de novo, com pausas maiores
                raise type(erro)(f"página {pagina}: {erro}") from erro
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
    """O que se fez num mês do acervo (usado também pelo lote_historico). O download e o OCR
    preenchem o mesmo objeto; com erro no meio, ele fica com o que já foi feito."""

    dias: list[str] = field(default_factory=list)  # as datas baixadas, ou lidas da pasta ("1999/11/30")
    paginas: int = 0
    baixadas: int = 0
    decretos: dict[str, list[str]] = field(default_factory=dict)  # data -> números no OCR
    avisos: list[str] = field(default_factory=list)
    conferidos: int = 0  # CNPJs e CACEPEs que passam no dígito verificador como lidos
    corrigidos: int = 0  # ... que a releitura corrigiu
    a_revisar: int = 0  # números sem leitura segura, pés de decreto sob o carimbo e páginas sem OCR
    revisados: int = 0  # ... já conferidos na imagem (conferencia_manual.json)
    fora_da_dbf: int = 0  # ... de decretos cujo cabeçalho não cita programa da DBF (fora da conferência)
    decisoes: dict[str, dict[str, str]] = field(default_factory=dict)  # as de conferencia_manual.json
    conferencia: Path | None = None  # o conferencia.csv da pasta
    ocr_pendente: dict[str, str] = field(default_factory=dict)  # data -> por que o OCR do dia não terminou
    paginas_sem_ocr: int = 0  # páginas cujo OCR falhou duas vezes (no PDF sem texto, a revisar)

    @property
    def total_de_decretos(self) -> int:
        return sum(len(n) for n in self.decretos.values())

    def registrar_dia(self, data: str, texto: str, itens: list[acervo_ocr.ItemDeConferencia]) -> None:
        self.decretos[data] = decretos_no_texto(texto)
        self.conferidos += sum(i.situacao == acervo_ocr.CONFERE for i in itens)
        self.corrigidos += sum(i.situacao == acervo_ocr.CORRIGIDO for i in itens)
        self.a_revisar += sum(i.a_revisar for i in itens)
        self.revisados += sum(i.situacao == acervo_ocr.REVISADO for i in itens)
        self.fora_da_dbf += sum(i.situacao == acervo_ocr.FORA_DA_DBF for i in itens)
        self.paginas_sem_ocr += sum(i.tipo == acervo_ocr.PAGINA for i in itens)
        self.ocr_pendente.pop(data, None)


@dataclass(frozen=True)
class _Dia:
    data: str
    nome: str  # AAAAMMDD_PoderExecutivo
    paginas: list[Path]
    pasta: int | None = None  # o número da pasta do dia no acervo ("Dia 07"); None nas anotações antigas

    @property
    def numero_da_pasta(self) -> int:
        """A pasta do dia no acervo; nas anotações de antes de 16/12/2026, o dia da data."""
        return self.pasta if self.pasta is not None else int(self.data[-2:])


# ----------------------------------------------------------------------------
# Os dias baixados de um mês (o que liga o download ao OCR)
# ----------------------------------------------------------------------------
# Decisão de 14/12/2026: no lote, o download do mês não espera o OCR, e o OCR não precisa da rede.
# O download grava aqui cada dia com todas as páginas baixadas; o OCR lê só a pasta.

NOME_DOS_DIAS = "dias_do_acervo.json"
VERSAO_DOS_DIAS = 1


def dias_baixados(saida: Path) -> list[_Dia]:
    """Os dias que o download completou na pasta, em ordem; [] sem o arquivo (pasta de antes de
    14/12/2026, ou nada baixado). Arquivo ilegível: OSError."""
    arquivo = saida / NOME_DOS_DIAS
    if not arquivo.exists():
        return []
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        if dados.get("versao") != VERSAO_DOS_DIAS:
            raise ValueError(f"versão {dados.get('versao')!r}")
        return [_Dia(d["data"], d["nome"], [saida / d["nome"] / f"p{n:04d}.jpg"
                                            for n in range(d["primeira"], d["ultima"] + 1)], d.get("pasta"))
                for d in sorted(dados["dias"], key=lambda d: d["data"])]
    except (ValueError, KeyError, TypeError) as erro:
        raise OSError(f"{arquivo} ilegível ({erro}): apague-o e baixe o mês de novo (as páginas já baixadas "
                      "não são baixadas outra vez)") from erro


def _anotar_dia_baixado(saida: Path, dia: _Dia) -> None:
    arquivo = saida / NOME_DOS_DIAS
    try:
        anteriores = json.loads(arquivo.read_text(encoding="utf-8")).get("dias", []) if arquivo.exists() else []
    except ValueError:
        anteriores = []
    paginas = [int(p.stem[1:]) for p in dia.paginas]
    novo = {"data": dia.data, "nome": dia.nome, "primeira": paginas[0], "ultima": paginas[-1]}
    if dia.pasta is not None:
        novo["pasta"] = dia.pasta
    dias = sorted([d for d in anteriores if d.get("data") != dia.data] + [novo], key=lambda d: d["data"])
    parcial = arquivo.with_name(arquivo.name + ".part")
    parcial.write_text(json.dumps({"versao": VERSAO_DOS_DIAS, "dias": dias}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    parcial.replace(arquivo)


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


def dias_sem_ocr(saida: Path) -> list[str]:
    """As datas baixadas na pasta cujo OCR ainda não está feito (falhou ou não rodou)."""
    return [dia.data for dia in dias_baixados(saida)
            if all(p.exists() for p in dia.paginas) and _ocr_reaproveitado(saida, dia) is None]


# ----------------------------------------------------------------------------
# Um mês: download (rede) e OCR (só a pasta)
# ----------------------------------------------------------------------------


def _com_o_fim_pelo_dia_seguinte(acervo: Acervo, mes: str, dia: int, caderno: Caderno) -> Caderno:
    """O último caderno do dia (o único, às vezes: 15/06/2001, 02/01/2003) termina na página
    antes da primeira do dia seguinte do mês. No último dia do mês, fica sem fim (None)."""
    seguintes = [d for d in acervo.dias(mes) if d > dia]
    if not seguintes:
        return caderno
    _, do_seguinte = acervo.cadernos(mes, seguintes[0])
    fim = min(c.primeira for c in do_seguinte) - 1
    return replace(caderno, ultima=fim) if fim >= caderno.primeira else caderno


def baixar_mes(
    acervo: Acervo,
    mes: str,
    saida: Path,
    *,
    dias: list[int] | None = None,
    caderno: str = CADERNO_PADRAO,
    registro: logging.Logger = log,
    resultado: ResultadoDoMes | None = None,
) -> ResultadoDoMes:
    """Baixa as páginas do `caderno` de cada dia do mês (ou só de `dias`) em `saida` e anota cada
    dia completo em NOME_DOS_DIAS. Página já baixada não é baixada de novo, e o dia já anotado como
    completo, com todas as páginas na pasta, nem é consultado no acervo (decisão de 16/12/2026: o
    mês que falhou volta na rodada seguinte, e cada consulta a mais é uma chance de a conexão cair,
    como em 1999-06 e 1999-07, que já estavam baixados). Não faz OCR. Levanta ErroAcervo/OSError;
    `resultado` (se passado) fica com o que foi feito até o erro."""
    resultado = resultado if resultado is not None else ResultadoDoMes()
    completos = _dias_completos(saida, Caderno(caderno.upper(), "", 0, None).nome_de_arquivo)
    for dia in dias or acervo.dias(mes):
        if dia in completos:
            _contar_dia(resultado, completos[dia])
            registro.info("%s: já baixado (%d páginas na pasta)", completos[dia].data, len(completos[dia].paginas))
            continue
        data, cadernos = acervo.cadernos(mes, dia)
        escolhido = caderno_pedido(cadernos, caderno)
        if escolhido is None:
            resultado.avisos.append(f"{data}: sem o caderno {caderno} (tem {', '.join(c.nome for c in cadernos)})")
            registro.warning("%s", resultado.avisos[-1])
            continue
        if escolhido.fora_de_ordem:
            escolhido = acervo.fim_pela_pasta(mes, dia, escolhido)
            if escolhido.ultima is None:
                resultado.avisos.append(f"{data}: {escolhido.nome} foi digitalizado fora de ordem no acervo (começa "
                                        f"na página {escolhido.primeira}) e não abre a pasta do dia; pulado, "
                                        "confira no site")
                registro.warning("%s", resultado.avisos[-1])
                continue
            registro.info("%s: %s fora de ordem no acervo; o fim veio da pasta do dia", data, escolhido.nome)
        elif escolhido.ultima is None:
            escolhido = _com_o_fim_pelo_dia_seguinte(acervo, mes, dia, escolhido)
        if escolhido.ultima is None:
            resultado.avisos.append(f"{data}: {escolhido.nome} é o último caderno do dia; o fim dele não "
                                    "aparece no acervo, pulado")
            registro.warning("%s", resultado.avisos[-1])
            continue
        if escolhido.ultima < escolhido.primeira:  # 22/12/2026: a lista vazia derrubou a rodada
            resultado.avisos.append(f"{data}: {escolhido.nome} com páginas {escolhido.primeira} a "
                                    f"{escolhido.ultima} no acervo; pulado, confira no site")
            registro.warning("%s", resultado.avisos[-1])
            continue
        nome = f"{data.replace('/', '')}_{escolhido.nome_de_arquivo}"
        pasta = saida / nome
        pasta.mkdir(parents=True, exist_ok=True)
        atual = _Dia(data, nome, [pasta / f"p{n:04d}.jpg" for n in range(escolhido.primeira, escolhido.ultima + 1)],
                     dia)
        faltam = [p for p in atual.paginas if not p.exists()]
        registro.info("%s: %s, páginas %d a %d (%d a baixar)", data, escolhido.nome, escolhido.primeira,
                      escolhido.ultima, len(faltam))
        for caminho in faltam:
            acervo.baixar_pagina(mes, dia, int(caminho.stem[1:]), caminho)
            resultado.baixadas += 1
            time.sleep(acervo.pausa)
        _anotar_dia_baixado(saida, atual)
        resultado.dias.append(data)
        resultado.paginas += len(atual.paginas)
    return resultado


def _dias_completos(saida: Path, caderno: str) -> dict[int, _Dia]:
    """Pasta do dia no acervo -> o dia do `caderno` (o nome de arquivo dele, "PoderExecutivo")
    anotado como completo em NOME_DOS_DIAS, com todas as páginas na pasta. Arquivo ilegível:
    nenhum (o download consulta o acervo e o refaz)."""
    try:
        anotados = dias_baixados(saida)
    except OSError:
        return {}
    return {d.numero_da_pasta: d for d in anotados
            if d.nome.endswith(f"_{caderno}") and d.paginas and all(p.exists() for p in d.paginas)}


def _terminar_dia(leitor, submeter: Callable[..., Future], saida: Path, dia: _Dia,
                  leituras: list[acervo_ocr.LeituraDaPagina],
                  sem_ocr: list[acervo_ocr.ItemDeConferencia]) -> tuple[str, list[acervo_ocr.ItemDeConferencia]]:
    """Faz a fase 2 nas páginas de decreto e grava o PDF, o .txt e a conferência (por último: é
    ela que marca o dia como feito). `sem_ocr`: as páginas cujo OCR falhou, a revisar. `submeter`:
    como o executor.submit, numa das vagas do OCR."""
    fase_2 = {i: submeter(leitor.fase_2, dia.paginas[i], linhas)
              for i, linhas in acervo_ocr.paginas_da_fase_2(leituras).items()}
    releituras = {i: futuro.result() for i, futuro in fase_2.items()}
    itens = sem_ocr + acervo_ocr.conferir_dia(dia.data, leituras, releituras)
    pdf, txt, conferencia = _arquivos_do_dia(saida, dia.nome)
    conferencia.unlink(missing_ok=True)
    texto = acervo_ocr.montar_pdf(leituras, pdf, txt)
    acervo_ocr.gravar_conferencia_do_dia(itens, conferencia)
    return texto, itens


def _registrar(resultado: ResultadoDoMes, dia: _Dia, texto: str, itens: list[acervo_ocr.ItemDeConferencia],
               registro: logging.Logger) -> None:
    itens = acervo_ocr.aplicar_escopo(itens, acervo_ocr.escopo_dos_decretos(texto))
    itens = acervo_ocr.aplicar_decisoes(itens, resultado.decisoes)
    resultado.registrar_dia(dia.data, texto, itens)
    contagem = {s: sum(i.situacao == s for i in itens) for s in (
        acervo_ocr.CONFERE, acervo_ocr.CORRIGIDO, acervo_ocr.REVISAR, acervo_ocr.REVISADO, acervo_ocr.FORA_DA_DBF)}
    extras = [f"{contagem[acervo_ocr.REVISADO]} já revisado(s)" if contagem[acervo_ocr.REVISADO] else "",
              f"{contagem[acervo_ocr.FORA_DA_DBF]} fora da DBF" if contagem[acervo_ocr.FORA_DA_DBF] else ""]
    extras = [e for e in extras if e]
    registro.info("  OCR de %s: %s.pdf; decretos no texto: %s; CNPJ/CACEPE: %d confere(m), %d corrigido(s); "
                  "a revisar: %d%s", dia.data, dia.nome, ", ".join(resultado.decretos[dia.data]) or "nenhum",
                  contagem[acervo_ocr.CONFERE], contagem[acervo_ocr.CORRIGIDO], contagem[acervo_ocr.REVISAR],
                  f" ({', '.join(extras)})" if extras else "")


def _pendente(resultado: ResultadoDoMes, dia: _Dia, motivo: str, registro: logging.Logger) -> None:
    resultado.ocr_pendente[dia.data] = motivo
    resultado.avisos.append(f"{dia.data}: OCR não terminou ({motivo}); refeito na próxima vez, sem baixar de novo")
    registro.warning("%s", resultado.avisos[-1])


def _pendente_pelo_prazo(resultado: ResultadoDoMes, dia: _Dia, prazo: datetime | None,
                         registro: logging.Logger) -> None:
    """O dia que não começou porque a rodada chegou ao limite de tempo: fica pendente, mas sem um
    aviso por dia. O mês ganha um aviso só (`_avisar_os_dias_do_prazo`). Antes, a rodada de
    18/12/2026 (9 meses do acervo) mandou 130 linhas iguais, uma por dia, na notificação."""
    resultado.ocr_pendente[dia.data] = motivo_do_prazo(prazo)
    registro.info("%s: OCR fica para a próxima vez (%s)", dia.data, motivo_do_prazo(prazo))


def _avisar_os_dias_do_prazo(resultado: ResultadoDoMes, prazo: datetime | None, registro: logging.Logger) -> None:
    """Um aviso por mês com os dias que ficaram sem OCR pelo limite de tempo da rodada."""
    if prazo is None:  # sem prazo (lote manual), nenhum dia fica pelo limite de tempo
        return
    dias = sorted(d for d, motivo in resultado.ocr_pendente.items() if motivo == motivo_do_prazo(prazo))
    if not dias:
        return
    quais = dias[0] if len(dias) == 1 else f"{dias[0]} a {dias[-1]}"
    resultado.avisos.append(f"{len(dias)} dia(s) sem OCR ({quais}): {motivo_do_prazo(prazo)}; refeitos na próxima "
                            "vez, sem baixar de novo")
    registro.warning("%s", resultado.avisos[-1])


def _contar_dia(resultado: ResultadoDoMes, dia: _Dia) -> None:
    """O dia lido da pasta (sem download nesta execução) entra nos dias e nas páginas do mês."""
    if dia.data not in resultado.dias:
        resultado.dias.append(dia.data)
        resultado.paginas += len(dia.paginas)


def fazer_ocr_do_mes(
    saida: Path,
    *,
    datas: list[str] | None = None,
    cfg_ocr=None,
    registro: logging.Logger = log,
    leitor=None,
    resultado: ResultadoDoMes | None = None,
    prazo: datetime | None = None,
) -> ResultadoDoMes:
    """O OCR dos dias baixados em `saida` (NOME_DOS_DIAS; ou só de `datas`), sem rede: o PDF
    pesquisável, o .txt e a conferência de cada dia e o conferencia.csv da pasta. O OCR de um dia
    já feito é reaproveitado. As páginas são lidas em paralelo (`processos_do_ocr`, de
    OCR_PROCESSOS); a que passa do tempo é lida de novo no fim, com acervo_ocr.TIMEOUT_DA_NOVA_TENTATIVA,
    e, falhando de novo, entra sem texto e vai para revisar. Outro erro (Tesseract, imagem, disco)
    deixa o dia em `resultado.ocr_pendente` e segue para o seguinte. `leitor`: o OCR (padrão: o
    Tesseract de `cfg_ocr`). `prazo`: depois dele, nenhum dia novo começa (o que está sendo lido
    termina) e os que faltam ficam em `resultado.ocr_pendente`, para a vez seguinte; é o que faz a
    rodada automática terminar sozinha, antes do limite do Agendador. Levanta OSError só com
    NOME_DOS_DIAS ilegível."""
    resultado = resultado if resultado is not None else ResultadoDoMes()
    try:
        resultado.decisoes = acervo_ocr.ler_decisoes(saida)
    except acervo_ocr.ErroDecisoes as erro:  # o OCR segue; o arquivo fica como está, para ser corrigido
        resultado.avisos.append(f"conferência humana não aplicada: {erro}")
        registro.warning("%s", resultado.avisos[-1])
    a_fazer: list[_Dia] = []
    for dia in dias_baixados(saida):
        if datas is not None and dia.data not in datas:
            continue
        _contar_dia(resultado, dia)
        if not all(p.exists() for p in dia.paginas):
            _pendente(resultado, dia, "faltam páginas na pasta: baixe o mês de novo", registro)
            continue
        feito = _ocr_reaproveitado(saida, dia)
        if feito is not None:
            _registrar(resultado, dia, *feito, registro)
        else:
            a_fazer.append(dia)
    if a_fazer and passou_do_prazo(prazo):
        for dia in a_fazer:
            _pendente_pelo_prazo(resultado, dia, prazo, registro)
        a_fazer = []
    if a_fazer:
        with ExitStack() as pilha:
            if leitor is None:
                if cfg_ocr is None:
                    from dbf_cepe.config import ConfiguracaoOcr

                    cfg_ocr = ConfiguracaoOcr()
                try:
                    leitor = pilha.enter_context(acervo_ocr.abrir_leitor(cfg_ocr))
                except acervo_ocr.ErroOcrDoAcervo as erro:
                    for dia in a_fazer:
                        _pendente(resultado, dia, str(erro), registro)
                    a_fazer = []
            if a_fazer:
                processos = processos_do_ocr(getattr(cfg_ocr, "processos", 0))
                registro.info("OCR de %d dia(s) em %s, %d página(s) por vez...", len(a_fazer), saida, processos)
                _ocr_dos_dias(leitor, pilha, saida, a_fazer, resultado, registro, prazo, processos)
    _avisar_os_dias_do_prazo(resultado, prazo, registro)
    if resultado.decretos:
        resultado.conferencia = saida / NOME_DA_CONFERENCIA
        csv_do_mes = acervo_ocr.gravar_csv_do_mes(saida, resultado.conferencia, resultado.decisoes)
        if csv_do_mes.copia is not None:
            resultado.avisos.append(
                f"o {resultado.conferencia.name} tinha sido editado à mão: guardado em {csv_do_mes.copia.name} antes de "
                "ser refeito. Passe o que estava nele para a conferência pelo terminal "
                "(python -m ferramentas.conferir_acervo), que não se perde quando o OCR roda de novo")
            registro.warning("%s", resultado.avisos[-1])
        registro.info("Conferência dos CNPJs e CACEPEs dos decretos: %s (%d item(ns) a revisar na pasta%s%s)%s",
                      resultado.conferencia, csv_do_mes.a_revisar,
                      f", {csv_do_mes.revisados} já revisado(s)" if csv_do_mes.revisados else "",
                      f", {csv_do_mes.fora_da_dbf} fora da DBF" if csv_do_mes.fora_da_dbf else "",
                      ": confira com python -m ferramentas.conferir_acervo" if csv_do_mes.a_revisar else "")
    return resultado


def passou_do_prazo(prazo: datetime | None) -> bool:
    return prazo is not None and datetime.now() >= prazo


def motivo_do_prazo(prazo: datetime | None) -> str:
    return f"a rodada chegou ao limite de tempo ({prazo:%d/%m %H:%M})"


def processos_do_ocr(pedido: int = 0) -> int:
    """Quantas páginas o OCR do acervo lê ao mesmo tempo: `pedido` (OCR_PROCESSOS no .env) ou,
    com 0, metade dos processadores lógicos (na maioria dos PCs, os núcleos de verdade: o
    Tesseract não ganha nada com o hyper-threading, e cada processo ocupa centenas de MB)."""
    return pedido if pedido > 0 else max(1, (os.cpu_count() or 2) // 2)


class _Vagas:
    """Quantos Tesseracts rodam ao mesmo tempo. O limite só diminui (`reduzir`): as chamadas em
    andamento terminam, e as seguintes esperam até caber no limite novo."""

    def __init__(self, maximo: int) -> None:
        self.maximo = max(1, maximo)
        self._em_uso = 0
        self._condicao = threading.Condition()

    @contextmanager
    def vaga(self) -> Iterator[None]:
        with self._condicao:
            self._condicao.wait_for(lambda: self._em_uso < self.maximo)
            self._em_uso += 1
        try:
            yield
        finally:
            with self._condicao:
                self._em_uso -= 1
                self._condicao.notify_all()

    def reduzir(self) -> bool:
        """Metade do limite (no mínimo 1); False se já era 1."""
        with self._condicao:
            if self.maximo <= 1:
                return False
            self.maximo //= 2
            return True


def _ocr_dos_dias(leitor, pilha: ExitStack, saida: Path, dias: list[_Dia], resultado: ResultadoDoMes,
                  registro: logging.Logger, prazo: datetime | None = None, processos: int = 1) -> None:
    """A fase 1 de um dia roda enquanto o anterior termina (fase 2 e arquivos), com até `processos`
    Tesseracts ao mesmo tempo. Os dias com página que passou do tempo ficam para o fim, quando ela é
    lida de novo com um limite maior; se mais de uma página de um dia passou do tempo, o limite de
    Tesseracts ao mesmo tempo cai pela metade (o PC não está dando conta de todos). Passado o
    `prazo`, nenhum dia novo começa: os que faltam ficam pendentes."""
    vagas = _Vagas(processos)
    executor = pilha.enter_context(ThreadPoolExecutor(vagas.maximo, "acervo_ocr"))

    def numa_vaga(funcao: Callable[..., Any], *argumentos: Any) -> Any:
        with vagas.vaga():
            return funcao(*argumentos)

    def submeter(funcao: Callable[..., Any], *argumentos: Any) -> Future:
        return executor.submit(numa_vaga, funcao, *argumentos)

    def comecar(dia: _Dia) -> list[Future]:
        return [submeter(leitor.fase_1, p, int(p.stem[1:])) for p in dia.paginas]

    adiados: list[tuple[_Dia, list[acervo_ocr.LeituraDaPagina | None], dict[int, BaseException]]] = []
    ate = len(dias)  # os dias a partir deste ficam para a vez seguinte (prazo)
    try:
        em_andamento = comecar(dias[0])
        for i, dia in enumerate(dias):
            if i >= ate:
                break
            if i + 1 < ate and passou_do_prazo(prazo):
                ate = i + 1
            fase_1, em_andamento = em_andamento, (comecar(dias[i + 1]) if i + 1 < ate else [])
            leituras: list[acervo_ocr.LeituraDaPagina | None] = []
            sem_tempo: dict[int, BaseException] = {}
            try:
                for j, futuro in enumerate(fase_1):
                    try:
                        leituras.append(futuro.result())
                    except acervo_ocr.TempoEsgotado as erro:
                        leituras.append(None)
                        sem_tempo[j] = erro
                if sem_tempo:
                    registro.info("%s: %d página(s) passaram do tempo do OCR; lidas de novo no fim",
                                  dia.data, len(sem_tempo))
                    if len(sem_tempo) > 1 and vagas.reduzir():
                        registro.info("  o PC não está dando conta de %d página(s) por vez: daqui em diante, %d",
                                      vagas.maximo * 2, vagas.maximo)
                    adiados.append((dia, leituras, sem_tempo))
                    continue
                _registrar(resultado, dia, *_terminar_dia(leitor, submeter, saida, dia, leituras, []), registro)
            except (acervo_ocr.ErroOcrDoAcervo, OSError) as erro:  # OSError: JPEG quebrado, disco
                _pendente(resultado, dia, str(erro), registro)
        for dia in dias[ate:]:
            _pendente_pelo_prazo(resultado, dia, prazo, registro)
        for dia, leituras, sem_tempo in adiados:
            if passou_do_prazo(prazo):
                _pendente_pelo_prazo(resultado, dia, prazo, registro)
                continue
            try:
                # Em paralelo, no limite atual (que já caiu, se o PC não dava conta).
                de_novo = {j: submeter(leitor.fase_1, dia.paginas[j], int(dia.paginas[j].stem[1:]),
                                       acervo_ocr.TIMEOUT_DA_NOVA_TENTATIVA) for j in sem_tempo}
                sem_ocr = []
                for j, futuro in de_novo.items():
                    pagina = int(dia.paginas[j].stem[1:])
                    try:
                        leituras[j] = futuro.result()
                    except acervo_ocr.TempoEsgotado as erro:
                        leituras[j] = acervo_ocr.pagina_sem_ocr(dia.paginas[j], pagina)
                        sem_ocr.append(acervo_ocr.item_da_pagina_sem_ocr(dia.data, pagina, erro))
                        resultado.avisos.append(f"{dia.data}: a página {pagina} ficou sem OCR (passou do tempo duas "
                                                "vezes); está no PDF sem texto, a revisar na imagem")
                        registro.warning("%s", resultado.avisos[-1])
                texto, itens = _terminar_dia(leitor, submeter, saida, dia, leituras, sem_ocr)
                _registrar(resultado, dia, texto, itens, registro)
            except (acervo_ocr.ErroOcrDoAcervo, OSError) as erro:  # OSError: JPEG quebrado, disco
                _pendente(resultado, dia, str(erro), registro)
        if adiados:  # um aviso por mês (antes, uma linha por dia enchia a notificação)
            paginas = sum(len(sem_tempo) for _, _, sem_tempo in adiados)
            resultado.avisos.append(
                f"{paginas} página(s) de {len(adiados)} dia(s) passaram do tempo do OCR e foram lidas de novo no fim; "
                f"o OCR terminou com {vagas.maximo} de {processos} página(s) por vez (OCR_PROCESSOS no .env)")
            registro.warning("%s", resultado.avisos[-1])
    except BaseException:
        executor.shutdown(wait=False, cancel_futures=True)
        raise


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
    """Baixa o mês (`baixar_mes`) e, com `ocr`, faz o OCR dos dias baixados depois
    (`fazer_ocr_do_mes`). Com erro no download, o OCR dos dias já completos roda antes de o erro
    subir (eles ficam prontos para a próxima vez)."""
    resultado = ResultadoDoMes()
    try:
        baixar_mes(acervo, mes, saida, dias=dias, caderno=caderno, registro=registro, resultado=resultado)
    except (ErroAcervo, OSError):
        if ocr and resultado.dias:
            registro.info("Fazendo o OCR dos dias já baixados antes de parar...")
            fazer_ocr_do_mes(saida, datas=list(resultado.dias), cfg_ocr=cfg_ocr, registro=registro, leitor=leitor,
                             resultado=resultado)
        raise
    if ocr and resultado.dias:
        fazer_ocr_do_mes(saida, datas=list(resultado.dias), cfg_ocr=cfg_ocr, registro=registro, leitor=leitor,
                         resultado=resultado)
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
