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


def test_numero_proximo_na_data_citada_so_vai_para_a_nota(historico, tmp_path):
    """Acervo real, 28/12/1999: o 21.958 (não publicado nesse dia) não pode virar o recorte do 21.959,
    o decreto vizinho, do mesmo dia."""
    (pdf,) = busca.dias_com_ocr(historico / "1999" / "1999-12")
    titulos = busca.titulos_do_dia(pdf)
    exatos, proximos = busca.achar(pedido("21958"), titulos)
    assert exatos == [] and [t.numero for t in proximos] == ["21959"]
    assert busca.achar(pedido("21958", datas=()), titulos) == ([], [])
    assert busca.normalizar_numero("2l.9S9") == "21959"
    r = _buscar(historico, tmp_path, pedido("21958"))
    assert r.situacao == busca.MESES_SEM_OCR and r.recorte is None and r.titulo is None
    assert "21.959 (28/12/1999 p. 1)" in r.nota and not (tmp_path / "recortes").exists()


def test_fecho_com_palavras_juntas_pelo_ocr(tmp_path, monkeypatch):
    """Acervo real, Decreto 21.961/1999: "PALÁCIO DO CAMPO DASPRINCESAS"."""
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    juntas = [t.replace("DAS PRINCESAS", "DASPRINCESAS") for t in ALVO_COLUNA_2]
    pdf = criar_dia(tmp_path / "historico", date(1999, 12, 28), [[ALVO_COLUNA_1, juntas + SEGUINTE]])
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    r = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert r.fecho and "21.960" not in r.texto


def test_decreto_longo_com_regulamento_no_corpo(tmp_path, monkeypatch):
    """Acervo real, Decreto 21.959/1999 (PRODEPE): o regulamento vem no corpo, 4 páginas e mais de
    600 linhas até o fecho."""
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    coluna = [f"Art. {i} Texto do regulamento do programa." for i in range(36)]
    paginas = [[ALVO_COLUNA_1, coluna]] + [[coluna, coluna] for _ in range(8)] + [[ALVO_COLUNA_2, SEGUINTE]]
    pdf = criar_dia(tmp_path / "historico", date(1999, 12, 28), paginas)
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    r = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert len(r.texto.splitlines()) > 600 and r.fecho and r.paginas == list(range(1, 11)) and r.fora == []
    assert r.texto.splitlines()[-1] == "Governador do Estado"


def _texto(pdf):
    with pymupdf.open(pdf) as documento:
        return [p.get_text() for p in documento], [p.rect for p in documento]


def test_recorte_vai_do_titulo_ao_fecho_e_as_assinaturas(historico, tmp_path):
    (pdf,) = busca.dias_com_ocr(historico / "1999" / "1999-12")
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    destino = tmp_path / "recortes" / "Decreto 21959.pdf"
    r = busca.gravar_recorte(pdf, titulo, destino)
    texto = r.texto
    assert r.fecho and r.paginas == [1] and r.fora == []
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
    r = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert r.fecho and r.paginas == [1, 2]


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


# ----------------------------------------------------------------------------
# A página real do acervo (28/12/1999): moldura, expediente, colunas
# ----------------------------------------------------------------------------


def _linha(pagina, x0, y0, x1, y1, texto):
    return busca.LinhaDoPdf(pagina, x0, y0, x1, y1, [(x0, y0, x1, y1, parte) for parte in texto.split()])


@pytest.mark.parametrize(("linha", "moldura"), [
    (_linha(0, 20, 10, 830, 25, "2 Diário Oficial do Estado de Pernambuco - Poder Executivo Recife, 28 de dezembro de 1999"), True),
    (_linha(0, 20, 500, 400, 510, "publicado no Diário Oficial do Estado"), False),  # no meio da página: é texto
    (_linha(0, 20, 1000, 830, 1012, "A CEPE atesta a autenticidade do presente documento na data de 18/05/2005"), True),
    (_linha(0, 20, 1010, 120, 1030, "Página"), True),
    (_linha(0, 20, 1000, 400, 1012, "Art. 32. Revogam-se as disposições em contrário."), False),
])
def test_moldura_da_pagina(linha, moldura):
    assert busca._moldura(linha, 1055) is moldura


def test_depois_do_fecho_so_as_assinaturas(tmp_path, monkeypatch):
    """Decreto 21.961/1999: depois das assinaturas vinha o título "ATOS DO DIA 27 DE DEZEMBRO DE 1999."."""
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    coluna = ALVO_COLUNA_1 + ALVO_COLUNA_2 + ["ATOS DO DIA 27 DE DEZEMBRO DE 1999.", "PORTARIA Nº 351, DO SECRETÁRIO"]
    pdf = criar_dia(tmp_path / "historico", date(1999, 12, 28), [[coluna]])
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    r = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert r.fecho and r.texto.splitlines()[-1] == "Governador do Estado" and "ATOS DO DIA" not in r.texto


