"""Conferência do OCR do acervo digitalizado (ferramentas/acervo_ocr.py), sem Tesseract. Os números
são das páginas de 30/11/1999 conferidos na imagem (teste de 10/12/2026)."""

from __future__ import annotations

import csv

import pytest

from ferramentas import acervo_ocr as ao
from ferramentas.acervo_ocr import CACEPE, CARIMBO, CNPJ, CONFERE, CORRIGIDO, REVISAR, LeituraDaPagina, Linha

CNPJS = ["01297552000176", "00185368000171", "01340982000123", "03134633000180", "03095118000139"]
CACEPES = ["18104002284227", "18117102058003", "18100102641262", "18100102586393", "18117002594086",
           "18191502116265", "18112000106674", "18100102010696", "18100101757747"]


@pytest.mark.parametrize("numero", CNPJS)
def test_cnpj_valido(numero):
    assert ao.cnpj_valido(numero)
    for i in range(14):  # qualquer algarismo trocado é pego
        trocado = numero[:i] + str((int(numero[i]) + 5) % 10) + numero[i + 1:]
        assert not ao.cnpj_valido(trocado)


@pytest.mark.parametrize("numero", CACEPES)
def test_cacepe_valido(numero):
    assert ao.cacepe_valido(numero)
    for i in range(14):
        trocado = numero[:i] + str((int(numero[i]) + 3) % 10) + numero[i + 1:]
        assert not ao.cacepe_valido(trocado)


@pytest.mark.parametrize("numero", ["", "0129755200017", "00000000000000", "1810400228422X"])
def test_numero_mal_formado_nao_valida(numero):
    assert not ao.cnpj_valido(numero) and not ao.cacepe_valido(numero)


def test_formatar():
    assert ao.formatar(CNPJ, "01297552000176") == "01.297.552/0001-76"
    assert ao.formatar(CACEPE, "18104002284227") == "18.1.040.0228422-7"
    assert ao.formatar(CNPJ, "0129755") == "0129755"


def test_numeros_no_texto_com_os_erros_do_ocr():
    texto = ("Rua Santana, sinf - Araripina — PE, CNPJ nº 001.297.552/00C1-76, CACEPE nº 18,1,040.0228422-7, o\n"
             "Recife - PE, CNPY nº 01.340.982/0001-23, GACEPE nº 18.1,001.0264126:2, à estímuto de\n"
             "LTDA. CACEPE: 18.1.090.010.3580-2. processo 1.234.567/1999-00")
    lidos = [(n.tipo, n.algarismos) for n in ao.numeros_no_texto(texto)]
    assert lidos == [
        (CNPJ, "01297552000176"),  # 15 algarismos em 1999: o 0 a mais sai; "C" vira 0
        (CACEPE, "18104002284227"),
        (CNPJ, "01340982000123"),
        (CACEPE, "18100102641262"),
        (CACEPE, "18109001035802"),  # impresso com um ponto a mais
    ]


@pytest.mark.parametrize(("linha", "esperado"), [
    ("DECRETO Nº 21.882, DE 29 DE NOVEMBRO DE 1999.", "21.882"),
    ("— DECRETO Nº 21.884, DE 29 DE NOVEMBRO DE 1999,", "21.884"),
    ("DECRETO Nº 2l.88S, DE 29 DE NOVEMBRO DE 1999.", ao.SEM_NUMERO),
    ("DECRETO nº 14.876/91, todos os documentos fiscais emitidos", None),  # citação, não título
    ("Decreto nº 19.085, de 28 de abril de 1996", None),
    ("O GOVERNADOR DO ESTADO, no uso das atribuições", None),
])
def test_titulo_de_decreto(linha, esperado):
    assert ao.titulo_de_decreto(linha) == esperado


def test_linhas_do_tsv():
    cabecalho = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    tsv = cabecalho + (
        "4\t1\t1\t1\t1\t0\t100\t200\t300\t20\t-1\t\n"
        "5\t1\t1\t1\t1\t1\t100\t200\t80\t20\t96\tDECRETO\n"
        "5\t1\t1\t1\t1\t2\t190\t202\t40\t22\t95\tNº\n"
        "5\t1\t1\t1\t2\t1\t100\t240\t60\t20\t90\tArt.\n"
        "5\t1\t2\t1\t1\t1\t900\t40\t60\t20\t90\t \n"
    )
    assert ao.linhas_do_tsv(tsv, escala=2) == (
        Linha(0, 50, 100, 115, 112, "DECRETO Nº"),
        Linha(1, 50, 120, 80, 130, "Art."),
    )


