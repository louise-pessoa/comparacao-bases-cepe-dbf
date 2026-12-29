"""Etapa 2 da base nova: busca no acervo digitalizado os decretos citados. PDFs do dia sintéticos,
no formato do OCR do acervo (ferramentas/acervo_ocr.py, montar_pdf); nada vai para a rede."""

from __future__ import annotations

import csv
import hashlib
from datetime import date

import pymupdf
import pytest
from PIL import Image

import busca_no_acervo as busca
from dbf_cepe.config import Configuracao
from dbf_cepe.pipeline import citacoes
from dbf_cepe.pipeline.publicacao import Publicacao, ler_do_pdf
from dbf_cepe.pipeline.registro import GRAVADO, ORIGEM_ACERVO, Entrada, Registro
from ferramentas import acervo_ocr as ao

ALTURA, LARGURA = 2013, 1651
COLUNAS_X = (60, 860)  # duas colunas, em pixels da imagem

OUTRO = ["DECRETO Nº 21.950, DE 20 DE DEZEMBRO DE 1999.", "Dispõe sobre outra coisa qualquer do Estado.",
         "PALÁCIO DO CAMPO DAS PRINCESAS, em 20 de dezembro de 1999.", "JARBAS DE ANDRADE VASCONCELOS"]
ALVO_COLUNA_1 = ["DECRETO Nº 21.959, DE 27 DE DEZEMBRO DE 1999.", "Regulamenta a Lei nº 11.675, que dispõe sobre",
                 "o PRODEPE, e dá outras providências.", "Art. 1º Fica aprovado o regulamento."]
ALVO_COLUNA_2 = ["Art. 2º Este Decreto entra em vigor na data", "PALÁCIO DO CAMPO DAS PRINCESAS, em 27 de",
                 "dezembro de 1999.", "JARBAS DE ANDRADE VASCONCELOS", "Governador do Estado"]
SEGUINTE = ["DECRETO Nº 21.960, DE 27 DE DEZEMBRO DE 1999.", "Altera outro decreto de outro programa qualquer."]


def _palavras(coluna: int, linha: int, texto: str) -> list[ao.Palavra]:
    x, y, palavras = COLUNAS_X[coluna], 100 + 50 * linha, []
    for parte in texto.split():
        largura = 9 * len(parte)
        palavras.append(ao.Palavra(x, y, x + largura, y + 30, parte))
        x += largura + 12
    return palavras


def pagina(numero: int, jpeg, colunas: list[list[str]]) -> ao.LeituraDaPagina:
    palavras, linhas = [], []
    for c, textos in enumerate(colunas):
        for i, texto in enumerate(textos):
            palavras += _palavras(c, i, texto)
            linhas.append(texto)
    return ao.LeituraDaPagina(numero, "\n".join(linhas), (), ALTURA, LARGURA, jpeg, tuple(palavras))


def criar_dia(historico, dia: date, paginas: list[list[list[str]]]):
    pasta = historico / f"{dia:%Y}" / f"{dia:%Y-%m}"
    pasta.mkdir(parents=True, exist_ok=True)
    jpeg = pasta / "pagina.jpg"
    if not jpeg.exists():
        Image.new("L", (LARGURA, ALTURA), 235).save(jpeg, "JPEG")
    nome = f"{dia:%Y%m%d}_PoderExecutivo"
    leituras = [pagina(i, jpeg, colunas) for i, colunas in enumerate(paginas, start=1)]
    ao.montar_pdf(leituras, pasta / f"{nome}.pdf", pasta / f"{nome}.txt")
    return pasta / f"{nome}.pdf"


@pytest.fixture
def historico(tmp_path, monkeypatch):
    h = tmp_path / "historico"
    criar_dia(h, date(1999, 12, 28), [[OUTRO + ALVO_COLUNA_1, ALVO_COLUNA_2 + SEGUINTE]])
    # O acervo das pastas de teste não tem páginas baixadas sem OCR.
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [] if pasta.is_dir() else ["(mês não baixado)"])
    return h


