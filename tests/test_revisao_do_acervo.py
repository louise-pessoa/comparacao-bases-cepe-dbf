"""Planilha e página da revisão dos itens "revisar" do acervo digitalizado (sem rede)."""

from __future__ import annotations

import csv

import revisao_do_acervo as rv

CABECALHO = "data;pagina;decreto;tipo;lido;escolhido;situacao;motivo;leituras"


def _mes(historico, nome, linhas, paginas=()):
    pasta = historico / nome[:4] / nome
    pasta.mkdir(parents=True)
    (pasta / "conferencia.csv").write_text(CABECALHO + "\n" + "\n".join(linhas) + "\n", encoding="utf-8-sig")
    for dia, numero in paginas:
        (pasta / dia).mkdir(exist_ok=True)
        (pasta / dia / f"p{numero:04d}.jpg").write_bytes(b"\xff\xd8")
        (pasta / f"{dia}.pdf").write_bytes(b"%PDF")
    return pasta


def _planilha(historico, ano=1999):
    with (historico / str(ano) / f"revisao_{ano}.csv").open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def test_junta_os_itens_a_revisar_dos_meses_com_a_imagem_e_o_pdf(tmp_path, capsys):
    _mes(tmp_path, "1999-01", [
        "1999/01/05;12;21.001;CNPJ;012345678000190;;revisar;dígito não confere;012345678000190|012345678000199",
        "1999/01/05;12;21.001;CACEPE;181040022842277;18.1.040.0228422-7;confere;;",
    ], paginas=[("19990105_PoderExecutivo", 12)])
    _mes(tmp_path, "1999-02", ["1999/02/03;40;21.050;CARIMBO;=HYPERLINK(\"x\");;revisar;carimbo;"])
    (tmp_path / "1999" / "1999-11").mkdir()  # pasta de mês sem conferencia.csv: ignorada
    assert rv.main(["--ano", "1999", "--historico", str(tmp_path)]) == 0
    linhas = _planilha(tmp_path)
    assert [(linha["n"], linha["mes"], linha["tipo"]) for linha in linhas] == [("1", "1999-01", "CNPJ"),
                                                                              ("2", "1999-02", "CARIMBO")]
    cnpj, carimbo = linhas
    assert cnpj["lido"] == '="012345678000190"'  # o zero à esquerda não se perde no Excel
    assert cnpj["imagem"].endswith("19990105_PoderExecutivo/p0012.jpg")
    assert cnpj["pdf"].endswith("19990105_PoderExecutivo.pdf")
    assert carimbo["lido"] == "'=HYPERLINK(\"x\")"  # texto do OCR não vira fórmula
    assert carimbo["imagem"] == "" and cnpj["valor_correto"] == ""
    saida = capsys.readouterr().out
    assert "2 item(ns) a revisar (0 já respondido(s))" in saida and "Por mês: 1999-01: 1, 1999-02: 1" in saida

    pagina = (tmp_path / "1999" / "revisao_1999.html").read_text(encoding="utf-8")
    assert '<img src="1999-01/19990105_PoderExecutivo/p0012.jpg"' in pagina
    assert 'href="1999-01/19990105_PoderExecutivo.pdf"' in pagina
    assert "=HYPERLINK(&quot;x&quot;)" in pagina and "imagem da página não encontrada" in pagina
    assert "<script" not in pagina and "script-src 'none'" in pagina


def test_rodar_de_novo_mantem_as_respostas_ja_preenchidas(tmp_path):
    linha = "1999/01/05;12;21.001;CNPJ;012345678000190;;revisar;dígito não confere;"
    _mes(tmp_path, "1999-01", [linha], paginas=[("19990105_PoderExecutivo", 12)])
    assert rv.main(["--ano", "1999", "--historico", str(tmp_path)]) == 0
    planilha = tmp_path / "1999" / "revisao_1999.csv"
    # Como o Excel salva (CSV UTF-8, ";"): as fórmulas de texto viram o valor.
    texto = planilha.read_bytes().decode("utf-8-sig").replace('="', "").replace('";', ";")
    assert texto.count(";;\r\n") == 1
    texto = texto.replace(";;\r\n", ";12.345.678/0001-90;conferido na imagem\r\n", 1)
    planilha.write_bytes(texto.encode("utf-8-sig"))
    _mes(tmp_path, "1999-02", ["1999/02/03;40;21.050;CNPJ;111;;revisar;ilegível;"])
    assert rv.main(["--ano", "1999", "--historico", str(tmp_path)]) == 0
    linhas = _planilha(tmp_path)
    assert [(linha["mes"], linha["valor_correto"], linha["observacao"]) for linha in linhas] == [
        ("1999-01", "12.345.678/0001-90", "conferido na imagem"), ("1999-02", "", "")]
    assert (tmp_path / "1999" / "revisao_1999.csv.bak").exists()


def test_ano_sem_nada_a_revisar(tmp_path, capsys):
    _mes(tmp_path, "2000-01", ["2000/01/04;3;21.900;CNPJ;1;1;confere;;"])
    assert rv.main(["--ano", "2000", "--historico", str(tmp_path)]) == 0
    assert "Nenhum item a revisar" in capsys.readouterr().out
    assert not (tmp_path / "2000" / "revisao_2000.csv").exists()