# ----------------------------------------------------------------------------
# Conferência de um dia (leituras montadas à mão)
# ----------------------------------------------------------------------------

ALTURA = 2000
CARIMBO_DA_CEPE = [
    "Página do Diário Oficial emitida pela Companhia Editora de Pernambuco - CEPE, CNPJ: 10.921.252/0001-07",
    "A CEPE atesta a autenticidade do presente documento na data de 18/05/2005",
]


def pagina(numero: int, textos: list[str], carimbo: bool = True, ate_o_pe: bool = False) -> LeituraDaPagina:
    """Uma página com as linhas de `textos` de 20 px, uma embaixo da outra (com `ate_o_pe`, a
    última encosta no carimbo) e, com `carimbo`, o carimbo em letra grande no pé."""
    linhas = [Linha(i, 100, 100 + 30 * i, 800, 120 + 30 * i, t) for i, t in enumerate(textos)]
    if ate_o_pe:
        ultima = linhas[-1]
        linhas[-1] = Linha(ultima.ordem, 100, 1880, 800, 1900, ultima.texto)
    if carimbo:
        linhas += [Linha(len(linhas) + k, 100, 1910 + 40 * k, 1600, 1945 + 40 * k, t)
                   for k, t in enumerate(CARIMBO_DA_CEPE)]
    return LeituraDaPagina(numero, "\n".join(linha.texto for linha in linhas), tuple(linhas), ALTURA)


DECRETO = [
    "DECRETO Nº 21.886, DE 29 DE NOVEMBRO DE 1999.",
    "Art. 1º Fica concedido à empresa ASA BRANCA MINERAL LTDA, CNPJ nº 03.095.118/0001-39,",
    "CACEPE nº 18.1.170.0259408-8, o estímulo de que trata o art. 11",
    "PALÁCIO DO CAMPO DAS PRINCESAS, em 29 de novembro de 1999.",
    "AVISO: CACEPE 18.1.001.0201069-6 com documentos inidôneos",
]


def itens(leituras, releituras):
    return {(i.tipo, i.escolhido): i for i in ao.conferir_dia("1999/11/30", leituras, releituras)}


def test_confere_corrige_e_ignora_o_que_nao_e_de_decreto():
    leitura = pagina(1991, DECRETO)
    releituras = {0: {1: ["CNPJ nº 03.095.118/0001-39"] * 6,
                      2: ["CACEPE nº 18.1.170.0259408-6"] * 4 + ["CACEPE nº 18.1.170.0259408-8"] * 2,
                      4: ["CACEPE 18.1.001.0201069-6"] * 6}}
    achados = itens([leitura], releituras)
    assert set(achados) == {(CNPJ, "03.095.118/0001-39"), (CACEPE, "18.1.170.0259408-6")}
    cnpj, cacepe = achados[(CNPJ, "03.095.118/0001-39")], achados[(CACEPE, "18.1.170.0259408-6")]
    assert (cnpj.decreto, cnpj.situacao, cnpj.lido) == ("21.886", CONFERE, "03.095.118/0001-39")
    assert (cacepe.situacao, cacepe.lido) == (CORRIGIDO, "18.1.170.0259408-8")
    assert "18.1.170.0259408-8" in cacepe.motivo and "(4x)" in cacepe.leituras
    # O CACEPE depois do fecho (outro ato) e o CNPJ da CEPE no carimbo não entram.


def test_numero_que_o_ocr_da_pagina_nao_achou():
    leitura = pagina(1991, [DECRETO[0], "Art. 1º Fica concedido à empresa X, CNPJ nº 03.O9S.ll8/OOOl-3g"])
    achados = itens([leitura], {0: {1: ["CNPJ nº 03.095.118/0001-39"] * 2}})
    item = achados[(CNPJ, "03.095.118/0001-39")]
    assert (item.situacao, item.lido) == (CORRIGIDO, "")


