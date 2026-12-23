"""Leitura das respostas do acervo digitalizado (ferramentas/acervo_sdoe.py), sem rede. Os trechos
são das respostas reais de novembro de 1999 (teste de 10/12/2026)."""

from __future__ import annotations

import argparse
import re

import pytest

from acervo_sdoe import (
    Acervo, Caderno, ErroAcervo, _mes, caderno_pedido, cadernos_do_dia, campos_do_formulario, decretos_no_texto, dias_do_mes,
    NOME_DOS_DIAS, ResultadoDoMes, baixar_mes, dias_baixados, dias_sem_ocr, fazer_ocr_do_mes, imagem_confere,
    imagem_da_resposta, processar_mes,
)

ARVORE = """
<span id="PastaTxt" title="Dia 04" OnClick="PastaListaAbre();return false;">Dia 04</span>
<div id="T1"><ul>
<li class="rtLI rtFirst"><div class="rtTop rtSelected"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 04</span></div></li>
<li class="rtLI"><div class="rtMid"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 05</span></div></li>
<li class="rtLI rtLast"><div class="rtBot"><img src="x.png" class="rtImg" /><span class="rtIn">Dia 30</span></div></li>
</ul></div>
"""

MARCADORES = """
<table id="MarcadorRadGrid_ctl00"><tbody>
<tr class="rgRow" id="r0"><td>1999/11/30;LXXVI-223;PODER EXECUTIVO</td></tr>
<tr class="rgAltRow" id="r1"><td>1999/11/30;LXXVI-223;PODER LEGISLATIVO</td></tr>
<tr class="rgRow" id="r2"><td>1999/11/30;LXXVI-223;PODER JUDICI&#193;RIO</td></tr>
<tr class="rgAltRow" id="r3"><td>1999/11/30;XI-59;LEG. MUN.</td></tr>
</tbody></table>
"_clientKeyValues":{"0":{"PagFis":"1969"},"1":{"PagFis":"2001"},"2":{"PagFis":"2009"},"3":{"PagFis":"2107"}},"_x":1
"""


def test_campos_do_formulario():
    pagina = (
        '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="/wEP&amp;x" />'
        '<input name="PagAtualTxt" type="text" value="22" id="PagAtualTxt" />'
        '<input type="image" name="ZoomInBtn" id="ZoomInBtn" src="" />'
        '<input type="hidden" name="hZoomLevel" id="hZoomLevel" />'
    )
    assert campos_do_formulario(pagina) == {"__VIEWSTATE": "/wEP&x", "PagAtualTxt": "22", "hZoomLevel": ""}


def test_dias_do_mes_vem_so_da_arvore():
    # O "Dia 04" do <span id="PastaTxt"> (a pasta aberta) não entra: deslocaria o índice do clique.
    assert dias_do_mes(ARVORE) == [4, 5, 30]


def test_cadernos_do_dia():
    data, cadernos = cadernos_do_dia(MARCADORES)
    assert data == "1999/11/30"
    assert cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVI-223", 1969, 2000)
    assert cadernos[2].nome == "PODER JUDICIÁRIO" and (cadernos[2].primeira, cadernos[2].ultima) == (2009, 2106)
    assert cadernos[-1].ultima is None  # o último do dia: o fim não aparece nos marcadores
    assert cadernos[0].nome_de_arquivo == "PoderExecutivo"


def test_cadernos_do_dia_com_edicao_de_dois_dias():
    # 07/01/1999: o caderno do município traz "1999/01/06_07" (a edição dos dias 6 e 7).
    marcadores = MARCADORES.replace("1999/11/30;XI-59;LEG. MUN.", "1999/11/29_30;XXIX-02;MUNIC&#205;PIO PMR")
    data, cadernos = cadernos_do_dia(marcadores)
    assert data == "1999/11/30" and len(cadernos) == 4
    assert cadernos[-1] == Caderno("MUNICÍPIO PMR", "XXIX-02", 2107, None)
    # Só a edição de dois dias no dia: a data é o dia da pasta.
    so_ela = MARCADORES.replace("1999/11/30;LXXVI-223", "1999/11/29_30;LXXVI-223")
    assert cadernos_do_dia(so_ela)[0] == "1999/11/30"
    # 01/06/1999: "1999/06/01_", sem o segundo dia.
    sublinhado = MARCADORES.replace("1999/11/30;XI-59", "1999/11/30_;XI-59")
    assert cadernos_do_dia(sublinhado)[1][-1].nome == "LEG. MUN."


def test_edicao_com_ponto_e_virgula_a_mais():
    # 13/08/1999: "1999/08/13;LXXVI;151;PODER EXECUTIVO".
    data, cadernos = cadernos_do_dia(MARCADORES.replace("1999/11/30;LXXVI-223;PODER EXECUTIVO",
                                                        "1999/11/30;LXXVI;223;PODER EXECUTIVO"))
    assert cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVI;223", 1969, 2000)


@pytest.mark.parametrize("nome", ["PODER EXECUTIVO", "Poder Executivo", "PODER EXCUTIVO", "P0DER EXECUTIVO",
                                  "PODER  EXECUTIVO."])
def test_caderno_pedido_tolera_erro_de_digitacao(nome):
    cadernos = [Caderno(nome, "LXXVI-1", 1, 10), Caderno("PODER LEGISLATIVO", "LXXVI-1", 11, 12),
                Caderno("PODER JUDICIARIO", "LXXVI-1", 13, None)]
    escolhido = caderno_pedido(cadernos, "PODER EXECUTIVO")
    assert (escolhido.primeira, escolhido.nome, escolhido.nome_de_arquivo) == (1, "PODER EXECUTIVO", "PoderExecutivo")
    assert caderno_pedido(cadernos, "PODER JUDICIÁRIO").primeira == 13


def test_caderno_pedido_nao_confunde_os_cadernos():
    cadernos = [Caderno("PODER LEGISLATIVO", "x", 1, 2), Caderno("PODER JUDICIÁRIO", "x", 3, None)]
    assert caderno_pedido(cadernos, "PODER EXECUTIVO") is None
    # Dois parecidos (nenhum igual): nenhum é escolhido.
    dois = [Caderno("PODER EXCUTIVO", "x", 1, 2), Caderno("PODER EXECUTIVOS", "x", 3, None)]
    assert caderno_pedido(dois, "PODER EXECUTIVO") is None


