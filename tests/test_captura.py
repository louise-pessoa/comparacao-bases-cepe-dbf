"""Etapa 1 (captura): downloads de cadernos, sempre sem acesso à internet."""

from __future__ import annotations

import http.server
import json
import logging
import threading
import urllib.error
import urllib.request
from datetime import date, timedelta

import pymupdf
import pytest

from dbf_cepe import captura
from dbf_cepe.captura import (
    Caderno,
    ErroCaptura,
    StatusDownload,
    baixar_cadernos,
    criar_abridor,
    dias_do_periodo,
)
from dbf_cepe.config import Configuracao
from dbf_cepe.cli import capturar, main

DIA = date(2026, 6, 27)
URL_EXECUTIVO = (
    "https://cepebr-prod.s3.amazonaws.com/1/cadernos/2026/20260627/"
    "1-PoderExecutivo/PoderExecutivo(20260627).pdf"
)
URL_EXTRA = (
    "https://cepebr-prod.s3.amazonaws.com/1/cadernos/2026/20260627/"
    "1-PoderExecutivoExtra/PoderExecutivoExtra(20260627).pdf"
)
URL_LEGISLATIVO = (
    "https://cepebr-prod.s3.amazonaws.com/1/cadernos/2026/20260627/"
    "6-PoderLegislativo/PoderLegislativo(20260627).pdf"
)
URL_RESUMO = "https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/2026-06-27/2026-06-27.pdf"
URL_RESUMO_EXTRA = (
    "https://diariooficial.cepe.com.br/1/arquivos/resumoDiario/2026-06-27/2026-06-27E.pdf"
)
S3 = captura.FONTES["s3"]  # os testes abaixo usam o padrão histórico do S3, salvo indicação


def pdf_valido(paginas: int = 2) -> bytes:
    doc = pymupdf.open()
    for i in range(paginas):
        doc.new_page().insert_text((72, 72), f"página {i + 1}")
    conteudo = doc.tobytes()
    doc.close()
    return conteudo


class RespostaFalsa:
    """Imita a resposta do urllib: contexto com .status, .headers e .read(n)."""

    def __init__(self, corpo: bytes, *, status=200, tamanho_anunciado="auto", entregar=None):
        self.status = status
        anunciado = len(corpo) if tamanho_anunciado == "auto" else tamanho_anunciado
        self.headers = {} if anunciado is None else {"Content-Length": str(anunciado)}
        self._corpo = corpo if entregar is None else corpo[:entregar]  # truncamento

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n):
        bloco, self._corpo = self._corpo[:n], self._corpo[n:]
        return bloco


class ServidorFalso:
    """Abridor injetável: respostas (ou exceções) por URL, na ordem das chamadas."""

    def __init__(self, respostas: dict[str, list]):
        self.respostas = {url: list(itens) for url, itens in respostas.items()}
        self.chamadas: list[str] = []

    def __call__(self, url):
        self.chamadas.append(url)
        itens = self.respostas.get(url)
        if itens is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        item = itens.pop(0) if len(itens) > 1 else itens[0]
        if isinstance(item, Exception):
            raise item
        return item


def http_erro(url, codigo):
    return urllib.error.HTTPError(url, codigo, "erro", {}, None)


def baixar(pasta, servidor, dia=DIA, fim=None, **extras):
    opcoes = dict(abrir=servidor, esperar=lambda s: None, pausa=0, cadernos=S3)
    opcoes.update(extras)
    return baixar_cadernos(dia, fim or dia, pasta, **opcoes)


def status(resultados):
    return [r.status for r in resultados]


def arquivos(pasta):
    return sorted(p.name for p in pasta.iterdir())


# ----------------------------------------------------------------------------
# Endereços e nomes
# ----------------------------------------------------------------------------


def test_urls_dos_cadernos_seguem_o_padrao_do_s3():
    assert captura.PODER_EXECUTIVO.url(DIA) == URL_EXECUTIVO
    assert captura.PODER_EXECUTIVO_EXTRA.url(DIA) == URL_EXTRA
    assert captura.PODER_LEGISLATIVO.url(DIA) == URL_LEGISLATIVO


def test_nome_do_arquivo_vem_so_da_data_e_do_caderno():
    assert captura.PODER_EXECUTIVO.nome_arquivo(DIA) == "20260627_PoderExecutivo.pdf"
    assert (
        captura.PODER_EXECUTIVO_EXTRA.nome_arquivo(date(2026, 1, 5))
        == "20260105_PoderExecutivoExtra.pdf"
    )


def test_fonte_s3_inclui_executivo_extra_e_legislativo():
    assert [c.nome for c in S3] == [
        "PoderExecutivo",
        "PoderExecutivoExtra",
        "PoderLegislativo",
    ]


def test_urls_da_fonte_resumo_usam_a_data_com_hifens():
    assert captura.RESUMO_DIARIO.url(DIA) == URL_RESUMO
    assert captura.RESUMO_DIARIO_EXTRA.url(DIA) == URL_RESUMO_EXTRA
    assert captura.RESUMO_DIARIO.nome_arquivo(DIA) == "20260627_ResumoDiario.pdf"
    assert captura.RESUMO_DIARIO_EXTRA.nome_arquivo(DIA) == "20260627_ResumoDiarioExtra.pdf"


def test_fonte_padrao_e_o_resumo_e_as_duas_fontes_existem():
    assert captura.FONTE_PADRAO == "resumo"
    assert captura.CADERNOS_ATIVOS == captura.FONTES["resumo"]
    assert set(captura.FONTES) == {"resumo", "s3"}


def test_baixa_da_fonte_resumo_e_registra_no_manifesto(tmp_path):
    conteudo = pdf_valido()
    servidor = ServidorFalso({URL_RESUMO: [RespostaFalsa(conteudo)]})
    resultados = baixar(tmp_path / "cadernos", servidor, cadernos=captura.FONTES["resumo"])

    assert status(resultados) == [StatusDownload.BAIXADO, StatusDownload.SEM_EDICAO]
    assert (tmp_path / "cadernos" / "20260627_ResumoDiario.pdf").read_bytes() == conteudo
    assert servidor.chamadas == [URL_RESUMO, URL_RESUMO_EXTRA]
    registro = json.loads((tmp_path / "cadernos" / "manifesto.json").read_text("utf-8"))
    assert registro["arquivos"]["20260627_ResumoDiario.pdf"]["url"] == URL_RESUMO


def test_simulacao_padrao_usa_a_fonte_resumo(tmp_path):
    resultados = baixar_cadernos(DIA, DIA, tmp_path / "cadernos", simular=True)
    assert [r.detalhe for r in resultados] == [URL_RESUMO, URL_RESUMO_EXTRA]


# ----------------------------------------------------------------------------
# Download
# ----------------------------------------------------------------------------