def pedido(numero="21959", ano=1999, datas=(date(1999, 12, 27),), estimado="", na_base=False, especie="Decreto"):
    return busca.Pedido(especie, numero, ano, estimado, tuple(datas), na_base)


# ----------------------------------------------------------------------------
# O que procurar
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(("p", "meses"), [
    (pedido(), ["1999-12", "2000-01"]),
    (pedido(datas=(), ano=2001), [f"2001-{m:02d}" for m in range(1, 13)]),
    (pedido(datas=(), ano=None, estimado="2002 a ?"), [f"{a}-{m:02d}" for a in (2002, 2003) for m in range(1, 13)]),
    (pedido(datas=(), ano=None, estimado="1999 ou 2009"), [f"1999-{m:02d}" for m in range(1, 13)]),
    (pedido(datas=(date(2003, 12, 30),)), ["2003-12"]),  # o acervo acaba em 12/2003
])
def test_meses_a_procurar(p, meses):
    assert busca.meses_a_procurar(p) == meses


def test_ler_pedidos_do_csv_da_etapa_1(tmp_path):
    caminho = tmp_path / "citacoes.csv"
    ato = citacoes.AtoCitado("Decreto", "21959", 1999, citacoes=[citacoes.Citacao(
        "Decreto", "21959", 1999, "27/12/1999", "", "citação", "Decreto 26500.pdf", citacoes.BASE_NOVA, "...")])
    estimado = citacoes.AtoCitado("Decreto", "22100", None, "1999 a 2001", citacoes=[citacoes.Citacao(
        "Decreto", "22100", None, "", "", "citação", "Decreto 26500.pdf", citacoes.BASE_NOVA, "...")])
    citacoes.gravar_csv([ato, estimado], caminho)
    assert busca.ler_pedidos(caminho) == [pedido(), pedido("22100", None, (), "1999 a 2001")]


def test_csv_que_nao_e_o_das_citacoes(tmp_path):
    caminho = tmp_path / "outro.csv"
    caminho.write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(busca.ErroDeUso, match="não é o CSV das citações"):
        busca.ler_pedidos(caminho)


# ----------------------------------------------------------------------------
# Títulos e recorte
# ----------------------------------------------------------------------------


def test_titulos_do_dia(historico):
    (pdf,) = busca.dias_com_ocr(historico / "1999" / "1999-12")
    titulos = busca.titulos_do_dia(pdf)
    assert [(t.numero, t.data_do_ato, t.pagina) for t in titulos] == [
        ("21950", date(1999, 12, 20), 1), ("21959", date(1999, 12, 27), 1), ("21960", date(1999, 12, 27), 1),
    ]


def test_numero_com_erro_do_ocr_so_vale_com_a_data_citada(historico):
    (pdf,) = busca.dias_com_ocr(historico / "1999" / "1999-12")
    titulos = busca.titulos_do_dia(pdf)
    exatos, aproximados = busca.achar(pedido("21958"), titulos)
    assert exatos == [] and [t.numero for t in aproximados] == ["21959"]  # 21.958 x 21.959, mesma data
    assert busca.achar(pedido("21958", datas=()), titulos) == ([], [])
    assert busca.normalizar_numero("2l.9S9") == "21959"


def _texto(pdf):
    with pymupdf.open(pdf) as documento:
        return [p.get_text() for p in documento], [p.rect for p in documento]


def test_recorte_vai_do_titulo_ao_fecho_e_as_assinaturas(historico, tmp_path):
    (pdf,) = busca.dias_com_ocr(historico / "1999" / "1999-12")
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    destino = tmp_path / "recortes" / "Decreto 21959.pdf"
    texto, paginas, fecho = busca.gravar_recorte(pdf, titulo, destino)
    assert fecho and paginas == [1]
    assert texto.splitlines()[0].startswith("DECRETO Nº 21.959") and texto.splitlines()[-1] == "Governador do Estado"
    assert "21.950" not in texto and "21.960" not in texto
    textos, caixas = _texto(destino)
    assert len(textos) == 2  # um recorte por coluna, na ordem de leitura
    assert "21.959" in textos[0] and "Governador" in textos[1] and "21.960" not in "".join(textos)
    assert all(c.width < LARGURA * 72 / ao.DPI_DO_ACERVO / 2 for c in caixas)  # só a coluna, não a página
    assert ler_do_pdf(destino) == Publicacao(date(1999, 12, 28), pdf.name, 1)
    with pymupdf.open(destino) as documento:
        assert documento[0].get_images() and ORIGEM_ACERVO in documento.metadata["subject"]


