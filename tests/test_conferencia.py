"""`--conferir`: diferenças entre o PDF da conferência e o da base, e a decisão pelo terminal."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from conftest import criar_pdf_imagem, criar_pdf_texto, texto_decreto
from dbf_cepe import cli as modulo_cli
from dbf_cepe.config import Configuracao
from dbf_cepe.leitura.reader import ler_pdf
from dbf_cepe.leitura.separador import AtoSeparado
from dbf_cepe.pipeline import armazenamento, conferencia
from dbf_cepe.pipeline.exportador import gravar_pdf_do_ato
from dbf_cepe.pipeline.lote import Destino, executar
from dbf_cepe.pipeline.registro import (
    CONFERIR, GRAVADO, PDF_GERADO_ERRADO, REPUBLICACAO_CONFIRMADA, ErroRegistro, Registro,
)
from dbf_cepe.pipeline.relatorio import nome_em_pendentes
from dbf_cepe.regras.especies import DECRETO

CONCESSAO = "Concede estímulo previsto na Lei nº 11.675, de 11 de outubro de 1999, que dispõe sobre o PRODEPE."
DIARIO = texto_decreto("48.606", CONCESSAO) + "\nArt. 2º nos termos do Decreto nº 21.959, de 27 de dezembro de 1999."
BASE = DIARIO.replace("de 27 de dezembro de 1999.", "de 1999.")


def ato(texto: str, dia: str | None = "2020-01-31") -> AtoSeparado:
    d = date.fromisoformat(dia) if dia else None
    return AtoSeparado(
        DECRETO, "48606", "DECRETO Nº 48.606", texto, 15, 15,
        data_publicacao=d, caderno=f"{d:%Y%m%d}_PoderExecutivo.pdf" if d else None,
    )


@pytest.fixture
def cfg(tmp_path):
    c = Configuracao(
        pasta_temp=tmp_path / "pendentes", pasta_cadernos=tmp_path / "cadernos", pasta_erros=tmp_path / "erros",
        pasta_ocr=tmp_path / "ocr", pasta_normalizados=tmp_path / "normalizados", pasta_logs=tmp_path / "logs",
        pasta_dbf=tmp_path / "dbf",
    )
    c.pasta_temp.mkdir()
    c.pasta_dbf.mkdir()
    return c


def para_conferir(cfg, base: str | None = BASE) -> Path:
    """Base com o arquivo do número (texto `base`, ou imagem se None) e o lote mandando a
    publicação do Diário para a conferência."""
    if base is None:
        criar_pdf_imagem(cfg.pasta_dbf / "Decreto 48606.pdf")
    else:
        gravar_pdf_do_ato(ato(base, None), cfg.pasta_dbf / "Decreto 48606.pdf")
    diario = ato(DIARIO)
    gravar_pdf_do_ato(diario, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", diario))
    if base is None:  # base em imagem só vai para conferência com sinal de republicação
        registro = Registro.carregar(cfg.registro)
        from dbf_cepe.pipeline.registro import BASE_IMAGEM, Entrada
        from dbf_cepe.pipeline.publicacao import Publicacao

        registro.adicionar(Entrada("Decreto", "48606", None, Publicacao(date(2020, 1, 2), "x.pdf", 1), "outro", None, BASE_IMAGEM))
        registro.salvar()
    assert executar(cfg)[Destino.ENVIADO_CONFERIR] == 1
    return cfg.conferir_duplicata / "Decreto 48606 (conferir duplicata).pdf"


def respostas(*itens: str):
    fila = list(itens)

    def perguntar(_prompt: str) -> str:
        if not fila:
            raise EOFError
        return fila.pop(0)

    return perguntar


def rodar(cfg, *itens, simular=False):
    saida: list[str] = []
    resumo = conferencia.conferir(cfg, simular, respostas(*itens), saida.append)
    return resumo, "\n".join(saida)


def texto_da_base(cfg) -> str:
    return ler_pdf(cfg.pasta_dbf / "Decreto 48606.pdf").texto


def entrada(cfg):
    return next(e for e in Registro.carregar(cfg.registro).entradas if e.situacao in (CONFERIR, GRAVADO))


def test_simular_mostra_a_diferenca_e_nao_mexe_em_nada(cfg):
    pdf = para_conferir(cfg)
    antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, saida = rodar(cfg, simular=True)
    assert resumo == {conferencia.PULADO: 1}
    assert "[Diário: 27 de dezembro de | base: (nada)]" in saida
    assert "Diário de 31/01/2020, 20200131_PoderExecutivo.pdf, p. 15" in saida
    assert pdf.exists() and (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes() == antes
    assert not entrada(cfg).decisao


def test_usar_o_texto_do_diario_substitui_a_base_com_copia(cfg):
    pdf = para_conferir(cfg)
    antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, _ = rodar(cfg, "d")
    assert resumo == {conferencia.DIARIO: 1}
    assert "27 de dezembro de 1999" in texto_da_base(cfg)
    copias = list(cfg.substituidos.iterdir())
    assert len(copias) == 1 and copias[0].read_bytes() == antes
    assert copias[0].name.startswith("Decreto 48606 - substituído em ")
    assert not pdf.exists()
    e = entrada(cfg)
    assert (e.situacao, e.arquivo) == (GRAVADO, "Decreto 48606.pdf")
    assert e.decisao.startswith("substituída pelo Diário") and e.decidido_em
    assert rodar(cfg)[1].startswith("Nada para conferir")


def test_republicacao_depois_da_substituicao_segue_a_regra_normal(cfg):
    para_conferir(cfg)
    rodar(cfg, "d")
    nova = replace(ato(DIARIO + "\nArt. 3º Republicado por incorreção.", "2020-02-10"), marcado_como_republicacao=True)
    gravar_pdf_do_ato(nova, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", nova))
    assert executar(cfg)[Destino.CONCLUIDO] == 1
    assert (cfg.pasta_dbf / "Decreto 48606 (republicação).pdf").exists()


def test_manter_a_base(cfg):
    pdf = para_conferir(cfg)
    antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, _ = rodar(cfg, "b")
    assert resumo == {conferencia.BASE: 1}
    assert (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes() == antes
    assert not pdf.exists() and not cfg.substituidos.exists()
    e = entrada(cfg)
    assert (e.situacao, e.decisao) == (CONFERIR, conferencia.MANTIDA_A_BASE)


@pytest.mark.parametrize("respostas_dadas", [("p",), ("",), ()])
def test_pular_ou_sem_resposta_nao_mexe_em_nada(cfg, respostas_dadas):
    pdf = para_conferir(cfg)
    resumo, _ = rodar(cfg, *respostas_dadas)
    assert resumo == {conferencia.PULADO: 1} and pdf.exists() and not entrada(cfg).decisao


def test_ver_todas_e_resposta_invalida_perguntam_de_novo(cfg):
    para_conferir(cfg)
    resumo, saida = rodar(cfg, "v", "x", "b")
    assert resumo == {conferencia.BASE: 1}
    assert saida.count("[Diário: 27 de dezembro de | base: (nada)]") == 2
    assert "responda d, b, e, v, p" in saida


def test_base_em_imagem_avisa_que_nao_ha_texto(cfg):
    para_conferir(cfg, base=None)
    resumo, saida = rodar(cfg, "d")
    assert "o PDF da base não tem texto para comparar" in saida
    assert resumo == {conferencia.DIARIO: 1} and "27 de dezembro de 1999" in texto_da_base(cfg)


def test_sem_arquivo_na_base_nao_oferece_substituir(cfg):
    pdf = para_conferir(cfg)
    (cfg.pasta_dbf / "Decreto 48606.pdf").unlink()
    (cfg.pasta_dbf / "Decreto 1.pdf").write_bytes(b"outro")
    resumo, saida = rodar(cfg, "d", "p")
    assert "a base não tem arquivo deste número" in saida and "(d)" not in saida
    assert resumo == {conferencia.PULADO: 1} and pdf.exists()


def test_falha_na_troca_devolve_o_arquivo_antigo(caplog, cfg, monkeypatch):
    pdf = para_conferir(cfg)
    antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    verdadeira = armazenamento._conferir_se_identifica_como
    chamadas = []

    def falha_depois_da_troca(caminho, nome, descricao):
        chamadas.append(descricao)
        if len(chamadas) == 2:  # 1ª: o PDF novo; 2ª: o arquivo já trocado na base
            raise armazenamento.GravacaoDivergente("releitura não confere")
        verdadeira(caminho, nome, descricao)

    monkeypatch.setattr(armazenamento, "_conferir_se_identifica_como", falha_depois_da_troca)
    resumo, saida = rodar(cfg, "d")
    assert resumo == {conferencia.PULADO: 1} and "falha ao gravar: releitura não confere" in caplog.text
    assert (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes() == antes
    assert pdf.exists() and not entrada(cfg).decisao
    assert not (cfg.pasta_dbf / "Decreto 48606.pdf.part").exists()


def test_pdf_que_nao_e_ato_e_contado_e_ignorado(cfg):
    para_conferir(cfg)
    (cfg.conferir_duplicata / "lixo.pdf").write_bytes(b"nao e pdf")
    resumo, saida = rodar(cfg, "b")
    assert resumo == {conferencia.ILEGIVEL: 1, conferencia.BASE: 1}
    assert (cfg.conferir_duplicata / "lixo.pdf").exists()


def test_registro_ilegivel_ou_com_operacao_pendente_para_tudo(cfg):
    pdf = para_conferir(cfg)
    registro = Registro.carregar(cfg.registro)
    registro.operacao_em_andamento = {"gravar": "x"}
    registro.salvar()
    with pytest.raises(ErroRegistro, match="não terminou"):
        rodar(cfg, "d")
    cfg.registro.write_text("{", encoding="utf-8")
    with pytest.raises(ErroRegistro):
        rodar(cfg, "d")
    assert pdf.exists()


def test_sem_publicacao_no_registro_avisa(cfg, caplog):
    pdf = para_conferir(cfg)
    cfg.registro.unlink()
    resumo, saida = rodar(cfg, "b")
    assert "não está no registro" in caplog.text and resumo == {conferencia.BASE: 1} and not pdf.exists()


def test_pasta_vazia(cfg):
    assert rodar(cfg)[1].startswith("Nada para conferir")


def test_cli(cfg, monkeypatch, capsys):
    para_conferir(cfg)
    monkeypatch.setattr(modulo_cli, "carregar_configuracao", lambda: cfg)
    assert modulo_cli.main(["--conferir", "--simular"]) == 0
    assert "1 PDF(s) para conferir" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        modulo_cli.main(["--conferir", "--separar", "x.pdf"])


def test_pasta_de_copias_padrao(cfg):
    assert cfg.substituidos == cfg.pasta_temp.parent / "substituidos"
    assert replace(cfg, pasta_substituidos=Path("/tmp/x")).substituidos == Path("/tmp/x")


def test_cada_decisao_vai_para_a_publicacao_certa(cfg):
    para_conferir(cfg)
    outro = AtoSeparado(
        DECRETO, "48607", "DECRETO Nº 48.607", DIARIO.replace("48.606", "48.607"), 16, 16,
        data_publicacao=date(2020, 1, 31), caderno="20200131_PoderExecutivo.pdf",
    )
    gravar_pdf_do_ato(replace(outro, texto=BASE.replace("48.606", "48.607"), data_publicacao=None, caderno=None),
                      cfg.pasta_dbf / "Decreto 48607.pdf")
    gravar_pdf_do_ato(outro, cfg.pasta_temp / nome_em_pendentes("Decreto 48607.pdf", outro))
    assert executar(cfg)[Destino.ENVIADO_CONFERIR] == 1
    rodar(cfg, "b", "d")  # 48606: mantém a base; 48607: usa o Diário
    por_numero = {e.numero: e for e in Registro.carregar(cfg.registro).entradas}
    assert (por_numero["48606"].situacao, por_numero["48606"].decisao) == (CONFERIR, conferencia.MANTIDA_A_BASE)
    assert por_numero["48607"].situacao == GRAVADO and por_numero["48607"].decisao.startswith("substituída")


def test_base_do_sdoe_e_comparada_sem_a_moldura(cfg, tmp_path):
    # O PDF que o SDOE emite traz o cabeçalho do Diário e a página de protocolo: não são do ato.
    topo = "Poder Executivo\nAno CII • Nº 135\nRecife, 29 de julho de 2025\nCERTIFICADO DIGITALMENTE\n"
    protocolo = "PROTOCOLO DE ASSINATURAS\nCódigo de verificação:\n6N8AIQ5VK0-LV8YIE4DDS\n" + topo
    criar_pdf_texto(cfg.pasta_dbf / "Decreto 48606.pdf", topo + DIARIO, protocolo)
    pdf = criar_pdf_texto(tmp_path / "diario.pdf", DIARIO)
    item = conferencia.preparar(pdf, cfg.pasta_dbf, {"Decreto 48606.pdf"}, Registro.carregar(cfg.registro))
    assert item.nome_base == "Decreto 48606.pdf"
    assert item.comparacao is not None and item.comparacao.identico


# ----------------------------------------------------------------------------
# Base nova (regra 6 da republicação, decisão de 29/12/2026): o mesmo número com outro texto e
# sem a marca de republicação, com o arquivo da base no registro
# ----------------------------------------------------------------------------

OUTRO_TEXTO = DIARIO + "\nArt. 3º Fica revogado o art. 2º."


def base_nova_com_conferencia(cfg, dia_da_segunda: str = "2020-02-10") -> Path:
    """Base nova vazia; o lote grava a publicação de 31/01/2020 e manda para a conferência a de
    `dia_da_segunda`, com outro texto e sem a marca "(REPUBLICADO ...)"."""
    primeira = ato(DIARIO)
    gravar_pdf_do_ato(primeira, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", primeira))
    assert executar(cfg, permitir_pasta_vazia=True)[Destino.CONCLUIDO] == 1
    segunda = ato(OUTRO_TEXTO, dia_da_segunda)
    gravar_pdf_do_ato(segunda, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", segunda))
    assert executar(cfg)[Destino.ENVIADO_CONFERIR] == 1
    return cfg.conferir_duplicata / "Decreto 48606 (conferir duplicata).pdf"


def nomes_na_base(cfg) -> list[str]:
    return sorted(p.name for p in cfg.pasta_dbf.iterdir())


def test_base_nova_oferece_republicacao_e_pdf_errado_sem_manter_a_base(cfg):
    pdf = base_nova_com_conferencia(cfg)
    resumo, saida = rodar(cfg, "p")
    assert "(d) é republicação — grava como Decreto 48606 (republicação).pdf" in saida
    assert "(e) PDF gerado errado" in saida and "(b)" not in saida
    assert resumo == {conferencia.PULADO: 1} and pdf.exists()


def test_base_nova_confirmar_a_republicacao_grava_com_o_nome_dela(cfg):
    pdf = base_nova_com_conferencia(cfg)
    original = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, _ = rodar(cfg, "d")
    assert resumo == {conferencia.REPUBLICACAO: 1}
    assert nomes_na_base(cfg) == ["Decreto 48606 (republicação).pdf", "Decreto 48606.pdf"]
    assert (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes() == original
    assert "revogado o art. 2º" in ler_pdf(cfg.pasta_dbf / "Decreto 48606 (republicação).pdf").texto
    assert not pdf.exists()
    r = Registro.carregar(cfg.registro)
    assert r.operacao_em_andamento is None
    assert [(e.publicacao.data.day, e.situacao, e.arquivo, e.decisao) for e in r.entradas] == [
        (31, GRAVADO, "Decreto 48606.pdf", ""),
        (10, GRAVADO, "Decreto 48606 (republicação).pdf", REPUBLICACAO_CONFIRMADA),
    ]
    # Rodar o lote de novo com a mesma publicação: já registrada.
    segunda = ato(OUTRO_TEXTO, "2020-02-10")
    gravar_pdf_do_ato(segunda, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", segunda))
    assert executar(cfg)[Destino.DESCARTADO_DUPLICADO] == 1


def test_base_nova_republicacao_confirmada_mais_antiga_renomeia_a_da_base(cfg):
    base_nova_com_conferencia(cfg, dia_da_segunda="2020-01-20")
    gravado_antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, saida = rodar(cfg, "d")
    assert "(antes, Decreto 48606.pdf -> Decreto 48606 (republicação).pdf)" in saida
    assert resumo == {conferencia.REPUBLICACAO: 1}
    assert (cfg.pasta_dbf / "Decreto 48606 (republicação).pdf").read_bytes() == gravado_antes
    assert "revogado o art. 2º" in ler_pdf(cfg.pasta_dbf / "Decreto 48606.pdf").texto
    por_arquivo = {e.arquivo: e.publicacao.data.day for e in Registro.carregar(cfg.registro).entradas}
    assert por_arquivo == {"Decreto 48606 (republicação).pdf": 31, "Decreto 48606.pdf": 20}


def test_base_nova_pdf_gerado_errado_vai_para_erros_e_volta_ao_separar_de_novo(cfg):
    pdf = base_nova_com_conferencia(cfg)
    resumo, _ = rodar(cfg, "e")
    assert resumo == {conferencia.ERRADO: 1}
    assert not pdf.exists() and (cfg.pasta_erros / pdf.name).exists()
    assert nomes_na_base(cfg) == ["Decreto 48606.pdf"]
    e = next(e for e in Registro.carregar(cfg.registro).entradas if e.publicacao.data.day == 10)
    assert (e.situacao, e.arquivo, e.decisao) == (CONFERIR, pdf.name, PDF_GERADO_ERRADO)
    # A mesma publicação separada de novo não conta como registrada: volta para a conferência.
    segunda = ato(OUTRO_TEXTO, "2020-02-10")
    gravar_pdf_do_ato(segunda, cfg.pasta_temp / nome_em_pendentes("Decreto 48606.pdf", segunda))
    assert executar(cfg)[Destino.ENVIADO_CONFERIR] == 1


def test_pdf_gerado_errado_tambem_na_base_da_dbf(cfg):
    pdf = para_conferir(cfg)
    antes = (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes()
    resumo, _ = rodar(cfg, "e")
    assert resumo == {conferencia.ERRADO: 1} and (cfg.pasta_erros / pdf.name).exists()
    assert (cfg.pasta_dbf / "Decreto 48606.pdf").read_bytes() == antes
    assert entrada(cfg).decisao == PDF_GERADO_ERRADO


def test_base_nova_queda_depois_de_gravar_e_concluida_pelo_lote(cfg, monkeypatch):
    base_nova_com_conferencia(cfg)
    verdadeiro = Registro.salvar
    chamadas = []

    def cai_no_segundo(self):
        chamadas.append(1)
        if len(chamadas) == 2:  # 1ª = anota a operação; 2ª = registra a conclusão
            raise KeyboardInterrupt
        verdadeiro(self)

    monkeypatch.setattr(Registro, "salvar", cai_no_segundo)
    with pytest.raises(KeyboardInterrupt):
        rodar(cfg, "d")
    monkeypatch.undo()
    assert Registro.carregar(cfg.registro).operacao_em_andamento is not None
    executar(cfg)  # a próxima execução do lote conclui a operação
    r = Registro.carregar(cfg.registro)
    assert r.operacao_em_andamento is None
    assert [(e.publicacao.data.day, e.situacao, e.decisao) for e in r.entradas] == [
        (31, GRAVADO, ""), (10, GRAVADO, REPUBLICACAO_CONFIRMADA),
    ]


def test_base_nova_falha_ao_gravar_desfaz_e_deixa_na_conferencia(cfg, monkeypatch, caplog):
    pdf = base_nova_com_conferencia(cfg, dia_da_segunda="2020-01-20")

    def falha(*args, **kwargs):
        raise armazenamento.ErroArmazenamento("drive desmontado")

    monkeypatch.setattr(armazenamento, "armazenar", falha)
    resumo, _ = rodar(cfg, "d")
    assert resumo == {conferencia.PULADO: 1} and "drive desmontado" in caplog.text
    assert nomes_na_base(cfg) == ["Decreto 48606.pdf"] and pdf.exists()
    r = Registro.carregar(cfg.registro)
    assert r.operacao_em_andamento is None and not any(e.decisao for e in r.entradas)