@pytest.mark.parametrize(("releituras", "motivo"), [
    (["CACEPE nº 18.1.170.0259408-5"] * 6, "nenhuma das 7 leituras"),
    (["CACEPE nº 18.1.170.0259408-6"] + ["CACEPE nº 18.1.170.0259408-5"] * 5, "só uma leitura passa"),
    (["CACEPE nº 18.1.170.0259408-6"] * 3 + ["CACEPE nº 18.1.170.0259403-5"] * 3, "leituras diferentes"),
])
def test_cacepe_sem_leitura_segura_vai_para_revisao(releituras, motivo):
    leitura = pagina(1991, [DECRETO[0], DECRETO[2]])
    [item] = ao.conferir_dia("1999/11/30", [leitura], {0: {1: releituras}})
    assert item.situacao == REVISAR and item.a_revisar and motivo in item.motivo


def test_decreto_que_chega_ao_carimbo():
    texto = [DECRETO[0], DECRETO[1], "III - bens produzidos: água mineral natural - NBM/SH 2201.10.00 - até"]
    leitura = pagina(1990, texto, ate_o_pe=True)
    achados = ao.conferir_dia("1999/11/30", [leitura], {0: {}})
    assert [(i.tipo, i.decreto, i.situacao) for i in achados if i.tipo == CARIMBO] == [(CARIMBO, "21.886", REVISAR)]
    # Decreto que termina antes do pé (o fecho vem depois): nada a revisar por causa do carimbo.
    fechado = pagina(1990, [DECRETO[0], DECRETO[3], "JARBAS DE ANDRADE VASCONCELOS"], ate_o_pe=True)
    assert not [i for i in ao.conferir_dia("1999/11/30", [fechado], {0: {}}) if i.tipo == CARIMBO]


def test_decreto_continua_na_pagina_seguinte_mas_nao_duas_paginas_depois():
    paginas = [pagina(1990, [DECRETO[0]]), pagina(1991, [DECRETO[1]]), pagina(1992, [DECRETO[1]])]
    releituras = {1: {0: []}, 2: {0: []}}
    achados = ao.conferir_dia("1999/11/30", paginas, releituras)
    assert [(i.pagina, i.decreto) for i in achados] == [(1991, "21.886")]


def test_paginas_da_fase_2():
    paginas = [pagina(1, ["CNPJ nº 03.095.118/0001-39"]), pagina(2, DECRETO[:3]), pagina(3, [DECRETO[2]]),
               pagina(4, [DECRETO[2]]), pagina(5, [DECRETO[0]])]
    alvo = ao.paginas_da_fase_2(paginas)
    assert sorted(alvo) == [1, 2]  # a do título e a seguinte; a 5 não tem número para reler
    assert [linha.ordem for linha in alvo[1]] == [1, 2]  # nem o título, nem o carimbo
    assert ao.paginas_da_fase_2([pagina(1, ["DECRETO nº 14.876/91, todos", DECRETO[2]])]) == {}


def test_rotulo_no_fim_da_linha_rele_a_seguinte():
    leitura = pagina(1, ["empresa X LTDA, estabelecida na Rua Y, CNPJ nº", "03.O95.118/OOO1-39, CACE-"])
    assert [linha.ordem for linha in ao.linhas_para_reler(leitura)] == [0, 1]


# ----------------------------------------------------------------------------
# Arquivos
# ----------------------------------------------------------------------------


def test_conferencia_do_dia_e_csv_do_mes(tmp_path):
    item = ao.ItemDeConferencia("1999/11/30", 1991, "21.886", CACEPE, "18.1.170.0259408-8",
                                "18.1.170.0259408-6", CORRIGIDO, "motivo; com ponto e vírgula", "x (4x)")
    revisar = ao.ItemDeConferencia("1999/11/29", 1900, "21.870", CARIMBO, "linha", "", REVISAR, "carimbo")
    ao.gravar_conferencia_do_dia([item], tmp_path / "19991130_PoderExecutivo.conferencia.json")
    ao.gravar_conferencia_do_dia([revisar], tmp_path / "19991129_PoderExecutivo.conferencia.json")
    assert ao.ler_conferencia_do_dia(tmp_path / "19991130_PoderExecutivo.conferencia.json") == [item]
    assert ao.gravar_csv_do_mes(tmp_path, tmp_path / "conferencia.csv").a_revisar == 1
    linhas = (tmp_path / "conferencia.csv").read_text(encoding="utf-8-sig").splitlines()
    assert linhas[0] == ";".join(ao.COLUNAS_DO_CSV)
    assert linhas[1].startswith("1999/11/29;1900") and linhas[2].startswith("1999/11/30;1991")
    assert '"motivo; com ponto e vírgula"' in linhas[2]