def test_data_dd_mm_aa_e_virgula_antes_do_caderno():
    # Setembro de 2001: "04/09/01;LXXVIII-167;PODER EXECUTIVO"; 22/02/2003: "LXXX-39,PODER EXECUTIVO".
    marcadores = (MARCADORES.replace("1999/11/30;", "30/11/99;")
                  .replace("30/11/99;LXXVI-223;PODER EXECUTIVO", "30/11/99;LXXVI-223,PODER EXECUTIVO"))
    data, cadernos = cadernos_do_dia(marcadores)
    assert data == "1999/11/30" and cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVI-223", 1969, 2000)
    assert cadernos_do_dia(MARCADORES.replace("1999/11/30;", "04/09/01;"))[0] == "2001/09/04"


def test_linha_fora_do_formato_nao_desalinha_os_cadernos():
    data, cadernos = cadernos_do_dia(MARCADORES.replace("1999/11/30;XI-59;LEG. MUN.", "SUPLEMENTO"))
    assert data == "1999/11/30" and [c.nome for c in cadernos][-1] == "SUPLEMENTO"
    assert cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVI-223", 1969, 2000)
    with pytest.raises(ErroAcervo, match="nenhum|legíveis"):
        cadernos_do_dia(MARCADORES.replace("1999/11/30;", "x;"))


def test_cadernos_do_dia_ilegiveis():
    with pytest.raises(ErroAcervo):
        cadernos_do_dia(MARCADORES.replace('"PagFis":"2107"', ""))


def test_imagem_da_resposta():
    resposta = '|<img id="DocumentoImg" src="cache/3272606241373/I0001990-2-0-001517-001244-002013-001651.JPG" />|'
    caminho, tamanho = imagem_da_resposta(resposta)
    assert caminho == "cache/3272606241373/I0001990-2-0-001517-001244-002013-001651.JPG"
    assert tamanho == (1651, 2013)  # o original, não o mostrado (1244 x 1517)
    with pytest.raises(ErroAcervo):
        imagem_da_resposta("179|error|500|...|")


def test_decretos_no_texto_so_os_titulos():
    texto = (
        "DECRETO Nº 21.878, DE 29 DE NOVEMBRO DE 1999.\n"
        "o estímulo de que trata o art. 11 do Decreto nº 19.085, de 29 de abril de 1996\n"
        "DECRETO Nº 2+.880, DE 29 DE NOVEMBRO DE 1999.\n"
        "DECRETO Nº 21.878, DE 29 DE NOVEMBRO DE 1999.\n"
    )
    assert decretos_no_texto(texto) == ["21.878", "2+.880"]


def test_url_do_acervo():
    assert Acervo.url("1999-11", 30, 1969) == (
        "https://acervo.sdoe.com.br/docreader/docreader.aspx?bib=DO_199911&pasta=Dia+30&pagfis=1969"
    )


def test_recusa_url_fora_do_acervo():
    with pytest.raises(ErroAcervo):
        Acervo()._abrir("https://exemplo.com/docreader/cache/1/I0001-2-0-1-1-1-1.JPG")


@pytest.mark.parametrize("mes", ["2004-01", "1915-12", "1999-13", "1999-1"])
def test_mes_fora_do_periodo_do_acervo(mes):
    with pytest.raises(argparse.ArgumentTypeError):
        _mes(mes)


@pytest.mark.parametrize("mes", ["1916-01", "1990-06", "2003-12"])
def test_mes_do_acervo(mes):
    assert _mes(mes) == mes


def test_imagem_confere_pagina_e_tamanho_original():
    caminho = "cache/1/I0001990-2-0-002013-001651-002013-001651.JPG"
    assert imagem_confere(caminho, 1990, (1651, 2013))
    assert not imagem_confere(caminho, 1991, (1651, 2013))  # o acervo devolveu outra página
    assert not imagem_confere("cache/1/I0001990-2-0-001517-001244-002013-001651.JPG", 1990, (1651, 2013))


# ----------------------------------------------------------------------------
# Download com o formulário do dia (rede falsa)
# ----------------------------------------------------------------------------


class AcervoDeRede(Acervo):
    """Imita o visualizador: o GET traz o formulário da página da URL; o POST do Timer1 devolve a
    imagem no tamanho de HiddenSize (reduzida no da janela). `trocar_pagina`: a resposta do
    formulário reaproveitado traz a página errada."""

    ORIGINAL = "1651x2013"

    def __init__(self, trocar_pagina: bool = False) -> None:
        super().__init__(pausa=0)
        self.gets: list[str] = []
        self.trocar_pagina = trocar_pagina

    def _texto(self, url, dados=None):
        if dados is None:
            self.gets.append(url)
            pagina = re.search(r"pagfis=(\d+)", url).group(1)
            return (f'<input type="hidden" name="__VIEWSTATE" value="v" />'
                    f'<input type="hidden" name="hPagFis" id="hPagFis" value="{pagina}" />')
        pagina = int(dados["hPagFis"])
        if self.trocar_pagina and str(pagina) not in url:
            pagina += 1
        tamanho = "002013-001651" if dados["HiddenSize"] == self.ORIGINAL else "000620-000508"
        return f"|cache/7/I{pagina:07d}-2-0-{tamanho}-002013-001651.JPG|"

    def _abrir(self, url, dados=None):
        assert "/docreader/cache/7/" in url
        return b"\xff\xd8" + url.encode()


def test_baixar_o_dia_com_um_formulario(tmp_path):
    acervo = AcervoDeRede()
    for pagina in (1969, 1970, 1971):
        acervo.baixar_pagina("1999-11", 30, pagina, tmp_path / f"p{pagina}.jpg")
        assert b"I%07d-2-0-002013-001651" % pagina in (tmp_path / f"p{pagina}.jpg").read_bytes()
    # A primeira página abre o formulário duas vezes (janela e original); as outras, nenhuma.
    assert len(acervo.gets) == 2 and all("pagfis=1969" in g for g in acervo.gets)
    acervo.baixar_pagina("1999-11", 26, 1729, tmp_path / "p1729.jpg")  # outro dia: formulário novo
    assert len(acervo.gets) == 4


def test_formulario_que_devolve_outra_pagina_e_trocado(tmp_path):
    acervo = AcervoDeRede(trocar_pagina=True)
    acervo.baixar_pagina("1999-11", 30, 1969, tmp_path / "p1969.jpg")
    acervo.baixar_pagina("1999-11", 30, 1970, tmp_path / "p1970.jpg")
    assert b"I0001970-" in (tmp_path / "p1970.jpg").read_bytes()  # não gravou a 1971 no lugar
    assert len(acervo.gets) == 4  # a 1970 foi aberta do zero


# ----------------------------------------------------------------------------
# Um mês com OCR (acervo e OCR falsos)
# ----------------------------------------------------------------------------


def _jpeg() -> bytes:
    import io

    from PIL import Image

    saida = io.BytesIO()
    Image.new("L", (40, 48), 230).save(saida, "JPEG")
    return saida.getvalue()