def test_baixa_grava_o_arquivo_e_o_manifesto(tmp_path):
    conteudo = pdf_valido()
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(conteudo)]})
    resultados = baixar(tmp_path / "cadernos", servidor)

    assert status(resultados) == [StatusDownload.BAIXADO] + [StatusDownload.SEM_EDICAO] * 2
    salvo = tmp_path / "cadernos" / "20260627_PoderExecutivo.pdf"
    assert salvo.read_bytes() == conteudo
    assert resultados[0].caminho == salvo
    assert arquivos(tmp_path / "cadernos") == ["20260627_PoderExecutivo.pdf", "manifesto.json"]

    registro = json.loads((tmp_path / "cadernos" / "manifesto.json").read_text("utf-8"))
    entrada = registro["arquivos"]["20260627_PoderExecutivo.pdf"]
    assert entrada["bytes"] == len(conteudo)
    assert entrada["url"] == URL_EXECUTIVO
    assert len(entrada["sha256"]) == 64


def test_segunda_execucao_nao_baixa_de_novo(tmp_path):
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]}))

    segundo = ServidorFalso({})
    resultados = baixar(pasta, segundo)
    assert resultados[0].status is StatusDownload.JA_BAIXADO
    assert URL_EXECUTIVO not in segundo.chamadas  # só consultou o Extra, ainda ausente


def test_caderno_ja_baixado_continua_registrado_mesmo_se_o_arquivo_for_movido(tmp_path):
    # Quando o passo de separação mover/apagar o caderno, não pode rebaixá-lo.
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]}))
    (pasta / "20260627_PoderExecutivo.pdf").unlink()

    segundo = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]})
    resultados = baixar(pasta, segundo)
    assert resultados[0].status is StatusDownload.JA_BAIXADO
    assert URL_EXECUTIVO not in segundo.chamadas


def _marcar_apagado(pasta, nome: str) -> None:
    caminho = pasta / "manifesto.json"
    dados = json.loads(caminho.read_text("utf-8"))
    dados["arquivos"][nome]["apagado_em"] = "2026-12-01T10:00:00"
    caminho.write_text(json.dumps(dados), "utf-8")


def test_rebaixar_apagados_baixa_de_novo_o_que_a_limpeza_apagou(tmp_path):
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]}))
    (pasta / "20260627_PoderExecutivo.pdf").unlink()
    _marcar_apagado(pasta, "20260627_PoderExecutivo.pdf")
    # Sem a opção, continua "já baixado".
    assert baixar(pasta, ServidorFalso({}))[0].status is StatusDownload.JA_BAIXADO

    conteudo = pdf_valido()
    segundo = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(conteudo)]})
    resultados = baixar(pasta, segundo, rebaixar_apagados=True)
    assert resultados[0].status is StatusDownload.BAIXADO
    assert (pasta / "20260627_PoderExecutivo.pdf").read_bytes() == conteudo
    entrada = json.loads((pasta / "manifesto.json").read_text("utf-8"))["arquivos"]["20260627_PoderExecutivo.pdf"]
    assert "apagado_em" not in entrada  # a entrada é refeita pelo download


def test_rebaixar_apagados_nao_baixa_o_que_so_saiu_da_pasta_nem_o_que_voltou(tmp_path):
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]}))
    # Apagado na limpeza, mas o arquivo voltou à pasta: não baixa.
    _marcar_apagado(pasta, "20260627_PoderExecutivo.pdf")
    segundo = ServidorFalso({})
    assert baixar(pasta, segundo, rebaixar_apagados=True)[0].status is StatusDownload.JA_BAIXADO
    # Movido sem passar pela limpeza (sem "apagado_em"): também não.
    dados = json.loads((pasta / "manifesto.json").read_text("utf-8"))
    del dados["arquivos"]["20260627_PoderExecutivo.pdf"]["apagado_em"]
    (pasta / "manifesto.json").write_text(json.dumps(dados), "utf-8")
    (pasta / "20260627_PoderExecutivo.pdf").unlink()
    assert baixar(pasta, segundo, rebaixar_apagados=True)[0].status is StatusDownload.JA_BAIXADO
    assert URL_EXECUTIVO not in segundo.chamadas


@pytest.mark.parametrize("codigo", [403, 404])
def test_403_e_404_significam_sem_edicao(tmp_path, codigo):
    servidor = ServidorFalso(
        {
            url: [http_erro(url, codigo)]
            for url in (URL_EXECUTIVO, URL_EXTRA, URL_LEGISLATIVO)
        }
    )
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert status(resultados) == [StatusDownload.SEM_EDICAO] * 3
    assert arquivos(tmp_path / "cadernos") == []  # nem manifesto: nada foi baixado
    assert len(servidor.chamadas) == 3  # sem repetição


def test_sem_edicao_nao_e_registrada_e_sera_consultada_de_novo(tmp_path):
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({}))
    segundo = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]})
    assert baixar(pasta, segundo)[0].status is StatusDownload.BAIXADO


def test_download_truncado_e_repetido_e_depois_aceito(tmp_path):
    conteudo = pdf_valido()
    servidor = ServidorFalso(
        {URL_EXECUTIVO: [RespostaFalsa(conteudo, entregar=len(conteudo) // 2), RespostaFalsa(conteudo)]}
    )
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert resultados[0].status is StatusDownload.BAIXADO
    assert (tmp_path / "cadernos" / "20260627_PoderExecutivo.pdf").read_bytes() == conteudo
    assert servidor.chamadas.count(URL_EXECUTIVO) == 2


def test_download_sempre_truncado_falha_sem_deixar_arquivo(tmp_path):
    conteudo = pdf_valido()
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(conteudo, entregar=100)]})
    resultados = baixar(tmp_path / "cadernos", servidor, tentativas=3)

    assert resultados[0].status is StatusDownload.FALHA
    assert "incompleto" in resultados[0].detalhe
    assert servidor.chamadas.count(URL_EXECUTIVO) == 3
    assert arquivos(tmp_path / "cadernos") == []  # sem .part, sem final, sem manifesto


def test_resposta_sem_content_length_e_recusada(tmp_path):
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido(), tamanho_anunciado=None)]})
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert resultados[0].status is StatusDownload.FALHA
    assert "Content-Length" in resultados[0].detalhe
    assert servidor.chamadas.count(URL_EXECUTIVO) == 1
    assert arquivos(tmp_path / "cadernos") == []


def test_arquivo_maior_que_o_limite_e_recusado_sem_baixar(tmp_path):
    conteudo = pdf_valido()
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(conteudo)]})
    resultados = baixar(tmp_path / "cadernos", servidor, max_bytes=len(conteudo) - 1)
    assert resultados[0].status is StatusDownload.FALHA
    assert "limite" in resultados[0].detalhe
    assert arquivos(tmp_path / "cadernos") == []