def _grupo(pagina, x0, y0, x1, y1, texto="Art. 1º texto do decreto"):
    return (pagina, (x0, y0, x1, y1), [_linha(pagina, x0, y1 - 10, x1, y1, texto)])


def test_pedacos_da_mesma_coluna_viram_um_recorte_e_colunas_vizinhas_nao():
    """Decreto 21.961/1999: a ordem do OCR parte a coluna (o "RECURSOS DO TESOURO" à direita, a
    tabela, os valores); decreto 21.959/1999: colunas vizinhas se tocam em 5 pontos."""
    prosa = (5, (28, 20, 418, 43), [_linha(5, 28, 20, 418, 30, "Art. 1º texto"), _linha(5, 28, 32, 416, 42, "do decreto")])
    partida = [prosa, _grupo(5, 28, 44, 418, 101), _grupo(5, 300, 71, 418, 80), _grupo(5, 52, 99, 331, 144),
               _grupo(5, 387, 105, 417, 150), _grupo(5, 29, 162, 307, 277)]
    (junto,) = busca.juntar_colunas(partida)
    assert junto[1] == (28, 20, 418, 277) and len(junto[2]) == 7
    # Decreto 22.327/2000: pedaços lado a lado, sem se sobrepor, na mesma coluna.
    lado_a_lado = [_grupo(3, 45, 20, 445, 38), _grupo(3, 45, 40, 445, 60), _grupo(3, 101, 62, 218, 72), _grupo(3, 314, 46, 434, 56),
                   _grupo(3, 51, 70, 297, 136), _grupo(3, 402, 79, 430, 140), _grupo(3, 45, 151, 244, 193)]
    assert len(busca.juntar_colunas(lado_a_lado)) == 1
    assert busca._largura_da_coluna([400, 398, 120, 90, 810]) == 400  # 810: o OCR juntou duas colunas
    vizinhas = [_grupo(3, 15, 18, 423, 995), _grupo(3, 418, 19, 823, 997)]
    assert len(busca.juntar_colunas(vizinhas)) == 2


def test_expediente_abaixo_das_colunas_fica_de_fora():
    colunas = [_grupo(1, 20, 100, 450, 1080), _grupo(1, 460, 40, 900, 1080)]
    expediente = [_grupo(1, 780, 1085, 900, 1100, "SECRETÁRIA DE IMPRENSA"),
                  _grupo(1, 400, 1120, 600, 1140, "Composto e Impresso no parque gráfico da CEPE")]
    dentro, fora = busca.na_sequencia(colunas + expediente)
    assert dentro == colunas and [linha.texto for linha in fora] == ["SECRETÁRIA DE IMPRENSA",
                                                                     "Composto e Impresso no parque gráfico da CEPE"]
    # Sem o expediente, o que vem abaixo fica: pode ser uma tabela do próprio ato.
    tabela = [_grupo(1, 20, 1085, 440, 1200, "TOTAL 2.449.203")]
    assert busca.na_sequencia(colunas + tabela) == (colunas + tabela, [])
    # 2001: o quadro lido como linhas que atravessam a página, começando um pouco acima do fim da
    # coluna; e as colunas do quadro "sobem" de novo.
    coluna = [(2, (854, 83, 1629, 1422), [_linha(2, 854, 83 + 20 * i, 1629, 95 + 20 * i, "texto do decreto")
                                           for i in range(60)])]
    quadro = [_grupo(2, 165, 1361, 1582, 1647, "PERDI RD TI diaho deMelo"),
              _grupo(2, 67, 1602, 1604, 1872, "Companhia Editora de Pernambuco DIÁRIO OFICIAL - Assinaturas"), _grupo(2, 67, 1694, 624, 1947, "Dorany")]
    dentro, fora = busca.na_sequencia(coluna + quadro)
    assert dentro == coluna and len(fora) == 3


def test_titulo_de_outro_ato_encerra_as_assinaturas(tmp_path, monkeypatch):
    """Decreto 23.240/2001: o "ERRATA" seguinte, em maiúsculas e sem algarismo, entrava como assinatura."""
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    coluna = ALVO_COLUNA_1 + ALVO_COLUNA_2 + ["ERRATA", "No Decreto nº 23.057, onde se lê"]
    pdf = criar_dia(tmp_path / "historico", date(2001, 5, 8), [[coluna]])
    titulo = next(t for t in busca.titulos_do_dia(pdf) if t.numero == "21959")
    r = busca.gravar_recorte(pdf, titulo, tmp_path / "r.pdf")
    assert r.texto.splitlines()[-1] == "Governador do Estado" and not r.anexo