def test_a_conferencia_guarda_a_caixa_da_linha(tmp_path):
    leitura = pagina(1991, [DECRETO[0], DECRETO[2]])
    [item] = ao.conferir_dia("1999/11/30", [leitura], {0: {1: ["CACEPE nº 18.1.170.0259408-6"]}})
    assert item.caixa == (100, 130, 800, 150)  # a linha 1 de pagina()
    ao.gravar_conferencia_do_dia([item], tmp_path / "dia.conferencia.json")
    assert ao.ler_conferencia_do_dia(tmp_path / "dia.conferencia.json") == [item]


def _revisar(lido="18.1.170.0259408-5", leituras="18.1.170.0259408-6 (1x); 18.1.170.0259408-5 (6x)"):
    return ao.ItemDeConferencia("1999/11/30", 1991, "21.886", CACEPE, lido, "18.1.170.0259408-6", REVISAR,
                                "só uma leitura passa", leituras)


def test_decisao_vale_so_para_o_item_com_as_mesmas_leituras():
    item = _revisar()
    [chave] = ao.chaves([item])
    decisoes = {chave: {"conferido": "18.1.170.0259408-6", "nota": "", "quando": "2026-12-21T10:00:00"}}
    [revisado] = ao.aplicar_decisoes([item], decisoes)
    assert (revisado.situacao, revisado.conferido, revisado.a_revisar) == (ao.REVISADO, "18.1.170.0259408-6", False)
    # O OCR do dia refeito leu outra coisa: a decisão antiga não vale.
    [de_novo] = ao.aplicar_decisoes([_revisar(leituras="18.1.170.0259408-6 (2x)")], decisoes)
    assert de_novo.situacao == REVISAR
    # O mesmo número duas vezes no dia: chaves diferentes.
    assert len(set(ao.chaves([item, item]))) == 2


def test_csv_do_mes_com_as_decisoes(tmp_path):
    itens = [_revisar(), ao.ItemDeConferencia("1999/11/30", 1991, "21.886", CARIMBO, "linha", "", REVISAR, "carimbo")]
    ao.gravar_conferencia_do_dia(itens, tmp_path / "19991130_PoderExecutivo.conferencia.json")
    chave = ao.chaves(itens)[1]
    ao.gravar_decisoes(tmp_path, {chave: {"conferido": "ilegível", "nota": "texto coberto", "quando": "x"}})
    resultado = ao.gravar_csv_do_mes(tmp_path, tmp_path / "conferencia.csv")
    assert (resultado.a_revisar, resultado.revisados, resultado.copia) == (1, 1, None)
    linhas = (tmp_path / "conferencia.csv").read_text(encoding="utf-8-sig").splitlines()
    assert linhas[2].endswith(";revisado;carimbo;;ilegível;texto coberto")
    # Refazer de novo (o OCR do mês rodou outra vez) não guarda cópia: nada foi mexido à mão.
    assert ao.gravar_csv_do_mes(tmp_path, tmp_path / "conferencia.csv").copia is None


def test_csv_editado_a_mao_e_guardado_antes_de_ser_refeito(tmp_path):
    ao.gravar_conferencia_do_dia([_revisar()], tmp_path / "19991130_PoderExecutivo.conferencia.json")
    destino = tmp_path / "conferencia.csv"
    ao.gravar_csv_do_mes(tmp_path, destino)
    destino.write_text(destino.read_text(encoding="utf-8-sig").replace("18.1.170.0259408-6;revisar",
                                                                       "18.1.170.0259408-6;revisar CONFERI"),
                       encoding="utf-8-sig")
    resultado = ao.gravar_csv_do_mes(tmp_path, destino)
    assert resultado.copia is not None and resultado.copia.name.startswith("conferencia_editado_")
    assert "CONFERI" in resultado.copia.read_text(encoding="utf-8-sig")
    assert "CONFERI" not in destino.read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("conteudo", [
    "data;pagina;decreto;tipo;lido;escolhido;situacao;motivo;leituras;minha coluna\n",  # coluna a mais
    "data;pagina\n30/11/1999;1991\n",  # o Excel trocou a data
])
def test_outras_edicoes_a_mao_tambem_sao_guardadas(tmp_path, conteudo):
    ao.gravar_conferencia_do_dia([_revisar()], tmp_path / "19991130_PoderExecutivo.conferencia.json")
    (tmp_path / "conferencia.csv").write_text(conteudo, encoding="utf-8")
    assert ao.gravar_csv_do_mes(tmp_path, tmp_path / "conferencia.csv").copia is not None