def test_servidor_que_envia_mais_que_o_anunciado_e_cortado_no_limite(tmp_path):
    conteudo = pdf_valido()
    resposta = RespostaFalsa(conteudo + b"0" * 5000, tamanho_anunciado=len(conteudo))
    servidor = ServidorFalso({URL_EXECUTIVO: [resposta]})
    resultados = baixar(tmp_path / "cadernos", servidor, max_bytes=len(conteudo) + 10)
    assert resultados[0].status is StatusDownload.FALHA
    assert arquivos(tmp_path / "cadernos") == []


def test_html_no_lugar_do_pdf_e_recusado(tmp_path):
    html = b"<html><body>Access denied</body></html>"
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(html)]})
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert resultados[0].status is StatusDownload.FALHA
    assert "não é um PDF" in resultados[0].detalhe
    assert arquivos(tmp_path / "cadernos") == []


def test_pdf_com_cabecalho_mas_conteudo_quebrado_e_recusado(tmp_path):
    lixo = b"%PDF-1.7\n" + b"nada de pdf aqui\n" * 20
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(lixo)]})
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert resultados[0].status is StatusDownload.FALHA
    assert arquivos(tmp_path / "cadernos") == []


def test_erro_500_e_repetido_e_depois_aceito(tmp_path):
    servidor = ServidorFalso(
        {URL_EXECUTIVO: [http_erro(URL_EXECUTIVO, 503), RespostaFalsa(pdf_valido())]}
    )
    esperas: list[float] = []
    resultados = baixar(tmp_path / "cadernos", servidor, esperar=esperas.append)
    assert resultados[0].status is StatusDownload.BAIXADO
    assert captura.ESPERA_ENTRE_TENTATIVAS in esperas


def test_erro_500_persistente_falha_depois_das_tentativas(tmp_path):
    servidor = ServidorFalso({URL_EXECUTIVO: [http_erro(URL_EXECUTIVO, 500)]})
    resultados = baixar(tmp_path / "cadernos", servidor, tentativas=2)
    assert resultados[0].status is StatusDownload.FALHA
    assert servidor.chamadas.count(URL_EXECUTIVO) == 2


def test_outro_erro_4xx_nao_e_repetido(tmp_path):
    servidor = ServidorFalso({URL_EXECUTIVO: [http_erro(URL_EXECUTIVO, 429)]})
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert resultados[0].status is StatusDownload.FALHA
    assert servidor.chamadas.count(URL_EXECUTIVO) == 1


def test_sem_conexao_e_repetida_so_uma_vez_e_depois_reportada(tmp_path):
    servidor = ServidorFalso({URL_EXECUTIVO: [urllib.error.URLError(TimeoutError("sem rede"))]})
    resultados = baixar(tmp_path / "cadernos", servidor, tentativas=3)
    assert resultados[0].status is StatusDownload.SEM_CONEXAO
    assert "TimeoutError" in resultados[0].detalhe
    assert servidor.chamadas.count(URL_EXECUTIVO) == captura.TENTATIVAS_SEM_CONEXAO == 2


def test_queda_no_meio_do_download_e_falha_comum_e_repetida(tmp_path):
    servidor = ServidorFalso({URL_EXECUTIVO: [ConnectionResetError("caiu")]})
    resultados = baixar(tmp_path / "cadernos", servidor, tentativas=3)
    assert resultados[0].status is StatusDownload.FALHA
    assert servidor.chamadas.count(URL_EXECUTIVO) == 3


def test_desiste_do_periodo_apos_cadernos_seguidos_sem_conexao(tmp_path, caplog):
    sem_rede = urllib.error.URLError(TimeoutError("timed out"))
    servidor = ServidorFalso({})
    for dia in ("20260627", "20260628", "20260629"):
        for pasta in ("1-PoderExecutivo/PoderExecutivo", "1-PoderExecutivoExtra/PoderExecutivoExtra", "6-PoderLegislativo/PoderLegislativo"):
            url = f"https://cepebr-prod.s3.amazonaws.com/1/cadernos/2026/{dia}/{pasta}({dia}).pdf"
            servidor.respostas[url] = [sem_rede]
    with caplog.at_level(logging.ERROR, logger="pipeline"):
        resultados = baixar(tmp_path / "cadernos", servidor, dia=DIA, fim=date(2026, 6, 29))

    assert status(resultados) == [StatusDownload.SEM_CONEXAO] * captura.LIMITE_SEM_CONEXAO
    assert len(servidor.chamadas) == captura.LIMITE_SEM_CONEXAO * captura.TENTATIVAS_SEM_CONEXAO
    assert "restante do período foi cancelado" in caplog.text
    assert "HTTPS_PROXY" in caplog.text


def test_resposta_do_servidor_zera_a_contagem_de_falta_de_conexao(tmp_path):
    # 404 prova que há conexão: não deve acumular com os timeouts vizinhos.
    sem_rede = urllib.error.URLError(TimeoutError("timed out"))
    servidor = ServidorFalso(
        {
            URL_EXECUTIVO: [sem_rede],
            URL_EXTRA: [http_erro(URL_EXTRA, 404)],
            URL_LEGISLATIVO: [sem_rede],
        }
    )
    resultados = baixar(tmp_path / "cadernos", servidor)
    assert status(resultados) == [
        StatusDownload.SEM_CONEXAO,
        StatusDownload.SEM_EDICAO,
        StatusDownload.SEM_CONEXAO,
    ]


def test_ctrl_c_remove_o_arquivo_parcial_e_repassa_a_interrupcao(tmp_path):
    class RespostaInterrompida(RespostaFalsa):
        def read(self, n):
            raise KeyboardInterrupt

    pasta = tmp_path / "cadernos"
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaInterrompida(pdf_valido())]})
    with pytest.raises(KeyboardInterrupt):
        baixar(pasta, servidor)
    assert arquivos(pasta) == []  # sem .part


def test_falha_de_um_caderno_nao_interrompe_os_demais(tmp_path):
    servidor = ServidorFalso(
        {
            URL_EXECUTIVO: [http_erro(URL_EXECUTIVO, 500)],
            URL_EXTRA: [RespostaFalsa(pdf_valido())],
        }
    )
    resultados = baixar(tmp_path / "cadernos", servidor, tentativas=1)
    assert status(resultados) == [
        StatusDownload.FALHA,
        StatusDownload.BAIXADO,
        StatusDownload.SEM_EDICAO,
    ]


def test_pausa_entre_requisicoes_so_quando_ha_rede(tmp_path):
    pausas: list[float] = []
    servidor = ServidorFalso({})
    baixar_cadernos(
        DIA, date(2026, 6, 28), tmp_path / "cadernos",
        abrir=servidor, esperar=pausas.append, pausa=0.5, cadernos=S3,
    )
    assert len(servidor.chamadas) == 6
    assert pausas == [0.5] * 5  # entre as 6 requisições, não antes da primeira