class AcervoDoMes(Acervo):
    """Dois dias (29 e 30), três páginas cada; `falhar_em`: página cujo download falha."""

    PRIMEIRA = {29: 1900, 30: 1969}

    def __init__(self, falhar_em: int | None = None) -> None:
        super().__init__(pausa=0)
        self.falhar_em = falhar_em
        self.baixadas: list[int] = []

    def dias(self, mes):
        return [29, 30]

    def cadernos(self, mes, dia):
        p = self.PRIMEIRA[dia]
        return f"1999/11/{dia}", [Caderno("PODER EXECUTIVO", "LXXVI", p, p + 2), Caderno("PODER LEGISLATIVO", "LXXVI", p + 3, None)]

    def baixar_pagina(self, mes, dia, pagina, destino):
        if pagina == self.falhar_em:
            raise ErroAcervo(f"página {pagina}: a resposta não traz a imagem da página")
        self.baixadas.append(pagina)
        destino.write_bytes(_jpeg())


class LeitorFalso:
    """A página do meio de cada dia tem um decreto com um CNPJ que o OCR da página lê errado."""

    def __init__(self) -> None:
        self.fase_1_lidas: list[int] = []
        self.fase_2_lidas: list[int] = []

    def fase_1(self, caminho, pagina):
        from ferramentas.acervo_ocr import LeituraDaPagina, Linha, Palavra

        self.fase_1_lidas.append(pagina)
        textos = ["texto corrido"]
        if pagina in (1901, 1970):
            textos = [f"DECRETO Nº {pagina + 20000}, DE 29 DE NOVEMBRO DE 1999.",
                      "Art. 1º Fica concedido à empresa X, CNPJ nº 03.095.118/0001-38, o estímulo"]
        linhas = tuple(Linha(i, 100, 100 + 30 * i, 900, 120 + 30 * i, t) for i, t in enumerate(textos))
        texto = "\n".join(textos)
        palavras = tuple(Palavra(lin.x0, lin.y0, lin.x1, lin.y1, lin.texto) for lin in linhas)
        return LeituraDaPagina(pagina, texto, linhas, 2000, 1600, caminho, palavras)

    def fase_2(self, caminho, linhas):
        self.fase_2_lidas.append(int(caminho.stem[1:]))
        return {linha.ordem: ["CNPJ nº 03.095.118/0001-39"] * 6 for linha in linhas}


def test_mes_com_ocr_em_paralelo_e_reaproveitado(tmp_path):
    from ferramentas.acervo_ocr import gravar_csv_do_mes

    acervo, leitor = AcervoDoMes(), LeitorFalso()
    resultado = processar_mes(acervo, "1999-11", tmp_path, leitor=leitor)
    assert resultado.dias == ["1999/11/29", "1999/11/30"] and (resultado.paginas, resultado.baixadas) == (6, 6)
    assert sorted(leitor.fase_1_lidas) == [1900, 1901, 1902, 1969, 1970, 1971]
    assert sorted(leitor.fase_2_lidas) == [1901, 1970]  # a seguinte não tem número para reler
    assert resultado.decretos == {"1999/11/29": ["21901"], "1999/11/30": ["21970"]}
    assert (resultado.conferidos, resultado.corrigidos, resultado.a_revisar) == (0, 2, 0)
    for nome in ("19991129_PoderExecutivo", "19991130_PoderExecutivo"):
        assert {(tmp_path / f"{nome}{fim}").exists() for fim in (".pdf", ".txt", ".conferencia.json")} == {True}
    csv = (tmp_path / "conferencia.csv").read_text(encoding="utf-8-sig").splitlines()
    assert resultado.conferencia == tmp_path / "conferencia.csv" and len(csv) == 3
    assert csv[1].startswith("1999/11/29;1901;21901;CNPJ;03.095.118/0001-38;03.095.118/0001-39;corrigido")
    import pymupdf

    with pymupdf.open(tmp_path / "19991130_PoderExecutivo.pdf") as pdf:
        assert pdf.page_count == 3 and "DECRETO" in pdf[1].get_text()  # as páginas na ordem
        assert [img[-1] for img in pdf[1].get_images()] == ["DCTDecode"]  # o JPEG original, sem recomprimir

    # De novo: nada a baixar nem a ler; o resultado é o mesmo.
    leitor2 = LeitorFalso()
    de_novo = processar_mes(acervo, "1999-11", tmp_path, leitor=leitor2)
    assert (de_novo.baixadas, leitor2.fase_1_lidas, de_novo.corrigidos) == (0, [], 2)
    assert gravar_csv_do_mes(tmp_path, tmp_path / "outro.csv").a_revisar == 0


def test_pagina_ja_baixada_no_meio_do_dia_fica_na_ordem(tmp_path):
    pasta = tmp_path / "19991130_PoderExecutivo"
    pasta.mkdir()
    (pasta / "p1970.jpg").write_bytes(_jpeg())  # a do meio já estava lá
    leitor = LeitorFalso()
    processar_mes(AcervoDoMes(), "1999-11", tmp_path, dias=[30], leitor=leitor)
    import pymupdf

    with pymupdf.open(tmp_path / "19991130_PoderExecutivo.pdf") as pdf:
        assert "DECRETO" in pdf[1].get_text() and "DECRETO" not in pdf[0].get_text()


def test_erro_no_meio_do_mes_termina_o_ocr_dos_dias_ja_baixados(tmp_path):
    leitor = LeitorFalso()
    with pytest.raises(ErroAcervo, match="1970"):
        processar_mes(AcervoDoMes(falhar_em=1970), "1999-11", tmp_path, leitor=leitor)
    assert (tmp_path / "19991129_PoderExecutivo.conferencia.json").exists()
    assert not (tmp_path / "19991130_PoderExecutivo.pdf").exists()


class LeitorQueEsgota(LeitorFalso):
    """`esgotar`: página -> quantas vezes ela passa do tempo; `quebrar`: página com erro do Tesseract."""

    def __init__(self, esgotar: dict[int, int] | None = None, quebrar: int | None = None) -> None:
        super().__init__()
        self.esgotar = dict(esgotar or {})
        self.quebrar = quebrar
        self.limites: list[tuple[int, int]] = []

    def fase_1(self, caminho, pagina, timeout=120):
        from ferramentas.acervo_ocr import ErroOcrDoAcervo, TempoEsgotado

        self.limites.append((pagina, timeout))
        if self.esgotar.get(pagina):
            self.esgotar[pagina] -= 1
            raise TempoEsgotado(f"página {pagina}: o Tesseract falhou (Tesseract process timeout)")
        if pagina == self.quebrar:
            raise ErroOcrDoAcervo(f"página {pagina}: o Tesseract falhou (erro)")
        return super().fase_1(caminho, pagina)