def test_csv_de_antes_das_colunas_novas_nao_conta_como_editado(tmp_path):
    item = _revisar()
    ao.gravar_conferencia_do_dia([item], tmp_path / "19991130_PoderExecutivo.conferencia.json")
    antigas = ao.COLUNAS_DO_CSV[:9]  # o CSV de antes de 21/12/2026
    with (tmp_path / "conferencia.csv").open("w", encoding="utf-8-sig", newline="") as arquivo:
        csv.writer(arquivo, delimiter=";").writerows([antigas, [getattr(item, c) for c in antigas]])
    assert ao.gravar_csv_do_mes(tmp_path, tmp_path / "conferencia.csv").copia is None


@pytest.mark.parametrize("conteudo", ["{quebrado", '{"versao": 9, "decisoes": {}}', '{"versao": 1, "decisoes": {"x": 1}}'])
def test_decisoes_ilegiveis_nao_viram_vazio(tmp_path, conteudo):
    (tmp_path / ao.NOME_DAS_DECISOES).write_text(conteudo, encoding="utf-8")
    with pytest.raises(ao.ErroDecisoes, match="ilegível"):
        ao.ler_decisoes(tmp_path)
    assert ao.ler_decisoes(tmp_path / "outra") == {}


@pytest.mark.parametrize("conteudo", ['{"versao": 0, "itens": []}', "{quebrado", '{"versao": 1}'])
def test_conferencia_de_outra_versao_ou_quebrada_e_refeita(tmp_path, conteudo):
    arquivo = tmp_path / "dia.conferencia.json"
    arquivo.write_text(conteudo, encoding="utf-8")
    assert ao.ler_conferencia_do_dia(arquivo) is None


def test_texto_do_tsv_separa_os_blocos():
    cabecalho = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    tsv = cabecalho + (
        "5\t1\t1\t1\t1\t1\t1\t1\t1\t1\t96\tDECRETO\n"
        "5\t1\t1\t1\t1\t2\t1\t1\t1\t1\t95\tNº\n"
        "5\t1\t1\t1\t2\t1\t1\t1\t1\t1\t90\tArt.\n"
        "5\t1\t2\t1\t1\t1\t1\t1\t1\t1\t90\tPALÁCIO\n"
    )
    assert ao.texto_do_tsv(tsv) == "DECRETO Nº\nArt.\n\nPALÁCIO\n"


@pytest.mark.parametrize("ativo", ["nao", "auto", "sim"])
def test_o_acervo_procura_o_tesseract_mesmo_com_o_ocr_desligado(monkeypatch, tmp_path, ativo):
    from dbf_cepe.config import ConfiguracaoOcr

    executavel = tmp_path / "tesseract"
    executavel.write_text("")
    monkeypatch.setattr("shutil.which", lambda nome: str(executavel))
    with ao.abrir_leitor(ConfiguracaoOcr(ativo=ativo)) as leitor:
        assert leitor._pytesseract.pytesseract.tesseract_cmd == str(executavel)


@pytest.mark.parametrize("ativo", ["nao", "auto"])
def test_sem_tesseract_diz_o_que_fazer(monkeypatch, ativo):
    from dbf_cepe.config import ConfiguracaoOcr

    monkeypatch.setattr("shutil.which", lambda nome: None)
    with pytest.raises(ao.ErroOcrDoAcervo, match="não foi encontrado no PATH") as erro, \
            ao.abrir_leitor(ConfiguracaoOcr(ativo=ativo)):
        pass
    assert "--verificar-ocr" in str(erro.value) and "OCR_ATIVO=auto" in str(erro.value)