# ----------------------------------------------------------------------------
# Simulação, período e segurança
# ----------------------------------------------------------------------------


def test_simulacao_nao_usa_rede_nem_cria_pasta(tmp_path):
    def proibido(url):
        raise AssertionError("simulação não pode acessar a rede")

    pasta = tmp_path / "cadernos"
    resultados = baixar_cadernos(DIA, DIA, pasta, simular=True, abrir=proibido, cadernos=S3)
    assert status(resultados) == [StatusDownload.SIMULADO] * 3
    assert resultados[0].detalhe == URL_EXECUTIVO
    assert not pasta.exists()


def test_simulacao_respeita_o_manifesto(tmp_path):
    pasta = tmp_path / "cadernos"
    baixar(pasta, ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]}))
    resultados = baixar_cadernos(DIA, DIA, pasta, simular=True, cadernos=S3)
    assert status(resultados) == [StatusDownload.JA_BAIXADO] + [StatusDownload.SIMULADO] * 2


def test_periodo_percorre_todos_os_dias_inclusive_o_ultimo():
    assert dias_do_periodo(date(2026, 6, 29), date(2026, 7, 2)) == [
        date(2026, 6, 29), date(2026, 6, 30), date(2026, 7, 1), date(2026, 7, 2),
    ]


def test_periodo_invertido_e_recusado():
    with pytest.raises(ErroCaptura, match="invertido"):
        dias_do_periodo(date(2026, 7, 2), date(2026, 7, 1))


def test_periodo_longo_demais_e_recusado():
    with pytest.raises(ErroCaptura, match="excede"):
        dias_do_periodo(date(2025, 1, 1), date(2026, 6, 1))
    assert len(dias_do_periodo(date(2026, 1, 1), date(2026, 12, 31))) == 365


@pytest.mark.parametrize(
    "url",
    [
        "http://cepebr-prod.s3.amazonaws.com/x.pdf",  # sem https
        "https://outro-site.example.com/x.pdf",  # host fora da lista
        "https://diariooficial.cepe.com.br.evil.example/x.pdf",  # host parecido (resumo)
        "http://diariooficial.cepe.com.br/x.pdf",  # host permitido, mas sem https
        "https://cepebr-prod.s3.amazonaws.com.evil.example/x.pdf",  # host parecido
        "file:///etc/passwd",
    ],
)
def test_url_fora_da_lista_permitida_e_recusada(tmp_path, url):
    servidor = ServidorFalso({})
    caderno = Caderno("Qualquer", url)
    with pytest.raises(ErroCaptura):
        baixar_cadernos(DIA, DIA, tmp_path / "cadernos", cadernos=(caderno,), abrir=servidor)
    assert servidor.chamadas == []


def test_manifesto_ilegivel_e_guardado_e_recriado(tmp_path, caplog):
    pasta = tmp_path / "cadernos"
    pasta.mkdir()
    (pasta / "manifesto.json").write_text("{ isto não é json", encoding="utf-8")
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]})
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar(pasta, servidor)

    assert resultados[0].status is StatusDownload.BAIXADO
    assert (pasta / "manifesto.json.invalido").exists()
    assert "20260627_PoderExecutivo.pdf" in json.loads(
        (pasta / "manifesto.json").read_text("utf-8")
    )["arquivos"]
    assert "Manifesto ilegível" in caplog.text


def test_avisa_quando_nada_e_encontrado_em_varios_dias(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        baixar(tmp_path / "cadernos", ServidorFalso({}), dia=DIA, fim=date(2026, 6, 29))
    assert "Confira o padrão da URL" in caplog.text


def test_nao_avisa_quando_ha_ao_menos_um_caderno(tmp_path, caplog):
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]})
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        baixar(tmp_path / "cadernos", servidor, dia=DIA, fim=date(2026, 6, 29))
    assert "Confira o padrão da URL" not in caplog.text


# ----------------------------------------------------------------------------
# Abridor real (urllib), contra um servidor HTTP local
# ----------------------------------------------------------------------------


@pytest.fixture
def servidor_http():
    conteudo = pdf_valido()

    class Manipulador(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/ok.pdf":
                self.send_response(200)
                self.send_header("Content-Length", str(len(conteudo)))
                self.end_headers()
                self.wfile.write(conteudo)
            elif self.path == "/redireciona":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/destino")
                self.end_headers()
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, *args):
            pass

    servidor = http.server.HTTPServer(("127.0.0.1", 0), Manipulador)
    fio = threading.Thread(target=servidor.serve_forever, daemon=True)
    fio.start()
    yield f"http://127.0.0.1:{servidor.server_port}", conteudo
    servidor.shutdown()
    servidor.server_close()


def test_abridor_real_le_status_cabecalho_e_corpo(servidor_http):
    base, conteudo = servidor_http
    with criar_abridor(timeout=5)(base + "/ok.pdf") as resposta:
        assert resposta.status == 200
        assert int(resposta.headers["Content-Length"]) == len(conteudo)
        assert resposta.read(10_000_000) == conteudo


def test_abridor_real_levanta_httperror_no_404(servidor_http):
    base, _ = servidor_http
    with pytest.raises(urllib.error.HTTPError) as erro:
        criar_abridor(timeout=5)(base + "/nao_existe")
    assert erro.value.code == 404


def test_abridor_real_recusa_redirecionamento(servidor_http):
    base, _ = servidor_http
    with pytest.raises(urllib.error.HTTPError) as erro:
        criar_abridor(timeout=5)(base + "/redireciona")
    assert erro.value.code == 302
    assert "recusado" in str(erro.value.reason)


# ----------------------------------------------------------------------------
# Integração com main.py
# ----------------------------------------------------------------------------


@pytest.fixture
def cfg(tmp_path):
    return Configuracao(
        pasta_temp=tmp_path / "pendentes",
        pasta_cadernos=tmp_path / "cadernos",
        pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "leitura tesseract",
        pasta_normalizados=tmp_path / "normalizados",
        pasta_logs=tmp_path / "logs",
        pasta_dbf=None,
    )


def test_capturar_em_simulacao_conta_o_que_seria_baixado(cfg):
    resumo = capturar(cfg, DIA, date(2026, 6, 28), simular=True, fonte="s3")
    assert resumo == {StatusDownload.SIMULADO: 6}
    assert not cfg.pasta_cadernos.exists()


def test_capturar_nao_mexe_nas_pastas_do_lote(cfg, monkeypatch):
    servidor = ServidorFalso({URL_EXECUTIVO: [RespostaFalsa(pdf_valido())]})
    monkeypatch.setattr(captura, "criar_abridor", lambda *a, **k: servidor)
    monkeypatch.setattr(captura.time, "sleep", lambda s: None)
    resumo = capturar(cfg, DIA, DIA, fonte="s3")
    assert resumo[StatusDownload.BAIXADO] == 1
    assert not cfg.pasta_temp.exists() and not cfg.pasta_erros.exists()