def test_download_anota_os_dias_completos_e_o_ocr_so_le_a_pasta(tmp_path):
    resultado = baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    assert (resultado.dias, resultado.paginas, resultado.baixadas) == (["1999/11/29", "1999/11/30"], 6, 6)
    assert not list(tmp_path.glob("*.pdf"))  # o download não faz OCR
    assert [d.data for d in dias_baixados(tmp_path)] == ["1999/11/29", "1999/11/30"]
    assert dias_sem_ocr(tmp_path) == ["1999/11/29", "1999/11/30"]
    # O OCR não precisa do acervo (nem da rede): só da pasta.
    lido = fazer_ocr_do_mes(tmp_path, leitor=LeitorFalso())
    assert lido.dias == ["1999/11/29", "1999/11/30"] and lido.paginas == 6 and lido.corrigidos == 2
    assert dias_sem_ocr(tmp_path) == [] and lido.conferencia == tmp_path / "conferencia.csv"


def test_ocr_do_mes_de_novo_mantem_a_conferencia_humana(tmp_path):
    from ferramentas import acervo_ocr

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    assert fazer_ocr_do_mes(tmp_path, leitor=LeitorQueEsgota(esgotar={1902: 2})).a_revisar == 1
    arquivo = tmp_path / "19991129_PoderExecutivo.conferencia.json"
    itens = acervo_ocr.ler_conferencia_do_dia(arquivo)
    [chave] = [c for c, i in zip(acervo_ocr.chaves(itens), itens, strict=True) if i.a_revisar]
    acervo_ocr.gravar_decisoes(tmp_path, {chave: {"conferido": "conferido na imagem", "nota": "", "quando": "x"}})
    # Editado à mão no Excel: o OCR do mês guarda uma cópia antes de refazer o CSV, e avisa.
    csv_do_mes = tmp_path / "conferencia.csv"
    csv_do_mes.write_text(csv_do_mes.read_text(encoding="utf-8-sig") + "colado;à;mão\n", encoding="utf-8-sig")
    de_novo = fazer_ocr_do_mes(tmp_path, leitor=LeitorFalso())  # reaproveitado: nada lido
    assert (de_novo.a_revisar, de_novo.revisados) == (0, 1)
    assert "revisado;" in csv_do_mes.read_text(encoding="utf-8-sig")
    [copia] = tmp_path.glob("conferencia_editado_*.csv")
    assert "colado" in copia.read_text(encoding="utf-8-sig") and "editado à mão" in de_novo.avisos[0]
    # Decisões ilegíveis: o OCR segue, com aviso, sem apagar o arquivo.
    (tmp_path / acervo_ocr.NOME_DAS_DECISOES).write_text("{quebrado", encoding="utf-8")
    ilegivel = fazer_ocr_do_mes(tmp_path, leitor=LeitorFalso())
    assert ilegivel.a_revisar == 1 and "conferência humana não aplicada" in ilegivel.avisos[0]
    assert (tmp_path / acervo_ocr.NOME_DAS_DECISOES).read_text(encoding="utf-8") == "{quebrado"


def test_erro_no_download_guarda_o_que_ja_veio(tmp_path):
    resultado = ResultadoDoMes()
    with pytest.raises(ErroAcervo, match="1970"):
        baixar_mes(AcervoDoMes(falhar_em=1970), "1999-11", tmp_path, resultado=resultado)
    assert (resultado.dias, resultado.paginas, resultado.baixadas) == (["1999/11/29"], 3, 4)
    assert [d.data for d in dias_baixados(tmp_path)] == ["1999/11/29"]  # o dia 30 não está completo


def test_pagina_que_passa_do_tempo_e_lida_de_novo_sozinha_no_fim(tmp_path):
    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    leitor = LeitorQueEsgota(esgotar={1901: 1})
    resultado = fazer_ocr_do_mes(tmp_path, leitor=leitor)
    assert not resultado.ocr_pendente and resultado.decretos == {"1999/11/29": ["21901"], "1999/11/30": ["21970"]}
    assert leitor.limites[-1] == (1901, 300)  # a nova tentativa, por último, com o limite maior
    assert {p for p, limite in leitor.limites if limite == 300} == {1901}


def test_pagina_que_passa_do_tempo_duas_vezes_fica_sem_texto_e_a_revisar(tmp_path):
    import pymupdf

    from ferramentas.acervo_ocr import PAGINA, ler_conferencia_do_dia

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    resultado = fazer_ocr_do_mes(tmp_path, leitor=LeitorQueEsgota(esgotar={1902: 2}))
    assert not resultado.ocr_pendente and resultado.paginas_sem_ocr == 1
    assert resultado.a_revisar == 1 and "a página 1902 ficou sem OCR" in resultado.avisos[0]
    with pymupdf.open(tmp_path / "19991129_PoderExecutivo.pdf") as pdf:
        assert pdf.page_count == 3 and pdf[2].get_text() == "" and pdf[2].get_images()
    itens = ler_conferencia_do_dia(tmp_path / "19991129_PoderExecutivo.conferencia.json")
    assert [(i.pagina, i.tipo, i.situacao) for i in itens if i.tipo == PAGINA] == [(1902, PAGINA, "revisar")]
    assert ";PÁGINA;" in (tmp_path / "conferencia.csv").read_text(encoding="utf-8-sig")
    assert dias_sem_ocr(tmp_path) == []  # o dia está feito (a página fica para a revisão na imagem)


def test_erro_do_ocr_num_dia_nao_para_os_outros_e_fica_pendente(tmp_path):
    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    resultado = fazer_ocr_do_mes(tmp_path, leitor=LeitorQueEsgota(quebrar=1900))
    assert list(resultado.ocr_pendente) == ["1999/11/29"] and "1900" in resultado.ocr_pendente["1999/11/29"]
    assert list(resultado.decretos) == ["1999/11/30"]
    assert dias_sem_ocr(tmp_path) == ["1999/11/29"]
    # Da próxima vez, só o dia pendente é lido.
    leitor = LeitorFalso()
    de_novo = fazer_ocr_do_mes(tmp_path, leitor=leitor)
    assert sorted(leitor.fase_1_lidas) == [1900, 1901, 1902] and not de_novo.ocr_pendente
    assert sorted(de_novo.decretos) == ["1999/11/29", "1999/11/30"]