def test_anexo_depois_das_assinaturas_vai_ate_o_ato_seguinte_e_fica_a_conferir(tmp_path, monkeypatch):
    monkeypatch.setattr(busca, "dias_pendentes", lambda pasta: [])
    coluna = ALVO_COLUNA_1 + ALVO_COLUNA_2 + ["ANEXO ÚNICO", "Tabela dos valores de referência 1.000",
                                              "PORTARIA SF Nº 351, DE 27 DE DEZEMBRO DE 1999."]
    criar_dia(tmp_path / "historico", date(1999, 12, 28), [[coluna]])
    r = _buscar(tmp_path / "historico", tmp_path, pedido())
    assert r.situacao == busca.A_CONFERIR and "anexo" in r.nota
    assert "Tabela dos valores" in r.texto and "PORTARIA" not in r.texto


def test_valores_da_tabela_lidos_depois_do_fecho_nao_interrompem_as_assinaturas():
    """Decreto 22.327/2000: a coluna dos valores da tabela vinha, na ordem do OCR, depois do fecho."""
    linhas = [
        _linha(3, 45, 20, 445, 30, "DECRETO Nº 22.327, DE 05 DE JUNHO DE 2000."),
        _linha(3, 45, 40, 445, 50, "Art. 1º Fica aberto crédito suplementar no valor abaixo discriminado"),
        _linha(3, 51, 70, 297, 80, "14010.1212214032.106 - Organização e gestão da rede escolar"),
        _linha(3, 128, 100, 148, 110, "TOTAL"),
        _linha(3, 45, 151, 227, 161, "Art. 3º Este Decreto entra em vigor na data de sua publicação."),
        _linha(3, 46, 183, 244, 193, "PALÁCIO DO CAMPO DAS PRINCESAS, em 05 de junho de 2000."),
        _linha(3, 407, 70, 429, 80, "350.000"),  # a coluna dos valores, lida por último
        _linha(3, 402, 100, 430, 110, "3.900.000"),
        _linha(3, 176, 199, 300, 209, "JARBAS DE ANDRADE VASCONCELOS"),
        _linha(3, 206, 209, 271, 217, "Governador do Estado"),
        _linha(3, 460, 20, 840, 30, "texto da coluna ao lado, de outro ato, que não entra"),
    ]
    extensao = busca.extensao_do_ato(linhas, 0)
    textos = [linha.texto for linha in extensao.linhas]
    assert extensao.fecho and "3.900.000" in textos and textos[-1] == "Governador do Estado"


def test_texto_do_ato_que_fala_em_diretor_nao_e_expediente():
    """Decreto 26.266/2003: o estatuto do anexo ("Diretor-Presidente", "Diretoria") saía como expediente."""
    colunas = [_grupo(4, 20, 100, 450, 1080), _grupo(4, 460, 40, 900, 1080)]
    estatuto = [_grupo(4, 20, 1085, 440, 1200, "Art. 9º Compete ao Diretor Presidente da Diretoria"),
                _grupo(4, 460, 1085, 900, 1200, "Secretaria de Ciência, Tecnologia e Meio Ambiente")]
    assert busca.na_sequencia(colunas + estatuto) == (colunas + estatuto, [])


def test_recorte_para_no_titulo_seguinte():
    """Decreto 26.283/2003: as linhas da tabela, com bordas, alcançavam o título do 26.284."""
    seguinte = _linha(15, 182, 1189, 469, 1206, "DECRETO Nº 26.284, DE 30 DE DEZEMBRO DE 2003.")
    grupos = [(15, (71, 300, 557, 1203), [_linha(15, 71, 1004, 517, 1194, "TOTAL 08")]), _grupo(15, 600, 40, 900, 1300)]
    cortados = busca.antes_do_seguinte(grupos, seguinte)
    assert cortados[0][1] == (71, 300, 557, 1188) and cortados[1] == grupos[1]


def test_data_citada_errada_acha_no_ano_com_aviso(historico, tmp_path):
    """O número do decreto é único: com a data da citação errada (digitação na base), acha nos
    outros meses do ano citado e avisa."""
    r = _buscar(historico, tmp_path, pedido(datas=(date(1999, 3, 27),)))
    assert r.situacao == busca.ACHADO and r.titulo.data == date(1999, 12, 28) and "fora do mês" in r.nota


def test_fecho_com_cedilha_lido_pelo_ocr():
    """Decreto 26.268/2003: "PALÁCIO DO CAMPO DAS PRINÇESAS"."""
    assert ao._FECHO.search("PALÁCIO DO CAMPO DAS PRINÇESAS, em 23 de dezembro de 2003.")