def test_pdf_do_dia_com_o_jpeg_original_e_o_texto_pesquisavel(tmp_path):
    import pymupdf
    from PIL import Image

    jpeg = tmp_path / "p1990.jpg"
    Image.new("L", (1651, 2013), 235).save(jpeg, "JPEG")
    palavras = (ao.Palavra(100, 200, 300, 230, "DECRETO"), ao.Palavra(320, 200, 380, 230, "Nº"),
                ao.Palavra(400, 200, 560, 230, "21.884,"))
    leitura = LeituraDaPagina(1990, "DECRETO Nº 21.884,\n", (), 2013, 1651, jpeg, palavras)
    texto = ao.montar_pdf([leitura, leitura], tmp_path / "dia.pdf", tmp_path / "dia.txt")
    assert texto == "DECRETO Nº 21.884,\n\n\fDECRETO Nº 21.884,\n" == (tmp_path / "dia.txt").read_text(encoding="utf-8")
    with pymupdf.open(tmp_path / "dia.pdf") as pdf:
        pagina = pdf[0]
        assert pdf.page_count == 2 and round(pagina.rect.width) == 849  # 1651 px a 140 dpi
        assert [img[-1] for img in pagina.get_images()] == ["DCTDecode"]  # o JPEG, sem recomprimir
        assert "DECRETO Nº 21.884," in pagina.get_text()
        [achado] = pagina.search_for("21.884")
        assert abs(achado.x0 - 400 * 72 / 140) < 3  # no lugar da palavra na imagem


def test_palavras_do_tsv():
    cabecalho = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    tsv = cabecalho + "4\t1\t1\t1\t1\t0\t0\t0\t9\t9\t-1\t\n5\t1\t1\t1\t1\t1\t200\t400\t160\t60\t96\tDECRETO\n"
    assert ao.palavras_do_tsv(tsv, escala=2) == (ao.Palavra(100, 200, 180, 230, "DECRETO"),)


def _leitor_com_tesseract_lento(monkeypatch, erro: Exception):
    """O LeitorDoAcervo com o pytesseract trocado por um que levanta `erro` (sem Tesseract)."""
    import pytesseract

    def falhar(*_, **__):
        raise erro

    monkeypatch.setattr(pytesseract.pytesseract, "run_tesseract", falhar)
    monkeypatch.setattr(pytesseract, "image_to_string", falhar)
    leitor = ao.LeitorDoAcervo.__new__(ao.LeitorDoAcervo)
    leitor._pytesseract, leitor.idioma = pytesseract, "por"
    return leitor


def test_tempo_esgotado_na_pagina_e_na_releitura(monkeypatch, tmp_path):
    from PIL import Image

    jpeg = tmp_path / "p0994.jpg"
    Image.new("L", (40, 48), 230).save(jpeg, "JPEG")
    leitor = _leitor_com_tesseract_lento(monkeypatch, RuntimeError("Tesseract process timeout"))
    with pytest.raises(ao.TempoEsgotado, match="página 994"):
        leitor.fase_1(jpeg, 994)
    # Na releitura de uma linha, a variante que passa do tempo vira leitura vazia (não para o dia).
    assert leitor.fase_2(jpeg, [Linha(0, 1, 1, 30, 20, "CNPJ")]) == {0: [""] * len(ao.VARIANTES)}
    # Outro erro do Tesseract continua sendo erro (não é tempo esgotado).
    leitor = _leitor_com_tesseract_lento(monkeypatch, OSError("tesseract.exe sumiu"))
    with pytest.raises(ao.ErroOcrDoAcervo) as erro:
        leitor.fase_1(jpeg, 994)
    assert not isinstance(erro.value, ao.TempoEsgotado)


# ----------------------------------------------------------------------------
# Escopo da DBF pelo texto do dia
# ----------------------------------------------------------------------------