def test_sem_tesseract_os_dias_ficam_pendentes(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from ferramentas import acervo_ocr

    @contextmanager
    def sem_tesseract(cfg):
        raise acervo_ocr.ErroOcrDoAcervo("Tesseract não encontrado")
        yield

    monkeypatch.setattr(acervo_ocr, "abrir_leitor", sem_tesseract)
    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    resultado = fazer_ocr_do_mes(tmp_path)
    assert resultado.ocr_pendente == {"1999/11/29": "Tesseract não encontrado", "1999/11/30": "Tesseract não encontrado"}


def test_lista_de_dias_ilegivel(tmp_path):
    (tmp_path / NOME_DOS_DIAS).write_text("{}", encoding="utf-8")
    with pytest.raises(OSError, match="ilegível"):
        dias_baixados(tmp_path)


def test_mes_sem_ocr_nao_le_nada(tmp_path):
    resultado = processar_mes(AcervoDoMes(), "1999-11", tmp_path, ocr=False, leitor=LeitorFalso())
    assert resultado.baixadas == 6 and resultado.conferencia is None and not list(tmp_path.glob("*.pdf"))


def test_erro_do_servidor_do_acervo_diz_que_e_do_site(monkeypatch):
    import io
    import urllib.error

    import acervo_sdoe

    pagina = b"<html><head><title>The current identity (IIS APPPOOL\\DefaultAppPool) does not have write access</title>"
    acervo = Acervo()
    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)

    def abrir(pedido, timeout):
        raise urllib.error.HTTPError(pedido.full_url, 500, "Internal Server Error", {}, io.BytesIO(pagina))

    monkeypatch.setattr(acervo._opener, "open", abrir)
    with pytest.raises(acervo_sdoe.SiteForaDoAr,
                       match=r"erro HTTP 500: The current identity .* não do lote: tente mais tarde \(em 4 tentativas\)"):
        acervo.dias("1999-11")
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE)


class AcervoComCadernoUnico(AcervoDoMes):
    """O dia 29 só tem o Poder Executivo (como em 15/06/2001): o fim vem do dia 30."""

    def cadernos(self, mes, dia):
        if dia == 29:
            return "1999/11/29", [Caderno("PODER EXECUTIVO", "LXXVI", 1966, None)]
        return super().cadernos(mes, dia)


def test_ultimo_caderno_do_dia_termina_antes_do_dia_seguinte(tmp_path):
    resultado = processar_mes(AcervoComCadernoUnico(), "1999-11", tmp_path, ocr=False)
    assert resultado.dias == ["1999/11/29", "1999/11/30"] and not resultado.avisos
    assert sorted(p.name for p in (tmp_path / "19991129_PoderExecutivo").iterdir()) == ["p1966.jpg", "p1967.jpg",
                                                                                       "p1968.jpg"]


def test_ultimo_caderno_no_ultimo_dia_do_mes_e_pulado(tmp_path):
    class SoNoDia30(AcervoDoMes):
        def cadernos(self, mes, dia):
            return "1999/11/30", [Caderno("PODER EXECUTIVO", "LXXVI", 1969, None)]

    resultado = processar_mes(SoNoDia30(), "1999-11", tmp_path, dias=[30], ocr=False)
    assert resultado.dias == [] and "último caderno do dia" in resultado.avisos[0]


# 26/07/2001, como o acervo mostra: o Poder Executivo foi digitalizado depois do fim do mês.
MARCADORES_FORA_DE_ORDEM = """
<table id="MarcadorRadGrid_ctl00"><tbody>
<tr class="rgRow" id="r0"><td>2001/07/26;LXXVIII-139;PODER EXECUTIVO</td></tr>
<tr class="rgAltRow" id="r1"><td>2001/07/26;LXXVIII-139;PODER LEGISLATIVO</td></tr>
<tr class="rgRow" id="r2"><td>2001/07/26;LXXVIII-139;PODER JUDICI&#193;RIO</td></tr>
<tr class="rgAltRow" id="r3"><td>2001/07/26;XIII-80;SUPL.LEG.MUNICIPAL</td></tr>
</tbody></table>
"_clientKeyValues":{"0":{"PagFis":"1755"},"1":{"PagFis":"1346"},"2":{"PagFis":"1347"},"3":{"PagFis":"1413"}},"_x":1
"""


def test_caderno_digitalizado_fora_de_ordem_fica_sem_fim_e_marcado():
    data, cadernos = cadernos_do_dia(MARCADORES_FORA_DE_ORDEM)
    assert data == "2001/07/26"
    assert cadernos[0] == Caderno("PODER EXECUTIVO", "LXXVIII-139", 1755, None, fora_de_ordem=True)
    assert [(c.primeira, c.ultima, c.fora_de_ordem) for c in cadernos[1:]] == [
        (1346, 1346, False), (1347, 1412, False), (1413, None, False)]


def test_o_fim_e_o_primeiro_inicio_maior_entre_os_seguintes():
    # O caderno de antes do fora de ordem não vai até ele (seria 1300 a 1754), e sim até o seguinte.
    marcadores = (MARCADORES_FORA_DE_ORDEM.replace('"0":{"PagFis":"1755"}', '"0":{"PagFis":"1300"}')
                  .replace('"1":{"PagFis":"1346"}', '"1":{"PagFis":"1755"}'))
    cadernos = cadernos_do_dia(marcadores)[1]
    assert (cadernos[0].ultima, cadernos[0].fora_de_ordem) == (1346, False)
    assert (cadernos[1].ultima, cadernos[1].fora_de_ordem) == (None, True)


class PastaDoDia26:
    """A pasta "Dia 26" de 2001-07 no acervo: 80 páginas, 1755 a 1766 e depois 1346 a 1413."""

    PAGINAS = [*range(1755, 1767), *range(1346, 1414)]

    def __init__(self, abre: int = 1755) -> None:
        self.abre = abre
        self.posicoes: list[int] = []

    def __call__(self, url, dados=None):
        assert "pasta=Dia+26" in url
        if dados is None:
            return (f'<input type="hidden" name="hPagFis" id="hPagFis" value="{self.abre}" />'
                    f'<span id="PagTotalLbl" title="Total de páginas na pasta">/{len(self.PAGINAS)}</span>')
        posicao = int(dados["PagAtualTxt"])
        assert dados["__EVENTTARGET"] == "PagAtualTxt" and 2 <= posicao <= len(self.PAGINAS)
        self.posicoes.append(posicao)
        return f'<input type="hidden" name="hPagFis" id="hPagFis" value="{self.PAGINAS[posicao - 1]}" />'


def test_fim_pela_pasta_acha_o_fim_do_caderno_fora_de_ordem(monkeypatch):
    acervo, pasta = Acervo(pausa=0), PastaDoDia26()
    monkeypatch.setattr(acervo, "_texto", pasta)
    caderno = Caderno("PODER EXECUTIVO", "LXXVIII-139", 1755, None, fora_de_ordem=True)
    assert acervo.fim_pela_pasta("2001-07", 26, caderno).ultima == 1766
    assert len(pasta.posicoes) <= 7  # busca binária, não página por página