def test_cli_baixar_exige_de(capsys):
    with pytest.raises(SystemExit) as saida:
        main(["--baixar"])
    assert saida.value.code == 2
    assert "--de" in capsys.readouterr().err


def test_cli_de_sem_baixar_e_recusado(capsys):
    with pytest.raises(SystemExit) as saida:
        main(["--de", "2026-06-27"])
    assert saida.value.code == 2


def test_cli_fonte_desconhecida_e_recusada(capsys):
    with pytest.raises(SystemExit) as saida:
        main(["--baixar", "--de", "2026-06-27", "--fonte", "outra"])
    assert saida.value.code == 2


def test_cli_fonte_e_repassada_ao_download(cfg, monkeypatch):
    from dbf_cepe import cli as modulo_main
    recebido = {}

    def falso_baixar(inicio, fim, pasta, **kwargs):
        recebido.update(kwargs)
        return []

    monkeypatch.setattr(modulo_main, "carregar_configuracao", lambda: cfg)
    monkeypatch.setattr(captura, "baixar_cadernos", falso_baixar)
    assert main(["--baixar", "--de", "2026-06-27", "--fonte", "s3"]) == 0
    assert recebido["cadernos"] == captura.FONTES["s3"]
    assert main(["--baixar", "--de", "2026-06-27", "--ate", "2026-06-28"]) == 0  # sem --fonte: pela data
    assert recebido["cadernos"] == captura.FONTES["resumo"]


def test_cli_data_invalida_e_recusada(capsys):
    with pytest.raises(SystemExit) as saida:
        main(["--baixar", "--de", "27/06/2026"])
    assert saida.value.code == 2
    assert "AAAA-MM-DD" in capsys.readouterr().err


def test_cli_periodo_invertido_sai_com_erro_2(cfg, monkeypatch, capsys):
    from dbf_cepe import cli as modulo_main
    monkeypatch.setattr(modulo_main, "carregar_configuracao", lambda: cfg)
    assert main(["--baixar", "--de", "2026-07-02", "--ate", "2026-07-01", "--simular"]) == 2
    assert "invertido" in capsys.readouterr().err


def test_remover_tenta_de_novo_apos_coleta_quando_o_windows_segura_o_arquivo(
    tmp_path, monkeypatch
):
    parcial = tmp_path / "x.pdf.part"
    parcial.write_bytes(b"x")
    original = type(parcial).unlink
    chamadas = []

    def unlink_com_trava(self, missing_ok=False):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise PermissionError(32, "O arquivo já está sendo usado por outro processo")
        return original(self, missing_ok=missing_ok)

    monkeypatch.setattr(type(parcial), "unlink", unlink_com_trava)
    captura._remover(parcial)
    assert not parcial.exists() and len(chamadas) == 2


def test_remover_nao_levanta_erro_se_o_arquivo_continua_preso(tmp_path, monkeypatch, caplog):
    parcial = tmp_path / "x.pdf.part"
    parcial.write_bytes(b"x")

    def sempre_preso(self, missing_ok=False):
        raise PermissionError(32, "preso")

    monkeypatch.setattr(type(parcial), "unlink", sempre_preso)
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        captura._remover(parcial)  # não pode levantar
    assert "não foi possível apagar" in caplog.text


def test_cli_sai_com_codigo_1_quando_ha_falta_de_conexao(cfg, monkeypatch):
    from dbf_cepe import cli as modulo_main
    sem_rede = urllib.error.URLError(TimeoutError("timed out"))

    def abridor_sem_rede(url):
        raise sem_rede

    monkeypatch.setattr(modulo_main, "carregar_configuracao", lambda: cfg)
    monkeypatch.setattr(captura, "criar_abridor", lambda *a, **k: abridor_sem_rede)
    monkeypatch.setattr(captura.time, "sleep", lambda s: None)
    assert main(["--baixar", "--de", "2026-06-27", "--ate", "2026-06-27"]) == 1