def test_decreto_que_continua_na_pagina_seguinte(tmp_path, monkeypatch):
    h = tmp_path / "historico"
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    pdf = criar_dia(h, date(1999, 12, 28), [[OUTRO, ALVO_COLUNA_1], [ALVO_COLUNA_2 + SEGUINTE]])
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    _, paginas, fecho = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert fecho and paginas == [1, 2]


# ----------------------------------------------------------------------------
# A busca de um pedido
# ----------------------------------------------------------------------------


def _buscar(historico, tmp_path, p, nomes=(), registro=None):
    return busca.buscar(p, busca.Indice(historico), set(nomes), registro or Registro(tmp_path / "r.json"),
                        tmp_path / "recortes")


def test_achado(historico, tmp_path):
    r = _buscar(historico, tmp_path, pedido())
    assert (r.situacao, r.paginas, r.titulo.data, r.meses_sem_ocr) == (busca.ACHADO, [1], date(1999, 12, 28),
                                                                        ["2000-01 (mês não baixado)"])
    assert r.recorte == tmp_path / "recortes" / "Decreto 21959.pdf" and r.recorte.is_file()


def test_sem_fecho_fica_a_conferir(tmp_path, monkeypatch):
    h = tmp_path / "historico"
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    criar_dia(h, date(1999, 12, 28), [[ALVO_COLUNA_1, SEGUINTE]])
    r = _buscar(h, tmp_path, pedido(datas=(date(1999, 12, 27),)))
    assert r.situacao == busca.A_CONFERIR and "fecho" in r.nota


def test_republicacao_vale_a_mais_antiga(historico, tmp_path):
    criar_dia(historico, date(1999, 12, 30), [[ALVO_COLUNA_1, ALVO_COLUNA_2]])
    r = _buscar(historico, tmp_path, pedido())
    assert r.titulo.data == date(1999, 12, 28) and [o.data for o in r.outras] == [date(1999, 12, 30)]


@pytest.mark.parametrize(("p", "nomes", "situacao"), [
    (pedido(na_base=True), (), busca.JA_NA_BASE),
    (pedido(), ("Decreto 21959.pdf",), busca.JA_NA_BASE),
    (pedido(especie="Edital", numero="005"), (), busca.EDITAL),
    (pedido("30000", datas=(date(1999, 12, 1),)), (), busca.MESES_SEM_OCR),  # 2000-01 não foi baixado
    (pedido("30000", datas=(date(1999, 11, 20),)), (), busca.MESES_SEM_OCR),
])
def test_situacoes_sem_recorte(historico, tmp_path, p, nomes, situacao):
    r = _buscar(historico, tmp_path, p, nomes)
    assert r.situacao == situacao and r.recorte is None


def test_nao_achado_com_todos_os_meses_lidos(historico, tmp_path):
    criar_dia(historico, date(2000, 1, 3), [[SEGUINTE]])
    assert _buscar(historico, tmp_path, pedido("30000")).situacao == busca.NAO_ACHADO


def test_ja_no_registro(historico, tmp_path):
    registro = Registro(tmp_path / "r.json", [Entrada(
        "Decreto", "21959", None, Publicacao(date(1999, 12, 28), "x.pdf", 1), "h", "Decreto 21959.pdf", GRAVADO)])
    assert _buscar(historico, tmp_path, pedido(), registro=registro).situacao == busca.JA_NO_REGISTRO


# ----------------------------------------------------------------------------
# Ferramenta
# ----------------------------------------------------------------------------