DA_DBF = """DECRETO Nº 23.239, DE 07 DE MAIO DE 2001
Dispõe sobre a fruição de estímulo previsto na Lei n.º 11.675, de 11 de outubro de 1999.
O VICE-GOVERNADOR NO EXERCÍCIO DO CARGO DE GOVERNADOR DO ESTADO, no uso das atribuições
DECRETA:
Art.1º Fica concedido à empresa PHARMUS QUÍMICA E FARMACÊUTICA S/A, CNPJ nº 12.863.205/0001-80,
PALÁCIO DO CAMPO DAS PRINCESAS, em 07 de maio de 2001."""
FORA = """DECRETO Nº 21.265, DE 04 DE JANEIRO DE 1999.
Abre crédito suplementar ao Orçamento Fiscal do Estado.
O GOVERNADOR DO ESTADO, no uso das atribuições que lhe confere o art. 37,
DECRETA:
Art. 1º Fica aberto crédito suplementar no valor de R$ 100.000,00.
PALÁCIO DO CAMPO DAS PRINCESAS, em 04 de janeiro de 1999."""


@pytest.mark.parametrize(("texto", "esperado"), [
    (DA_DBF, {"23.239": ao.DBF}),
    (FORA, {"21.265": ao.FORA}),
    # O OCR errou o número da lei, ou a sigla: continua da DBF (vai para a conferência).
    (DA_DBF.replace("11.675", "11.G75"), {"23.239": ao.DBF}),
    (DA_DBF.replace("Lei n.º 11.675", "PR0DEPE"), {"23.239": ao.DBF}),
    # Sem o "DECRETA" (texto embaralhado entre colunas): na dúvida, fica para revisar.
    (FORA.replace("DECRETA:", "DEC"), {"21.265": ao.INCERTO}),
    # O programa só no corpo: na dúvida também.
    (FORA.replace("R$ 100.000,00", "R$ 100.000,00, da Lei nº 11.675"), {"21.265": ao.INCERTO}),
    # Dois decretos no dia, cada um com o seu escopo; o de título ilegível não entra.
    (FORA + "\f" + DA_DBF + "\nDECRETO Nº 2l.88S, DE 29", {"21.265": ao.FORA, "23.239": ao.DBF}),
    # O mesmo número duas vezes (republicação): fica o mais largo.
    (FORA + "\n" + FORA.replace("crédito suplementar", "estímulo do PRODEPE"), {"21.265": ao.DBF}),
])
def test_escopo_dos_decretos_pelo_texto_do_dia(texto, esperado):
    assert ao.escopo_dos_decretos(texto) == esperado


def test_o_fecho_encerra_o_decreto():
    # Depois do fecho, o texto é de outro ato: a lei citada ali não torna o decreto incerto.
    texto = FORA + "\nAVISO: os beneficiários da Lei nº 11.675 devem comparecer"
    assert ao.escopo_dos_decretos(texto) == {"21.265": ao.FORA}


def test_csv_do_mes_com_os_decretos_fora_da_dbf(tmp_path):
    dbf = ao.ItemDeConferencia("2001/05/07", 1, "23.239", CNPJ, "12.863.205/0001-8O", "12.863.205/0001-80",
                               REVISAR, "nenhuma passa")
    fora = ao.ItemDeConferencia("2001/05/07", 1, "21.265", CARIMBO, "linha", "", REVISAR, "carimbo")
    ao.gravar_conferencia_do_dia([dbf, fora], tmp_path / "20010507_PoderExecutivo.conferencia.json")
    destino = tmp_path / "conferencia.csv"
    assert ao.gravar_csv_do_mes(tmp_path, destino).a_revisar == 2  # sem o .txt: nada muda
    (tmp_path / "20010507_PoderExecutivo.txt").write_text(FORA + "\f" + DA_DBF, encoding="utf-8")
    resultado = ao.gravar_csv_do_mes(tmp_path, destino)
    assert (resultado.a_revisar, resultado.fora_da_dbf, resultado.copia) == (1, 1, None)  # o CSV anterior não é "editado"
    linhas = destino.read_text(encoding="utf-8-sig").splitlines()
    assert ";revisar;" in linhas[1] and f";fora da DBF;carimbo;;;{ao.NOTA_FORA_DA_DBF}" in linhas[2]
    # A decisão humana vale também para o item fora da DBF.
    chave = ao.chaves([dbf, fora])[1]
    ao.gravar_decisoes(tmp_path, {chave: {"conferido": "ilegível", "nota": "", "quando": "x"}})
    assert ao.gravar_csv_do_mes(tmp_path, destino).revisados == 1