def test_fim_pela_pasta_sem_o_caderno_abrindo_a_pasta_fica_sem_fim(monkeypatch):
    acervo = Acervo(pausa=0)
    monkeypatch.setattr(acervo, "_texto", PastaDoDia26(abre=1346))
    caderno = Caderno("PODER EXECUTIVO", "LXXVIII-139", 1755, None, fora_de_ordem=True)
    assert acervo.fim_pela_pasta("2001-07", 26, caderno) == caderno


class AcervoForaDeOrdem(AcervoDoMes):
    """O Poder Executivo do dia 29 vem depois dos outros cadernos (como em 26/07/2001)."""

    def __init__(self, fim: int | None = 1998) -> None:
        super().__init__()
        self.fim = fim

    def cadernos(self, mes, dia):
        if dia == 29:
            return "1999/11/29", [Caderno("PODER EXECUTIVO", "LXXVI", 1996, None, fora_de_ordem=True),
                                  Caderno("PODER LEGISLATIVO", "LXXVI", 1900, None)]
        return super().cadernos(mes, dia)

    def fim_pela_pasta(self, mes, dia, caderno):
        return Caderno(caderno.nome, caderno.edicao, caderno.primeira, self.fim, True)


def test_caderno_fora_de_ordem_e_baixado_com_o_fim_da_pasta(tmp_path):
    resultado = processar_mes(AcervoForaDeOrdem(), "1999-11", tmp_path, ocr=False)
    assert resultado.dias == ["1999/11/29", "1999/11/30"] and not resultado.avisos
    assert sorted(p.name for p in (tmp_path / "19991129_PoderExecutivo").iterdir()) == ["p1996.jpg", "p1997.jpg",
                                                                                       "p1998.jpg"]


def test_caderno_fora_de_ordem_sem_fim_e_pulado_sem_parar_o_mes(tmp_path):
    resultado = processar_mes(AcervoForaDeOrdem(fim=None), "1999-11", tmp_path, ocr=False)
    assert resultado.dias == ["1999/11/30"]
    assert "fora de ordem no acervo (começa na página 1996)" in resultado.avisos[0]


def test_caderno_com_fim_antes_do_comeco_e_pulado_sem_parar_o_mes(tmp_path):
    # 22/12/2026: "páginas 1755 a 1345 (0 a baixar)" e a lista vazia derrubou a rodada (IndexError).
    class FimAntes(AcervoDoMes):
        def cadernos(self, mes, dia):
            if dia == 29:
                return "1999/11/29", [Caderno("PODER EXECUTIVO", "LXXVI", 1755, 1345)]
            return super().cadernos(mes, dia)

    resultado = processar_mes(FimAntes(), "1999-11", tmp_path, ocr=False)
    assert resultado.dias == ["1999/11/30"] and "páginas 1755 a 1345 no acervo; pulado" in resultado.avisos[0]


def test_resposta_sem_marcadores_e_pedida_de_novo(monkeypatch):
    acervo, respostas = Acervo(pausa=0), [ErroAcervo("marcadores do dia ilegíveis (0 linhas, 0 legíveis, 0 páginas)")]

    def cadernos(mes, dia):
        if respostas:
            raise respostas.pop()
        return "1999/11/30", [Caderno("PODER EXECUTIVO", "x", 1, None)]

    monkeypatch.setattr(acervo, "_cadernos", cadernos)
    assert acervo.cadernos("1999-11", 30)[0] == "1999/11/30"
    # Outro erro de marcador (o formato) não é pedido de novo.
    respostas.append(ErroAcervo("marcadores do dia ilegíveis (4 linhas, 0 legíveis, 4 páginas)"))
    with pytest.raises(ErroAcervo):
        acervo.cadernos("1999-11", 30)


def test_com_o_prazo_vencido_nenhum_dia_comeca_e_todos_ficam_pendentes(tmp_path):
    from datetime import datetime, timedelta

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    leitor = LeitorFalso()
    resultado = fazer_ocr_do_mes(tmp_path, leitor=leitor, prazo=datetime.now() - timedelta(seconds=1))
    assert leitor.fase_1_lidas == []
    assert list(resultado.ocr_pendente) == ["1999/11/29", "1999/11/30"]
    assert "limite de tempo" in resultado.ocr_pendente["1999/11/29"]
    assert dias_sem_ocr(tmp_path) == ["1999/11/29", "1999/11/30"]
    # Um aviso só para o mês, não um por dia (a notificação de 18/12/2026 teve 130 linhas assim).
    assert [a for a in resultado.avisos if "limite de tempo" in a] == [
        f"2 dia(s) sem OCR (1999/11/29 a 1999/11/30): {acervo_sdoe_motivo(resultado)}; refeitos na próxima vez, "
        "sem baixar de novo"]


def test_prazo_que_vence_no_meio_termina_o_dia_lido_e_deixa_o_resto(tmp_path, monkeypatch):
    from datetime import datetime

    import acervo_sdoe

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    # Não vencido no começo; vence ao decidir se começa o segundo dia.
    consultas = iter([False, True])
    monkeypatch.setattr(acervo_sdoe, "passou_do_prazo", lambda prazo: next(consultas, True))
    leitor = LeitorFalso()
    resultado = fazer_ocr_do_mes(tmp_path, leitor=leitor, prazo=datetime(2026, 12, 15, 5, 0))
    assert sorted(leitor.fase_1_lidas) == [1900, 1901, 1902]  # só o primeiro dia
    assert list(resultado.decretos) == ["1999/11/29"] and list(resultado.ocr_pendente) == ["1999/11/30"]
    assert "limite de tempo (15/12 05:00)" in resultado.ocr_pendente["1999/11/30"]
    assert [a for a in resultado.avisos if "limite de tempo" in a] == [
        "1 dia(s) sem OCR (1999/11/30): a rodada chegou ao limite de tempo (15/12 05:00); refeitos na próxima vez, "
        "sem baixar de novo"]
    # Na vez seguinte, sem prazo, só o dia que faltou é lido.
    monkeypatch.undo()
    leitor = LeitorFalso()
    de_novo = fazer_ocr_do_mes(tmp_path, leitor=leitor)
    assert sorted(leitor.fase_1_lidas) == [1969, 1970, 1971] and not de_novo.ocr_pendente


def test_sem_prazo_le_todos_os_dias(tmp_path):
    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    resultado = fazer_ocr_do_mes(tmp_path, leitor=LeitorFalso(), prazo=None)
    assert not resultado.ocr_pendente and len(resultado.decretos) == 2