def test_cli_ctrl_c_sai_com_codigo_130_sem_traceback(cfg, monkeypatch, capsys):
    from dbf_cepe import cli as modulo_main
    def interrompe(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(modulo_main, "carregar_configuracao", lambda: cfg)
    monkeypatch.setattr(captura, "baixar_cadernos", interrompe)
    assert main(["--baixar", "--de", "2026-06-27"]) == 130
    assert "Interrompido" in capsys.readouterr().err


# ----------------------------------------------------------------------------
# Proxy
# ----------------------------------------------------------------------------


def test_abridor_com_proxy_envia_o_pedido_ao_proxy(monkeypatch):
    # O "proxy" é um servidor local que recebe o pedido com a URL completa
    # (como um proxy HTTP de verdade) e devolve um PDF.
    conteudo = pdf_valido()
    recebidos: list[str] = []

    class FalsoProxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            recebidos.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(conteudo)))
            self.end_headers()
            self.wfile.write(conteudo)

        def log_message(self, *args):
            pass

    servidor = http.server.HTTPServer(("127.0.0.1", 0), FalsoProxy)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    for variavel in ("NO_PROXY", "no_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(variavel, raising=False)
    try:
        abridor = criar_abridor(timeout=5, proxy=f"http://127.0.0.1:{servidor.server_port}")
        with abridor("http://destino.invalid/arquivo.pdf") as resposta:
            assert resposta.read(10_000_000) == conteudo
    finally:
        servidor.shutdown()
        servidor.server_close()
    assert recebidos == ["http://destino.invalid/arquivo.pdf"]


def test_capturar_repassa_o_proxy_da_configuracao(cfg, monkeypatch):
    recebido = {}

    def falso_criar_abridor(*args, **kwargs):
        recebido.update(kwargs)
        return ServidorFalso({})

    monkeypatch.setattr(captura, "criar_abridor", falso_criar_abridor)
    monkeypatch.setattr(captura.time, "sleep", lambda s: None)
    com_proxy = Configuracao(**{**cfg.__dict__, "proxy_https": "http://127.0.0.1:9000"})
    capturar(com_proxy, DIA, DIA)
    assert recebido["proxy"] == "http://127.0.0.1:9000"
    assert recebido["ssl_estrito"] is True


def test_contexto_ssl_estrito_por_padrao_e_flexivel_so_se_pedido():
    import ssl

    estrito = captura._contexto_ssl(True)
    flexivel = captura._contexto_ssl(False)
    # A verificação do certificado e do nome do servidor nunca é desligada.
    for contexto in (estrito, flexivel):
        assert contexto.verify_mode is ssl.CERT_REQUIRED
        assert contexto.check_hostname is True
    assert not flexivel.verify_flags & ssl.VERIFY_X509_STRICT
    assert estrito.verify_flags == ssl.create_default_context().verify_flags


def test_opener_usa_o_contexto_ssl_pedido():
    import ssl

    opener = captura._criar_opener(None, ssl_estrito=False)
    manipulador = next(
        h for h in opener.handlers if isinstance(h, urllib.request.HTTPSHandler)
    )
    assert not manipulador._context.verify_flags & ssl.VERIFY_X509_STRICT


def test_capturar_repassa_ssl_estrito_desligado(cfg, monkeypatch):
    recebido = {}

    def falso_criar_abridor(*args, **kwargs):
        recebido.update(kwargs)
        return ServidorFalso({})

    monkeypatch.setattr(captura, "criar_abridor", falso_criar_abridor)
    monkeypatch.setattr(captura.time, "sleep", lambda s: None)
    capturar(Configuracao(**{**cfg.__dict__, "ssl_estrito": False}), DIA, DIA)
    assert recebido["ssl_estrito"] is False
"""Proteja os limites de rede, integridade de PDF e manifesto da etapa 1."""


def test_manifesto_preso_por_outro_programa_e_gravado_na_nova_tentativa(tmp_path, monkeypatch):
    # No Windows, o antivírus segura o manifesto recém-gravado e o os.replace dá WinError 5.
    pasta = tmp_path / "cadernos"
    pasta.mkdir()
    original = captura.os.replace
    falhas = iter([True, True])

    def replace_preso(origem, destino):
        if next(falhas, False):
            raise PermissionError(13, "Acesso negado")
        original(origem, destino)

    monkeypatch.setattr(captura.os, "replace", replace_preso)
    monkeypatch.setattr(captura.time, "sleep", lambda _: None)
    captura.gravar_manifesto(pasta, {"a.pdf": {"sha256": "x"}})
    assert json.loads((pasta / "manifesto.json").read_text("utf-8"))["arquivos"] == {"a.pdf": {"sha256": "x"}}
    assert not (pasta / "manifesto.json.tmp").exists()


def test_manifesto_preso_o_tempo_todo_levanta_o_erro(tmp_path, monkeypatch):
    def sempre_preso(origem, destino):
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(captura.os, "replace", sempre_preso)
    monkeypatch.setattr(captura.time, "sleep", lambda _: None)
    with pytest.raises(PermissionError):
        captura.gravar_manifesto(tmp_path, {})


# A fonte sai da data (decisão de 10/12/2026).
@pytest.mark.parametrize(("dia", "fonte"), [
    (date(2003, 12, 31), None), (date(2004, 1, 1), "s3"), (date(2026, 5, 31), "s3"), (date(2026, 6, 1), "resumo"),
])
def test_fonte_do_dia(dia, fonte):
    assert captura.fonte_do_dia(dia) == fonte


def test_trechos_por_fonte():
    assert captura.trechos_por_fonte(date(2003, 12, 30), date(2026, 6, 2)) == [
        (None, date(2003, 12, 30), date(2003, 12, 31)),
        ("s3", date(2004, 1, 1), date(2026, 5, 31)),
        ("resumo", date(2026, 6, 1), date(2026, 6, 2)),
    ]
    assert captura.trechos_por_fonte(date(2020, 3, 1), date(2020, 3, 31)) == [("s3", date(2020, 3, 1), date(2020, 3, 31))]
    with pytest.raises(captura.ErroCaptura):
        captura.trechos_por_fonte(date(2020, 3, 2), date(2020, 3, 1))


def test_cli_baixar_escolhe_a_fonte_pela_data(cfg, monkeypatch, capsys):
    from dbf_cepe import cli as modulo_main
    chamadas = []

    def falso_baixar(inicio, fim, pasta, **kwargs):
        chamadas.append((inicio, fim, kwargs["cadernos"]))
        return []

    monkeypatch.setattr(modulo_main, "carregar_configuracao", lambda: cfg)
    monkeypatch.setattr(captura, "baixar_cadernos", falso_baixar)
    assert main(["--baixar", "--de", "2026-05-30", "--ate", "2026-06-01"]) == 0
    assert chamadas == [
        (date(2026, 5, 30), date(2026, 5, 31), captura.FONTES["s3"]),
        (date(2026, 6, 1), date(2026, 6, 1), captura.FONTES["resumo"]),
    ]
    chamadas.clear()
    # Antes de 2004: aviso (o acervo é pelo lote_historico) e o resto baixa normalmente.
    assert main(["--baixar", "--de", "2003-12-30", "--ate", "2004-01-02"]) == 0
    assert chamadas == [(date(2004, 1, 1), date(2004, 1, 2), captura.FONTES["s3"])]
    assert "ferramentas.lote_historico --de 2003-12 --ate 2003-12" in capsys.readouterr().out
    # Só antes de 2004: nada a baixar, sai com 1.
    chamadas.clear()
    assert main(["--baixar", "--de", "1999-11-01", "--ate", "1999-11-30"]) == 1
    assert chamadas == []


# ----------------------------------------------------------------------------
# Aviso de possível bloqueio: dias com edição (terça a sábado) que só dão 403
# ----------------------------------------------------------------------------

TERCA = date(2026, 6, 2)


def servidor_por_dia(respostas_403: set[date], respostas_404: frozenset[date] = frozenset()):
    """Abridor que responde 403/404 nos dias indicados e um PDF válido nos demais."""
    conteudo = pdf_valido()

    def abrir(url):
        dia = next(
            d for d in (date.fromordinal(n) for n in range(TERCA.toordinal() - 7, TERCA.toordinal() + 60))
            if f"({d:%Y%m%d})" in url
        )
        if dia in respostas_403:
            raise http_erro(url, 403)
        if dia in respostas_404:
            raise http_erro(url, 404)
        return RespostaFalsa(conteudo)

    return abrir


def baixar_periodo(tmp_path, abrir, inicio, fim):
    return baixar_cadernos(
        inicio, fim, tmp_path / "cadernos", abrir=abrir, esperar=lambda s: None, pausa=0,
        cadernos=(captura.PODER_EXECUTIVO,),
    )


def test_tres_dias_com_edicao_seguidos_so_com_403_avisam_bloqueio(tmp_path, caplog):
    bloqueados = {TERCA + timedelta(days=i) for i in range(2, 5)}  # quinta a sábado, o fim do período
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        baixar_periodo(tmp_path, servidor_por_dia(bloqueados), TERCA, TERCA + timedelta(days=4))
    assert "3 dias com edição seguidos (até 2026-06-06) responderam só 403" in caplog.text
    assert "POSSÍVEL BLOQUEIO: 3 de 5 dias com edição" in caplog.text
    assert "04/06/2026, 05/06/2026, 06/06/2026" in caplog.text


def test_lacuna_do_s3_seguida_de_dia_encontrado_nao_e_bloqueio(tmp_path, caplog):
    """Fevereiro de 2004: o S3 não tem 21 a 27/02 (Carnaval; 5 dias com edição), e 28/02 está lá.
    O download passa pela lacuna (com o limite de 8 do lote) e não há suspeita de bloqueio."""
    carnaval = {f"({date(2004, 2, 21) + timedelta(days=i):%Y%m%d})" for i in range(7)}
    conteudo = pdf_valido()

    def abrir(url):
        if any(d in url for d in carnaval):
            raise http_erro(url, 403)
        return RespostaFalsa(conteudo)

    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_cadernos(
            date(2004, 2, 1), date(2004, 2, 29), tmp_path / "cadernos", abrir=abrir,
            esperar=lambda s: None, pausa=0, cadernos=(captura.PODER_EXECUTIVO,), parar_apos_403_seguidos=8,
        )
    assert resultados[-1].dia == date(2004, 2, 29)  # não parou na lacuna
    assert captura.lacunas(resultados) == [date(2004, 2, 21)] + [date(2004, 2, d) for d in range(24, 28)]
    assert captura.suspeita_de_bloqueio(resultados) == ""
    assert "POSSÍVEL BLOQUEIO" not in caplog.text


def test_feriado_de_dois_dias_com_403_nao_avisa(tmp_path, caplog):
    feriados = {TERCA, TERCA + timedelta(days=1)}
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        baixar_periodo(tmp_path, servidor_por_dia(feriados), TERCA, TERCA + timedelta(days=13))
    assert "403" not in caplog.text


def test_segunda_e_domingo_com_403_nao_contam(tmp_path, caplog):
    # Sem edição às segundas e domingos: 403 nesses dias é o normal.
    inicio = TERCA - timedelta(days=2)  # domingo
    dias = [inicio + timedelta(days=i) for i in range(28)]
    sem_edicao = {d for d in dias if d.weekday() in (0, 6)}
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_periodo(tmp_path, servidor_por_dia(sem_edicao), dias[0], dias[-1])
    assert captura.dias_com_edicao_so_403(resultados) == ([], 20, 0)
    assert "403" not in caplog.text


def test_404_nao_e_lido_como_bloqueio(tmp_path, caplog):
    ausentes = frozenset(TERCA + timedelta(days=i) for i in range(5))
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        baixar_periodo(tmp_path, servidor_por_dia(set(), ausentes), TERCA, TERCA + timedelta(days=11))
    assert "BLOQUEIO" not in caplog.text and "403" not in caplog.text


def test_403_intermitente_em_proporcao_alta_avisa(tmp_path, caplog):
    # Um dia sim, outro não: nunca 3 seguidos, mas metade dos dias com edição.
    dias = [TERCA + timedelta(days=i) for i in range(26)]
    com_edicao = [d for d in dias if d.weekday() in captura.DIAS_COM_EDICAO]
    bloqueados = set(com_edicao[::2])
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_periodo(tmp_path, servidor_por_dia(bloqueados), dias[0], dias[-1])
    so_403, consultados, maior = captura.dias_com_edicao_so_403(resultados)
    assert len(so_403) == len(bloqueados) >= captura.MINIMO_DIAS_403
    assert maior < captura.LIMITE_403_SEGUIDOS
    assert f"POSSÍVEL BLOQUEIO: {len(bloqueados)} de {consultados} dias com edição" in caplog.text
    assert "seguidos (até" not in caplog.text


def test_dia_com_algum_caderno_encontrado_nao_conta_como_403(tmp_path, caplog):
    # S3: Executivo encontrado e Extra/Legislativo 403 é um dia normal.
    def abrir(url):
        if "1-PoderExecutivo/" in url:
            return RespostaFalsa(pdf_valido())
        raise http_erro(url, 403)

    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_cadernos(
            TERCA, TERCA + timedelta(days=4), tmp_path / "cadernos", abrir=abrir,
            esperar=lambda s: None, pausa=0, cadernos=S3,
        )
    assert captura.dias_com_edicao_so_403(resultados)[0] == []
    assert "BLOQUEIO" not in caplog.text


def servidor_com_os_dias(existentes: set[date], bloqueado_a_partir_de: int | None = None):
    """Abridor que entrega o PDF só dos dias `existentes` (403 nos demais) e, a partir do pedido
    número `bloqueado_a_partir_de`, responde 403 a tudo (bloqueio de verdade). Guarda as URLs."""
    conteudo = pdf_valido()
    pedidos: list[str] = []

    def abrir(url):
        pedidos.append(url)
        bloqueado = bloqueado_a_partir_de is not None and len(pedidos) >= bloqueado_a_partir_de
        if bloqueado or not any(f"({d:%Y%m%d})" in url for d in existentes):
            raise http_erro(url, 403)
        return RespostaFalsa(conteudo)

    abrir.pedidos = pedidos
    return abrir


def test_lacuna_longa_do_s3_com_o_servidor_entregando_nao_para_o_download(tmp_path, caplog):
    """Abril de 2004: o S3 só tem 01/04 e 17/04 (e não tem 20/04 a 07/05). Com o limite de 8 do
    lote, o download pede 01/04 de novo, ele vem, e o mês vai até o fim sem suspeita de bloqueio."""
    abrir = servidor_com_os_dias({date(2004, 4, 1), date(2004, 4, 17)})
    with caplog.at_level(logging.INFO, logger="pipeline"):
        resultados = baixar_cadernos(
            date(2004, 4, 1), date(2004, 4, 30), tmp_path / "cadernos", abrir=abrir,
            esperar=lambda s: None, pausa=0, cadernos=(captura.PODER_EXECUTIVO,), parar_apos_403_seguidos=8,
        )
    assert resultados[-1].dia == date(2004, 4, 30)
    assert [r.dia for r in resultados if r.status is StatusDownload.BAIXADO] == [date(2004, 4, 1), date(2004, 4, 17)]
    assert captura.suspeita_de_bloqueio(resultados) == ""
    assert "POSSÍVEL BLOQUEIO" not in caplog.text and "foi cancelado" not in caplog.text
    assert "mas o servidor ainda entrega o caderno de 2004-04-01" in caplog.text
    assert "o servidor ainda entrega o caderno de 2004-04-17" in caplog.text
    provas = [u for u in abrir.pedidos if "(20040401)" in u or "(20040417)" in u]
    assert len(provas) == 4  # cada dia baixado e pedido de novo uma vez


def test_lacuna_no_fim_do_periodo_tambem_e_conferida(tmp_path, caplog):
    """4 dias com edição seguidos só com 403 no fim do mês (abaixo do limite de 8, sem dia
    encontrado depois): no fim, o último caderno entregue é pedido de novo, e não há suspeita."""
    abrir = servidor_com_os_dias({date(2004, 4, d) for d in (1, 2, 3, 6, 7, 8, 9, 10, 13, 14, 15, 16, 17, 20, 21, 22, 23, 24)})
    with caplog.at_level(logging.INFO, logger="pipeline"):
        resultados = baixar_cadernos(
            date(2004, 4, 1), date(2004, 4, 30), tmp_path / "cadernos", abrir=abrir,
            esperar=lambda s: None, pausa=0, cadernos=(captura.PODER_EXECUTIVO,), parar_apos_403_seguidos=8,
        )
    assert captura.dias_com_edicao_so_403(resultados)[0] == []
    assert captura.suspeita_de_bloqueio(resultados) == ""
    assert abrir.pedidos[-1].endswith("(20040424).pdf")
    assert "POSSÍVEL BLOQUEIO" not in caplog.text


def test_bloqueio_de_verdade_recusa_ate_o_caderno_ja_entregue(tmp_path, caplog):
    """Depois de 02 a 04/06 entregues, o servidor passa a recusar tudo: o caderno de 04/06, pedido
    de novo, também vem 403, e o download para por possível bloqueio."""
    entregues = {TERCA, TERCA + timedelta(days=1), TERCA + timedelta(days=2)}
    abrir = servidor_com_os_dias(entregues | {TERCA + timedelta(days=i) for i in range(3, 30)},
                                 bloqueado_a_partir_de=4)
    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_cadernos(
            TERCA, TERCA + timedelta(days=27), tmp_path / "cadernos", abrir=abrir,
            esperar=lambda s: None, pausa=0, cadernos=(captura.PODER_EXECUTIVO,), parar_apos_403_seguidos=5,
        )
    assert "foi cancelado por possível bloqueio do servidor" in caplog.text
    assert abrir.pedidos[-1].endswith("(20260604).pdf")  # a prova: o último caderno entregue
    assert captura.suspeita_de_bloqueio(resultados).startswith("5 de 8 dias")


def test_capturar_devolve_a_suspeita_de_bloqueio(cfg, monkeypatch):
    from dbf_cepe import cli as modulo_main
    dias = [TERCA + timedelta(days=i) for i in range(5)]
    resultados = [
        captura.ResultadoDownload(captura.PODER_EXECUTIVO, d, StatusDownload.SEM_EDICAO, detalhe="HTTP 403")
        for d in dias
    ]
    monkeypatch.setattr(captura, "baixar_cadernos", lambda *a, **k: resultados)
    resumo = modulo_main.capturar(cfg, dias[0], dias[-1])
    assert resumo[StatusDownload.SEM_EDICAO] == 5
    assert resumo.suspeita_de_bloqueio.startswith("5 de 5 dias com edição")

    monkeypatch.setattr(captura, "baixar_cadernos", lambda *a, **k: resultados[:2])
    assert modulo_main.capturar(cfg, dias[0], dias[-1]).suspeita_de_bloqueio == ""


def test_para_o_download_no_quinto_dia_com_edicao_seguido_so_com_403(tmp_path, caplog):
    # Terça 02/06 a sábado 06/06 bloqueados; segunda 08/06 não conta; terça 09/06 em diante
    # não deve nem ser consultada.
    bloqueados = {TERCA + timedelta(days=i) for i in range(30)}
    abrir = servidor_por_dia(bloqueados)
    consultas = []

    def contar(url):
        consultas.append(url)
        return abrir(url)

    with caplog.at_level(logging.WARNING, logger="pipeline"):
        resultados = baixar_cadernos(
            TERCA, TERCA + timedelta(days=27), tmp_path / "cadernos", abrir=contar,
            esperar=lambda s: None, pausa=0, cadernos=(captura.PODER_EXECUTIVO,),
            parar_apos_403_seguidos=5,
        )
    assert [r.dia for r in resultados] == [TERCA + timedelta(days=i) for i in range(5)]
    assert len(consultas) == 5
    assert "o restante do período (a partir de 2026-06-07) foi cancelado" in caplog.text
    assert captura.suspeita_de_bloqueio(resultados).startswith("5 de 5 dias")


def test_sem_o_limite_o_download_segue_mesmo_com_403(tmp_path):
    bloqueados = {TERCA + timedelta(days=i) for i in range(30)}
    resultados = baixar_periodo(tmp_path, servidor_por_dia(bloqueados), TERCA, TERCA + timedelta(days=13))
    assert len(resultados) == 14


def test_capturar_repassa_o_limite_de_403(cfg, monkeypatch):
    from dbf_cepe import cli as modulo_main
    recebido = {}

    def falso_baixar(inicio, fim, pasta, **kwargs):
        recebido.update(kwargs)
        return []

    monkeypatch.setattr(captura, "baixar_cadernos", falso_baixar)
    modulo_main.capturar(cfg, DIA, DIA, parar_apos_403_seguidos=5)
    assert recebido["parar_apos_403_seguidos"] == 5
    modulo_main.capturar(cfg, DIA, DIA)
    assert recebido["parar_apos_403_seguidos"] is None


# ---- ritmo dos pedidos (decisão de 30/12/2026: a rodada automática não pode parecer um ataque) ----


def test_pausa_com_variacao_sorteada_fica_entre_o_minimo_e_o_maximo(tmp_path):
    pausas: list[float] = []
    baixar_cadernos(
        DIA, date(2026, 6, 28), tmp_path / "cadernos",
        abrir=ServidorFalso({}), esperar=pausas.append, pausa=3.0, variacao_da_pausa=2.0, cadernos=S3,
    )
    assert len(pausas) == 5 and all(3.0 <= p <= 5.0 for p in pausas)
    assert len(set(pausas)) > 1  # sorteada: não é um intervalo fixo


def test_http_429_cancela_o_resto_do_periodo_e_conta_como_possivel_bloqueio(tmp_path):
    erro = urllib.error.HTTPError(URL_EXECUTIVO, 429, "Too Many Requests", {}, None)
    servidor = ServidorFalso({URL_EXECUTIVO: [erro]})
    resultados = baixar(tmp_path / "cadernos", servidor, fim=date(2026, 6, 28))
    assert len(servidor.chamadas) == 1  # nenhum pedido depois do 429, nem repetição
    assert resultados[0].status is StatusDownload.FALHA and resultados[0].detalhe.startswith("HTTP 429")
    assert "429" in captura.suspeita_de_bloqueio(resultados)


def test_retry_after_do_erro_5xx_e_seguido_ate_o_limite(tmp_path):
    def com_espera(segundos):
        return urllib.error.HTTPError(URL_EXECUTIVO, 503, "Service Unavailable", {"Retry-After": segundos}, None)

    for pedida, esperada in (("30", 30.0), ("9999", captura.ESPERA_MAXIMA_PEDIDA)):
        servidor = ServidorFalso({URL_EXECUTIVO: [com_espera(pedida), RespostaFalsa(pdf_valido())]})
        esperas: list[float] = []
        resultados = baixar(tmp_path / f"cadernos{pedida}", servidor, esperar=esperas.append)
        assert resultados[0].status is StatusDownload.BAIXADO and esperas[0] == esperada