def _cfg(tmp_path):
    nova = tmp_path / "base nova"
    nova.mkdir(exist_ok=True)
    return Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=nova, arquivo_registro=tmp_path / "base_nova" / "registro.json",
    )


def _lista(tmp_path, *atos):
    caminho = tmp_path / "base_nova" / "citacoes_1999_a_2003.csv"
    citacoes.gravar_csv(list(atos), caminho)
    return caminho


def _citado(numero, ano, data=""):
    return citacoes.AtoCitado("Decreto", numero, ano, citacoes=[citacoes.Citacao(
        "Decreto", numero, ano, data, "", "citação", "Decreto 26500.pdf", citacoes.BASE_NOVA, "...")])


def _relatorio(tmp_path):
    with (tmp_path / "base_nova" / busca.NOME_DO_RELATORIO).open(encoding="utf-8-sig", newline="") as arquivo:
        return {linha["numero"]: linha for linha in csv.DictReader(arquivo, delimiter=";")}


def test_sem_executar_nada_vai_para_a_base(historico, tmp_path, monkeypatch, capsys):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(busca, "carregar_configuracao", lambda: cfg)
    _lista(tmp_path, _citado("21959", 1999, "27/12/1999"), _citado("30000", 1999, "01/11/1999"))
    assert busca.main([], historico=historico) == 0
    assert list(cfg.pasta_dbf.iterdir()) == [] and not cfg.registro.exists()
    relatorio = _relatorio(tmp_path)
    assert relatorio["21959"]["situacao"] == busca.ACHADO and relatorio["21959"]["publicacao"] == "28/12/1999"
    assert relatorio["30000"]["situacao"] == busca.MESES_SEM_OCR
    assert (tmp_path / "base_nova" / busca.NOME_DOS_RECORTES / "Decreto 21959.pdf").is_file()
    assert "--executar" in capsys.readouterr().out


def test_executar_grava_na_base_e_no_registro_com_a_origem(historico, tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(busca, "carregar_configuracao", lambda: cfg)
    _lista(tmp_path, _citado("21959", 1999, "27/12/1999"))
    assert busca.main(["--executar"], historico=historico) == 0
    gravado = cfg.pasta_dbf / "Decreto 21959.pdf"
    assert gravado.is_file() and ler_do_pdf(gravado) == Publicacao(date(1999, 12, 28), "19991228_PoderExecutivo.pdf", 1)
    (entrada,) = Registro.carregar(cfg.registro).entradas
    assert (entrada.situacao, entrada.arquivo, entrada.origem) == (GRAVADO, "Decreto 21959.pdf", ORIGEM_ACERVO)
    assert _relatorio(tmp_path)["21959"]["situacao"] == busca.GRAVADO_NA_BASE
    # De novo: já está no registro e na base, e o arquivo gravado não muda.
    antes = hashlib.sha256(gravado.read_bytes()).hexdigest()
    assert busca.main(["--executar"], historico=historico) == 0
    assert _relatorio(tmp_path)["21959"]["situacao"] == busca.JA_NA_BASE
    assert hashlib.sha256(gravado.read_bytes()).hexdigest() == antes and len(Registro.carregar(cfg.registro).entradas) == 1


def test_executar_nao_grava_o_que_fica_a_conferir(tmp_path, monkeypatch):
    h = tmp_path / "historico"
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    criar_dia(h, date(1999, 12, 28), [[ALVO_COLUNA_1, SEGUINTE]])
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(busca, "carregar_configuracao", lambda: cfg)
    _lista(tmp_path, _citado("21959", 1999, "27/12/1999"))
    assert busca.main(["--executar"], historico=h) == 0
    assert list(cfg.pasta_dbf.iterdir()) == [] and _relatorio(tmp_path)["21959"]["situacao"] == busca.A_CONFERIR


def test_sem_a_lista_da_etapa_1(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(busca, "carregar_configuracao", lambda: _cfg(tmp_path))
    assert busca.main([]) == 2
    assert "citacoes_antigas" in capsys.readouterr().err