# ----------------------------------------------------------------------------
# Correções da rodada de 16/12/2026 (issue do download automático)
# ----------------------------------------------------------------------------


def _conexao_caida(pedido, timeout):
    import http.client
    import urllib.error

    raise urllib.error.URLError(http.client.RemoteDisconnected("Remote end closed connection without response"))


class _Resposta:
    status = 200

    def __init__(self, corpo: bytes) -> None:
        self.corpo = corpo

    def read(self, limite):
        return self.corpo

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_conexao_que_cai_e_pedida_de_novo(monkeypatch):
    import acervo_sdoe

    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)
    acervo, respostas = Acervo(pausa=0), [_conexao_caida, _conexao_caida]

    def abrir(pedido, timeout):
        if respostas:
            return respostas.pop()(pedido, timeout)
        return _Resposta(ARVORE.encode())

    monkeypatch.setattr(acervo._opener, "open", abrir)
    assert acervo.dias("1999-06") == [4, 5, 30]
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE[:2])


def test_conexao_que_nunca_volta_vira_erro_de_rede_depois_das_tentativas(monkeypatch, tmp_path):
    import acervo_sdoe

    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)
    acervo = Acervo(pausa=0)
    monkeypatch.setattr(acervo._opener, "open", _conexao_caida)
    with pytest.raises(acervo_sdoe.ErroDeRede, match=r"não respondeu em 4 tentativas .*Remote end closed"):
        acervo.dias("1999-06")
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE)
    # Na página, as tentativas não se multiplicam: a do download da página não repete o erro de rede.
    pausas.clear()
    with pytest.raises(acervo_sdoe.ErroDeRede, match="página 1969"):
        acervo.baixar_pagina("1999-06", 30, 1969, tmp_path / "p1969.jpg")
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE)


def test_erro_que_nao_e_de_conexao_nao_e_pedido_de_novo(monkeypatch):
    import ssl
    import urllib.error

    import acervo_sdoe

    monkeypatch.setattr(acervo_sdoe.time, "sleep", lambda s: pytest.fail("não devia esperar"))
    acervo = Acervo(pausa=0)

    def certificado_recusado(pedido, timeout):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed"))

    monkeypatch.setattr(acervo._opener, "open", certificado_recusado)
    with pytest.raises(urllib.error.URLError):
        acervo.dias("1999-06")


class AcervoQueCai(AcervoDoMes):
    """Depois do primeiro download do mês, qualquer consulta de dia ou caderno cai."""

    def __init__(self) -> None:
        super().__init__()
        self.consultas = 0
        self.caido = False

    def dias(self, mes):
        self.consultas += 1
        return super().dias(mes)

    def cadernos(self, mes, dia):
        if self.caido:
            raise ErroAcervo("o acervo não respondeu em 4 tentativas (Remote end closed connection)")
        return super().cadernos(mes, dia)


def test_dia_ja_baixado_nao_e_consultado_de_novo(tmp_path):
    import json

    acervo = AcervoQueCai()
    baixar_mes(acervo, "1999-11", tmp_path)
    assert {d["pasta"] for d in json.loads((tmp_path / NOME_DOS_DIAS).read_text("utf-8"))["dias"]} == {29, 30}
    acervo.caido, acervo.baixadas = True, []
    # 1999-06 e 1999-07 em 16/12/2026: tudo já baixado, e a conexão caiu na consulta dos cadernos.
    resultado = baixar_mes(acervo, "1999-11", tmp_path)
    assert (resultado.dias, resultado.paginas, resultado.baixadas) == (["1999/11/29", "1999/11/30"], 6, 0)
    assert acervo.baixadas == []
    # Faltando uma página, o dia é consultado (e aqui a conexão cai).
    (tmp_path / "19991130_PoderExecutivo" / "p1970.jpg").unlink()
    with pytest.raises(ErroAcervo, match="não respondeu"):
        baixar_mes(acervo, "1999-11", tmp_path)


def test_dia_anotado_antes_da_pasta_no_json_tambem_e_pulado(tmp_path):
    import json

    acervo = AcervoQueCai()
    baixar_mes(acervo, "1999-11", tmp_path)
    arquivo = tmp_path / NOME_DOS_DIAS
    dados = json.loads(arquivo.read_text("utf-8"))
    for dia in dados["dias"]:
        del dia["pasta"]  # como as anotações de antes de 16/12/2026
    arquivo.write_text(json.dumps(dados), encoding="utf-8")
    acervo.caido = True
    assert baixar_mes(acervo, "1999-11", tmp_path).dias == ["1999/11/29", "1999/11/30"]


def test_processos_do_ocr(monkeypatch):
    import acervo_sdoe

    monkeypatch.setattr(acervo_sdoe.os, "cpu_count", lambda: 8)
    assert acervo_sdoe.processos_do_ocr() == 4 and acervo_sdoe.processos_do_ocr(3) == 3
    monkeypatch.setattr(acervo_sdoe.os, "cpu_count", lambda: 1)
    assert acervo_sdoe.processos_do_ocr() == 1
    monkeypatch.setattr(acervo_sdoe.os, "cpu_count", lambda: None)
    assert acervo_sdoe.processos_do_ocr() == 1


class LeitorQueContaOsParalelos(LeitorQueEsgota):
    """Guarda quantas fases 1 rodam ao mesmo tempo (cada uma espera um pouco)."""

    def __init__(self, esgotar=None) -> None:
        import threading

        super().__init__(esgotar)
        self._trava = threading.Lock()
        self.agora = 0
        self.picos: list[tuple[int, int]] = []  # (página, quantas rodavam com ela)

    def fase_1(self, caminho, pagina, timeout=120):
        import time

        with self._trava:
            self.agora += 1
            self.picos.append((pagina, self.agora))
        try:
            time.sleep(0.02)
            return super().fase_1(caminho, pagina, timeout)
        finally:
            with self._trava:
                self.agora -= 1


def test_paginas_que_passam_do_tempo_reduzem_o_ocr_e_sao_relidas_em_paralelo(tmp_path):
    from dbf_cepe.config import ConfiguracaoOcr

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    # O dia 29 inteiro passa do tempo na primeira vez (o PC não dá conta de 4 por vez).
    leitor = LeitorQueContaOsParalelos(esgotar={1900: 1, 1901: 1, 1902: 1})
    resultado = fazer_ocr_do_mes(tmp_path, leitor=leitor, cfg_ocr=ConfiguracaoOcr(processos=4))
    assert not resultado.ocr_pendente and sorted(resultado.decretos) == ["1999/11/29", "1999/11/30"]
    # Um aviso só, para o mês (antes, uma linha por dia).
    assert resultado.avisos == ["3 página(s) de 1 dia(s) passaram do tempo do OCR e foram lidas de novo no fim; "
                                "o OCR terminou com 2 de 4 página(s) por vez (OCR_PROCESSOS no .env)"]
    relidas = [p for p, limite in leitor.limites if limite == 300]
    assert sorted(relidas) == [1900, 1901, 1902]
    # A releitura respeita o limite reduzido (2 por vez); a primeira leitura, o de 4.
    assert max(n for p, n in leitor.picos[-3:]) <= 2
    assert max(n for _, n in leitor.picos) <= 4


def test_uma_pagina_so_que_passa_do_tempo_nao_reduz_o_ocr(tmp_path):
    from dbf_cepe.config import ConfiguracaoOcr

    baixar_mes(AcervoDoMes(), "1999-11", tmp_path)
    resultado = fazer_ocr_do_mes(tmp_path, leitor=LeitorQueEsgota(esgotar={1901: 1}), cfg_ocr=ConfiguracaoOcr(processos=4))
    assert resultado.avisos == ["1 página(s) de 1 dia(s) passaram do tempo do OCR e foram lidas de novo no fim; "
                                "o OCR terminou com 4 de 4 página(s) por vez (OCR_PROCESSOS no .env)"]


def test_vagas_do_ocr_so_diminuem_ate_um():
    from acervo_sdoe import _Vagas

    vagas = _Vagas(5)
    assert vagas.reduzir() and vagas.maximo == 2
    assert vagas.reduzir() and vagas.maximo == 1
    assert not vagas.reduzir() and vagas.maximo == 1
    with vagas.vaga():
        pass


# ----------------------------------------------------------------------------
# Correções da rodada de 17/12/2026: o acervo respondeu 503 o dia todo
# ----------------------------------------------------------------------------


def _erro_http(codigo: int, cabecalhos: dict | None = None):
    import io
    import urllib.error

    def abrir(pedido, timeout):
        raise urllib.error.HTTPError(pedido.full_url, codigo, "Service Unavailable", cabecalhos or {},
                                     io.BytesIO(b"<html><title>Service Unavailable</title></html>"))
    return abrir


def test_servidor_fora_do_ar_por_pouco_tempo_e_pedido_de_novo(monkeypatch):
    import acervo_sdoe

    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)
    acervo, respostas = Acervo(pausa=0), [_erro_http(503), _erro_http(502)]

    def abrir(pedido, timeout):
        if respostas:
            return respostas.pop()(pedido, timeout)
        return _Resposta(ARVORE.encode())

    monkeypatch.setattr(acervo._opener, "open", abrir)
    assert acervo.dias("1999-06") == [4, 5, 30]
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE[:2])


def test_servidor_que_continua_fora_do_ar_vira_site_fora_do_ar(monkeypatch, tmp_path):
    import acervo_sdoe

    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)
    acervo = Acervo(pausa=0)
    monkeypatch.setattr(acervo._opener, "open", _erro_http(503))
    with pytest.raises(acervo_sdoe.SiteForaDoAr, match=r"erro HTTP 503: Service Unavailable.* \(em 4 tentativas\)"):
        acervo.dias("1999-09")
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE)
    # Também no download da página, que mantém o tipo do erro (o lote para a rodada com ele).
    pausas.clear()
    with pytest.raises(acervo_sdoe.SiteForaDoAr, match="página 1969"):
        acervo.baixar_pagina("1999-09", 30, 1969, tmp_path / "p1969.jpg")
    assert pausas == list(acervo_sdoe.PAUSAS_DA_REDE)


def test_retry_after_do_site_e_respeitado_ate_o_limite(monkeypatch):
    import acervo_sdoe

    pausas: list[float] = []
    monkeypatch.setattr(acervo_sdoe.time, "sleep", pausas.append)
    acervo = Acervo(pausa=0)
    respostas = [_erro_http(503, {"Retry-After": "86400"}), _erro_http(503, {"Retry-After": "120"})]

    def abrir(pedido, timeout):
        if respostas:
            return respostas.pop()(pedido, timeout)
        return _Resposta(ARVORE.encode())

    monkeypatch.setattr(acervo._opener, "open", abrir)
    assert acervo.dias("1999-06") == [4, 5, 30]
    # 120 s pedidos pelo site (mais que a primeira pausa); um dia inteiro vira ESPERA_MAXIMA.
    assert pausas == [120, acervo_sdoe.ESPERA_MAXIMA]


def test_erro_do_cliente_nao_e_pedido_de_novo(monkeypatch):
    import urllib.error

    import acervo_sdoe

    monkeypatch.setattr(acervo_sdoe.time, "sleep", lambda s: pytest.fail("não devia esperar"))
    acervo = Acervo(pausa=0)
    monkeypatch.setattr(acervo._opener, "open", _erro_http(404))
    with pytest.raises(urllib.error.HTTPError):
        acervo.dias("1999-06")


@pytest.mark.parametrize("codigo", [403, 429])
def test_recusa_do_acervo_vira_possivel_bloqueio_sem_insistir(monkeypatch, codigo):
    import acervo_sdoe

    monkeypatch.setattr(acervo_sdoe.time, "sleep", lambda s: pytest.fail("não devia esperar"))
    acervo = Acervo(pausa=0)
    monkeypatch.setattr(acervo._opener, "open", _erro_http(codigo, {"Retry-After": "3600"}))
    with pytest.raises(acervo_sdoe.PossivelBloqueio,
                       match=rf"HTTP {codigo}, pediu 3600 s de espera\): pode ser bloqueio"):
        acervo.dias("1999-06")


def acervo_sdoe_motivo(resultado) -> str:
    """O motivo do prazo como ficou nos dias pendentes (a hora do prazo vem do teste)."""
    return next(iter(resultado.ocr_pendente.values()))


def test_o_resumo_do_mes_conta_os_itens_de_decreto_fora_da_dbf():
    import logging

    from ferramentas import acervo_ocr, acervo_sdoe

    texto = ("DECRETO Nº 21.265, DE 04 DE JANEIRO DE 1999.\nAbre crédito suplementar.\nDECRETA:\nArt. 1º Fica aberto\n"
             "PALÁCIO DO CAMPO DAS PRINCESAS, em 04 de janeiro de 1999.")
    item = acervo_ocr.ItemDeConferencia("1999/01/05", 41, "21.265", acervo_ocr.CARIMBO, "linha", "",
                                        acervo_ocr.REVISAR, "carimbo")
    resultado = ResultadoDoMes()
    dia = acervo_sdoe._Dia("1999/01/05", "19990105_PoderExecutivo", [])
    acervo_sdoe._registrar(resultado, dia, texto, [item], logging.getLogger("teste"))
    assert (resultado.a_revisar, resultado.fora_da_dbf) == (0, 1)
