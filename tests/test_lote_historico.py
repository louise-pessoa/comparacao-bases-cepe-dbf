"""Ferramenta do lote histórico: meses em sequência, parando no primeiro sinal de problema.
Sem rede: captura, separação e lote são trocados por versões controladas."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date

from pathlib import Path

import pytest

import lote_historico as lh
from dbf_cepe import captura
from dbf_cepe.config import Configuracao
from dbf_cepe.pipeline.comparacao import Comparacao
from dbf_cepe.pipeline.limpeza import Avaliacao, ResultadoLimpeza
from dbf_cepe.pipeline.lote import Destino
from dbf_cepe.pipeline.relatorio import ResumoRelatorio


@pytest.fixture(autouse=True)
def _numa_pasta_vazia(tmp_path, monkeypatch):
    """dados/historico (com a fila do download automático) e dados/rotina_diaria.json são relativos: nada vai
    para o repositório."""
    monkeypatch.chdir(tmp_path)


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


def test_meses_do_periodo():
    assert lh.meses(date(2020, 11, 1), date(2021, 2, 1)) == [
        date(2020, 11, 1), date(2020, 12, 1), date(2021, 1, 1), date(2021, 2, 1)
    ]
    with pytest.raises(lh.ErroDeUso):
        lh.meses(date(2021, 2, 1), date(2020, 11, 1))


def test_fim_do_mes_e_fonte():
    assert lh.Mes(date(2020, 2, 1)).fim == date(2020, 2, 29)
    assert lh.Mes(date(2021, 12, 1)).fim == date(2021, 12, 31)
    assert lh.Mes(date(2026, 5, 1)).fonte == "s3"
    assert lh.Mes(date(2026, 6, 1)).fonte == "resumo"


def test_motivos_na_separacao():
    resumo = ResumoRelatorio(
        reprovados_dbf=["Decreto 47176.pdf (c.pdf, p. 5): sem fecho"],
        comparacoes=[
            ("Decreto 1.pdf", Comparacao(lido=True, similaridade=0.94, so_no_ato=3)),
            ("Decreto 2.pdf", Comparacao(lido=True, similaridade=0.995, so_na_base=1)),
            ("Decreto 3.pdf", Comparacao(lido=False)),
            ("Decreto 4.pdf", Comparacao(lido=True, similaridade=1.0)),
            # Base em imagem lida por OCR: a diferença vai para conferir, não para o lote.
            ("Decreto 38015.pdf", Comparacao(lido=True, similaridade=0.8756, por_ocr=True, total_trechos=1)),
        ],
    )
    motivos = lh.motivos_de_parada_na_separacao(resumo)
    assert len(motivos) == 2
    assert "Decreto 47176.pdf" in motivos[0] and "Decreto 1.pdf: similaridade 94.00%" in motivos[1]


def test_texto_diferente_de_arquivo_registrado_nao_para_o_mes():
    # Base nova: o arquivo está no registro, e o lote manda a publicação sem sinal de
    # republicação para o --conferir (regra 6). O arquivo sem registro continua parando.
    resumo = ResumoRelatorio(comparacoes=[
        ("Decreto 1.pdf", Comparacao(lido=True, similaridade=0.60, so_no_ato=30)),
        ("Decreto 2.pdf", Comparacao(lido=True, similaridade=0.60, so_no_ato=30)),
    ])
    motivos = lh.motivos_de_parada_na_separacao(resumo, frozenset({"decreto 1.pdf"}))
    assert len(motivos) == 1 and "Decreto 2.pdf: similaridade" in motivos[0]


def test_arquivos_registrados_sao_so_os_gravados(cfg):
    from dbf_cepe.pipeline.publicacao import Publicacao
    from dbf_cepe.pipeline.registro import CONFERIR, GRAVADO, Entrada, Registro

    registro = Registro(cfg.registro)
    publicacao = Publicacao(date(2020, 3, 2), "20200302_PoderExecutivo.pdf", 1)
    registro.adicionar(Entrada("Decreto", "1", None, publicacao, "h", "Decreto 1.pdf", GRAVADO))
    registro.adicionar(Entrada("Decreto", "2", None, publicacao, "h", "Decreto 2 (conferir duplicata).pdf", CONFERIR))
    registro.salvar()
    assert lh.arquivos_registrados(cfg) == frozenset({"decreto 1.pdf"})


def test_motivos_no_lote():
    assert lh.motivos_de_parada_no_lote(Counter({Destino.CONCLUIDO: 3, Destino.ENVIADO_CONFERIR: 1})) == []
    motivos = lh.motivos_de_parada_no_lote(Counter({Destino.ENVIADO_ERROS: 1, Destino.FALHA_AO_GRAVAR: 2}))
    assert len(motivos) == 2


class Roteiro:
    """Respostas controladas da captura, da separação e do lote, e o registro das chamadas."""

    def __init__(
        self, monkeypatch, *, baixados=5, sem_conexao=0, sem_conexao_em=(), bloqueio="", bloqueio_em=(),
        separacao=None, gravacao=None, simulacao=None, lote=None,
        limpeza=None,
    ):
        self.chamadas: list[str] = []
        self.separacao = separacao or ResumoRelatorio()
        self.gravacao = gravacao or ResumoRelatorio(situacoes=Counter({"INÉDITO": 2}))
        self.simulacao = simulacao or Counter({Destino.CONCLUIDO: 2})
        self.lote = lote or Counter({Destino.CONCLUIDO: 2})
        self.limpeza = limpeza or ResultadoLimpeza(apagados=["a.pdf", "b.pdf"], mantidos=[Avaliacao("c.pdf", ["x"])])

        self.rebaixar_apagados: list[bool] = []
        self.permitir_pasta_vazia: list[bool] = []

        def capturar(cfg, inicio, fim, simular, fonte, parar_apos_403_seguidos=None, rebaixar_apagados=False, **ritmo):
            assert parar_apos_403_seguidos == lh.PARAR_APOS_403_SEGUIDOS
            self.rebaixar_apagados.append(rebaixar_apagados)
            self.chamadas.append(f"baixar {inicio:%Y-%m} {fonte} em {cfg.pasta_cadernos.as_posix()}")
            falhas = sem_conexao + (f"{inicio:%Y-%m}" in sem_conexao_em)
            resumo = captura.ResumoCaptura({captura.StatusDownload.BAIXADO: baixados, captura.StatusDownload.SEM_CONEXAO: falhas})
            resumo.suspeita_de_bloqueio = bloqueio or ("5 de 5 dias com edição" if f"{inicio:%Y-%m}" in bloqueio_em else "")
            return resumo

        def relatorio(cfg, pasta, gravar=False, comparar=False, permitir_pasta_vazia=False):
            self.permitir_pasta_vazia.append(permitir_pasta_vazia)
            self.chamadas.append("gravar" if gravar else "comparar")
            if gravar:
                (cfg.pasta_temp / f"{pasta.name}.pdf").write_bytes(b"%PDF")
            return self.gravacao if gravar else self.separacao

        def executar(cfg, simular=False, permitir_pasta_vazia=False):
            self.permitir_pasta_vazia.append(permitir_pasta_vazia)
            self.chamadas.append("simular" if simular else "lote")
            return self.simulacao if simular else self.lote

        monkeypatch.setattr(lh, "capturar", capturar)
        monkeypatch.setattr(lh, "relatorio_dos_cadernos", relatorio)
        def limpar(cfg, pasta, mes, exigir_simulacao=True):
            self.chamadas.append(f"limpar {mes:%Y-%m} {pasta.as_posix()} exigir={exigir_simulacao}")
            return self.limpeza

        monkeypatch.setattr(lh, "executar", executar)
        monkeypatch.setattr(lh.limpeza_dos_cadernos, "limpar", limpar)


def test_mes_completo_com_executar(cfg, monkeypatch):
    r = Roteiro(monkeypatch)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True)
    assert not mes.parada
    assert r.chamadas == [
        "baixar 2020-03 s3 em dados/historico/2020/2020-03", "comparar", "gravar", "simular", "lote",
        "limpar 2020-03 dados/historico/2020/2020-03 exigir=False",
    ]
    assert "cadernos apagados 2, guardados 1" in lh.resumo_do_mes(mes)


def test_manter_cadernos_nao_limpa(cfg, monkeypatch):
    r = Roteiro(monkeypatch)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True, limpar=False)
    assert not mes.parada and r.chamadas[-1] == "lote" and "apagados" not in lh.resumo_do_mes(mes)


def test_falha_ao_apagar_para_o_mes(cfg, monkeypatch):
    Roteiro(monkeypatch, limpeza=ResultadoLimpeza(falhas=["a.pdf"]))
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True)
    assert "não puderam ser apagados" in mes.parada


def test_lote_com_problema_nao_limpa(cfg, monkeypatch):
    r = Roteiro(monkeypatch, lote=Counter({Destino.ENVIADO_ERROS: 1}))
    lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True)
    assert not any(c.startswith("limpar") for c in r.chamadas)


def test_sem_executar_so_simula_e_esvazia_pendentes(cfg, monkeypatch):
    r = Roteiro(monkeypatch)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=False)
    assert not mes.parada and r.chamadas[-1] == "simular"  # sem limpeza
    assert list(cfg.pasta_temp.iterdir()) == []


@pytest.mark.parametrize(
    ("ajustes", "chamadas", "trecho"),
    [
        ({"baixados": 0}, ["baixar"], "nenhum caderno"),
        ({"sem_conexao": 1}, ["baixar"], "sem conexão"),
        ({"bloqueio": "3 de 20 dias com edição responderam só 403"}, ["baixar"], "possível bloqueio do servidor: 3 de 20"),
        ({"bloqueio": "20 de 20 dias", "baixados": 0}, ["baixar"], "possível bloqueio"),
        ({"separacao": ResumoRelatorio(reprovados_dbf=["Decreto 9.pdf (c, p. 1): sem fecho"])}, ["baixar", "comparar"], "reprovado"),
        ({"gravacao": ResumoRelatorio(falhas=1)}, ["baixar", "comparar", "gravar"], "não puderam ser gravados"),
        ({"simulacao": Counter({Destino.ENVIADO_ERROS: 1})}, ["baixar", "comparar", "gravar", "simular"], "erros"),
        ({"lote": Counter({Destino.FALHA_AO_GRAVAR: 1})}, ["baixar", "comparar", "gravar", "simular", "lote"], "falha ao gravar"),
    ],
)
def test_para_no_primeiro_problema(cfg, monkeypatch, ajustes, chamadas, trecho):
    r = Roteiro(monkeypatch, **ajustes)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True)
    assert trecho in mes.parada
    assert [c.split()[0] for c in r.chamadas] == chamadas


def test_main_para_no_mes_com_problema_e_nao_segue(cfg, monkeypatch, capsys):
    reprovado = ResumoRelatorio(reprovados_dbf=["Decreto 9.pdf (c, p. 1): sem fecho"])
    r = Roteiro(monkeypatch, separacao=reprovado)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-05", "--executar"]) == 1
    # O download de todos os meses vem antes: o problema no processamento de 2020-03 não o impede.
    assert [c.split()[0] for c in r.chamadas] == ["baixar", "baixar", "baixar", "comparar"]
    assert "Parou em 2020-03" in capsys.readouterr().out


def test_main_falha_no_download_de_um_mes_nao_impede_os_outros(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch, sem_conexao_em={"2020-04"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-05", "--executar"]) == 1
    assert [c.split()[1] for c in r.chamadas if c.startswith("baixar")] == ["2020-03", "2020-04", "2020-05"]
    # 2020-03 é processado; o processamento para em 2020-04, cujo download ficou incompleto.
    assert [c.split()[0] for c in r.chamadas[3:]] == ["comparar", "gravar", "simular", "lote", "limpar"]
    saida = capsys.readouterr().out
    assert "Parou em 2020-04" in saida and "sem conexão" in saida


def test_main_so_baixar_segue_apos_falha_e_nao_processa(cfg, monkeypatch, capsys):
    (cfg.pasta_temp / "sobra.pdf").write_bytes(b"%PDF")  # sobra em pendentes não impede o download
    r = Roteiro(monkeypatch, sem_conexao_em={"2020-03"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, pasta_dbf=None))
    assert lh.main(["--de", "2020-03", "--ate", "2020-05", "--so-baixar"]) == 1
    assert [c.split()[1] for c in r.chamadas] == ["2020-03", "2020-04", "2020-05"]
    assert all(c.startswith("baixar") for c in r.chamadas)
    assert "FALHA NO DOWNLOAD" in capsys.readouterr().out


def test_main_possivel_bloqueio_nao_baixa_os_meses_seguintes(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch, bloqueio_em={"2020-04"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-06", "--executar"]) == 1
    # 2020-05 e 2020-06 nem são consultados; 2020-03 é processado e o processamento para em 2020-04.
    assert [c.split()[1] for c in r.chamadas if c.startswith("baixar")] == ["2020-03", "2020-04"]
    assert [c.split()[0] for c in r.chamadas[2:]] == ["comparar", "gravar", "simular", "lote", "limpar"]
    saida = capsys.readouterr().out
    assert "Parou em 2020-04" in saida and "possível bloqueio do servidor" in saida
    assert "os meses seguintes (2020-05, 2020-06) não foram baixados" in saida


def test_main_so_baixar_para_no_possivel_bloqueio(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch, bloqueio_em={"2020-03"})
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-05", "--so-baixar"]) == 1
    assert [c.split()[1] for c in r.chamadas] == ["2020-03"]
    assert "não baixado: download interrompido por possível bloqueio do servidor em 2020-03" in capsys.readouterr().out


def test_main_so_baixar_ok(cfg, monkeypatch):
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-04", "--so-baixar"]) == 0


def test_main_so_baixar_nao_combina_com_executar():
    with pytest.raises(SystemExit):
        lh.main(["--de", "2020-03", "--ate", "2020-03", "--so-baixar", "--executar"])
    with pytest.raises(SystemExit):
        lh.main(["--de", "2020-03", "--ate", "2020-03", "--so-baixar", "--so-processar"])


def test_main_so_processar_usa_os_cadernos_da_pasta(cfg, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    pasta = lh.pasta_do_mes("2020-03")
    pasta.mkdir(parents=True)
    (pasta / "20200302_PoderExecutivo.pdf").write_bytes(b"%PDF")
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-04", "--so-processar"]) == 1
    assert not any(c.startswith("baixar") for c in r.chamadas)
    assert [c.split()[0] for c in r.chamadas] == ["comparar", "gravar", "simular"]
    saida = capsys.readouterr().out
    assert "2020-03: 1 caderno(s)" in saida and "nenhum caderno em" in saida and "Parou em 2020-04" in saida


def test_main_padrao_baixa_mesmo_com_sobra_em_pendentes(cfg, monkeypatch, capsys):
    (cfg.pasta_temp / "sobra.pdf").write_bytes(b"%PDF")
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-04"]) == 2
    assert [c.split()[0] for c in r.chamadas] == ["baixar", "baixar"]
    assert "processamento não começou" in capsys.readouterr().err


def test_main_varios_meses_ok(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-11", "--ate", "2021-01"]) == 0
    assert [c.split()[1] for c in r.chamadas if c.startswith("baixar")] == ["2020-11", "2020-12", "2021-01"]
    assert "iriam para a base 2" in capsys.readouterr().out


def test_main_recusa_pendentes_com_sobra(cfg, monkeypatch, capsys):
    (cfg.pasta_temp / "sobra.pdf").write_bytes(b"%PDF")
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-03", "--so-processar"]) == 2
    assert "rodada anterior" in capsys.readouterr().err


def test_main_sem_pasta_dbf_ou_mes_invalido(cfg, monkeypatch, capsys):
    from dataclasses import replace

    monkeypatch.setattr(lh, "carregar_configuracao", lambda: replace(cfg, pasta_dbf=None))
    assert lh.main(["--de", "2020-03", "--ate", "2020-03", "--so-processar"]) == 2
    with pytest.raises(SystemExit):
        lh.main(["--de", "2020-13", "--ate", "2020-03"])


@pytest.mark.parametrize(("extra", "limpou"), [([], True), (["--manter-cadernos"], False)])
def test_main_executar_limpa_ou_mantem(cfg, monkeypatch, capsys, extra, limpou):
    gravacao = ResumoRelatorio(situacoes=Counter({"INÉDITO": 1, "CONFERIR DUPLICATA": 1}))
    r = Roteiro(monkeypatch, gravacao=gravacao)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-03", "--executar", *extra]) == 0
    assert any(c.startswith("limpar") for c in r.chamadas) is limpou
    saida = capsys.readouterr().out
    assert ("--limpar-cadernos" in saida) is limpou and "rode python main.py --conferir" in saida


@pytest.mark.parametrize("executar_de_verdade", [False, True])
@pytest.mark.parametrize(
    "ajustes", [{"gravacao": ResumoRelatorio(falhas=1)}, {"simulacao": Counter({Destino.ENVIADO_ERROS: 1})}]
)
def test_parada_antes_do_lote_esvazia_pendentes(cfg, monkeypatch, ajustes, executar_de_verdade):
    """Junho de 2010: o --gravar parou num decreto e deixou os outros em pendentes; a rodada
    seguinte recusava começar."""
    Roteiro(monkeypatch, **ajustes)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=executar_de_verdade)
    assert mes.parada and list(cfg.pasta_temp.iterdir()) == []


def test_parada_no_lote_de_verdade_mantem_pendentes(cfg, monkeypatch):
    Roteiro(monkeypatch, lote=Counter({Destino.FALHA_AO_GRAVAR: 1}))
    mes = lh.rodar_mes(cfg, lh.Mes(date(2020, 3, 1)), executar_de_verdade=True)
    assert "falha ao gravar" in mes.parada and [p.name for p in cfg.pasta_temp.iterdir()] == ["2020-03.pdf"]



# ----------------------------------------------------------------------------
# Pastas por ano (dados/historico/AAAA/AAAA-MM)
# ----------------------------------------------------------------------------


def test_pasta_do_mes_fica_dentro_do_ano():
    assert lh.pasta_do_mes("2020-03") == lh.PASTA_HISTORICO / "2020" / "2020-03"


def _manifesto(pasta: Path, **arquivos) -> None:
    from dbf_cepe import captura

    pasta.mkdir(parents=True, exist_ok=True)
    captura.gravar_manifesto(pasta, {nome: {"sha256": valor} for nome, valor in arquivos.items()})


def test_reorganizar_move_a_pasta_inteira_quando_o_destino_nao_existe(tmp_path):
    historico = tmp_path / "historico"
    _manifesto(historico / "2010-03", **{"20100301_PoderExecutivo.pdf": "a"})
    (historico / "2021").mkdir()  # pasta de ano: não é mês antigo
    (juncao,) = lh.reorganizar(historico)
    assert juncao.mover_pasta and juncao.nova == historico / "2010" / "2010-03"
    assert (historico / "2010-03").exists()  # simulação: nada mudou
    lh.reorganizar(historico, mover=True)
    assert (historico / "2010" / "2010-03" / "manifesto.json").exists()
    assert not (historico / "2010-03").exists()
    assert lh.pastas_no_formato_antigo(historico) == []


def test_reorganizar_junta_com_o_mes_que_ja_esta_na_pasta_do_ano(tmp_path):
    """Caso de 2010-09: o mês foi baixado de novo numa pasta solta depois da reorganização."""
    from dbf_cepe import captura

    historico = tmp_path / "historico"
    nova, antiga = historico / "2010" / "2010-09", historico / "2010-09"
    _manifesto(nova, **{"20100901_PoderExecutivo.pdf": "a"})
    (nova / "20100901_PoderExecutivo.pdf").write_bytes(b"caderno 1")
    _manifesto(antiga, **{"20100901_PoderExecutivo.pdf": "a", "20100902_PoderExecutivo.pdf": "b"})
    (antiga / "20100901_PoderExecutivo.pdf").write_bytes(b"caderno 1")  # idêntico
    (antiga / "20100902_PoderExecutivo.pdf").write_bytes(b"caderno 2")  # novo
    (antiga / "limpeza_simulada.json").write_text("{}", encoding="utf-8")
    (juncao,) = lh.reorganizar(historico)
    assert not juncao.conflitos and not juncao.mover_pasta
    assert juncao.mover == ["20100902_PoderExecutivo.pdf"] and juncao.repetidos == ["20100901_PoderExecutivo.pdf"]
    assert (antiga / "20100902_PoderExecutivo.pdf").exists()  # simulação
    lh.reorganizar(historico, mover=True)
    assert not antiga.exists()
    assert sorted(p.name for p in nova.iterdir()) == [
        "20100901_PoderExecutivo.pdf", "20100902_PoderExecutivo.pdf", "manifesto.json"]
    assert set(captura.ler_manifesto(nova)) == {"20100901_PoderExecutivo.pdf", "20100902_PoderExecutivo.pdf"}


@pytest.mark.parametrize("conflito", ["arquivo", "manifesto", "subpasta"])
def test_reorganizar_com_conflito_nao_mexe_em_nada(tmp_path, conflito):
    historico = tmp_path / "historico"
    nova, antiga = historico / "2010" / "2010-09", historico / "2010-09"
    _manifesto(nova, **{"20100901_PoderExecutivo.pdf": "a"})
    (nova / "20100901_PoderExecutivo.pdf").write_bytes(b"caderno 1")
    _manifesto(antiga, **{"20100901_PoderExecutivo.pdf": "b" if conflito == "manifesto" else "a"})
    (antiga / "20100901_PoderExecutivo.pdf").write_bytes(b"outro" if conflito == "arquivo" else b"caderno 1")
    (antiga / "20100902_PoderExecutivo.pdf").write_bytes(b"caderno 2")
    if conflito == "subpasta":
        (antiga / "sub").mkdir()
    antes = sorted(p.relative_to(historico).as_posix() for p in historico.rglob("*"))
    (juncao,) = lh.reorganizar(historico, mover=True)
    assert juncao.conflitos
    assert sorted(p.relative_to(historico).as_posix() for p in historico.rglob("*")) == antes
    assert "NÃO mexida" in lh.descrever(juncao, True)[0]


def test_main_recusa_comecar_com_pasta_no_formato_antigo(cfg, monkeypatch, capsys, tmp_path):
    historico = tmp_path / "historico"
    (historico / "2020-03").mkdir(parents=True)
    monkeypatch.setattr(lh, "PASTA_HISTORICO", historico)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-04", "--ate", "2020-04"]) == 2
    assert "--reorganizar --executar" in capsys.readouterr().err
    assert lh.main(["--reorganizar"]) == 0
    assert "(simulação)" in capsys.readouterr().out
    assert lh.main(["--reorganizar", "--executar"]) == 0
    assert (historico / "2020" / "2020-03").is_dir()
    with pytest.raises(SystemExit):
        lh.main(["--reorganizar", "--de", "2020-03"])


COMUM = {"url": "u", "tamanho": 10, "sha256": "abc"}
PROCESSADO = {"processado_em": "2026-11-18T12:58:05", "processamento": {"decretos": 3}}


def _dois_manifestos(tmp_path, solta: dict, do_ano: dict):
    from dbf_cepe import captura

    historico = tmp_path / "historico"
    nova, antiga = historico / "2010" / "2010-09", historico / "2010-09"
    nova.mkdir(parents=True)
    antiga.mkdir()
    captura.gravar_manifesto(nova, {"20100901_PoderExecutivo.pdf": do_ano})
    captura.gravar_manifesto(antiga, {"20100901_PoderExecutivo.pdf": solta})
    (nova / "20100901_PoderExecutivo.pdf").write_bytes(b"caderno")
    (antiga / "20100901_PoderExecutivo.pdf").write_bytes(b"caderno")
    return historico, nova, antiga


def test_mes_baixado_duas_vezes_e_processado_na_pasta_solta_e_juntado(tmp_path):
    """Caso de 2010-09 (18/11/2026): os mesmos 37 cadernos nas duas pastas; a do ano baixada em
    16/11 e nunca processada; a solta baixada em 17/11 e processada em 18/11."""
    from dbf_cepe import captura

    historico, nova, antiga = _dois_manifestos(
        tmp_path,
        solta={**COMUM, "baixado_em": "2026-11-17T19:04:48+00:00", **PROCESSADO},
        do_ano={**COMUM, "baixado_em": "2026-11-16T18:57:55+00:00"},
    )
    (juncao,) = lh.reorganizar(historico)
    assert juncao.conflitos == [] and juncao.entradas_combinadas == 1
    assert "mantido o processamento" in lh.descrever(juncao, False)[0]
    lh.reorganizar(historico, mover=True)
    assert not antiga.exists()
    entrada = captura.ler_manifesto(nova)["20100901_PoderExecutivo.pdf"]
    assert entrada == {**COMUM, "baixado_em": "2026-11-16T18:57:55+00:00", **PROCESSADO}


@pytest.mark.parametrize(
    ("solta", "do_ano"),
    [
        ({**COMUM, "sha256": "outro", **PROCESSADO}, COMUM),  # outro arquivo
        ({**COMUM, **PROCESSADO}, {**COMUM, "processado_em": "x", "processamento": {"decretos": 1}}),  # dois processamentos
        ({**COMUM, "apagado_em": "2026-11-18"}, COMUM),  # apagado numa das pastas
    ],
)
def test_entradas_que_nao_se_combinam(tmp_path, solta, do_ano):
    assert lh.combinar_entradas(solta, do_ano) is None
    historico, _, antiga = _dois_manifestos(tmp_path, solta, do_ano)
    (juncao,) = lh.reorganizar(historico, mover=True)
    assert juncao.conflitos and antiga.exists()


def test_conflito_de_manifesto_mostra_os_campos_diferentes(tmp_path):
    historico, _, _ = _dois_manifestos(
        tmp_path, {**COMUM, "baixado_em": "2026-11-17", "url": "outra"}, {**COMUM, "baixado_em": "2026-11-10"}
    )
    (juncao,) = lh.reorganizar(historico)
    texto = "\n".join(juncao.conflitos)
    assert "baixado_em (1)" in texto and "url (1)" in texto
    assert "baixado_em: pasta solta 2026-11-17 | pasta do ano 2026-11-10" in texto


# Antes de 2004 a fonte é o acervo digitalizado (decisão de 10/12/2026: a fonte sai do mês).
def test_fonte_pelo_mes():
    assert lh.Mes(date(2003, 12, 1)).fonte == "acervo"
    assert lh.Mes(date(1999, 1, 1)).fonte == "acervo"
    assert lh.Mes(date(2004, 1, 1)).fonte == "s3"


class AcervoFalso:
    """O acervo sem rede e sem Tesseract: `chamadas` são os downloads, `ocr` as pastas lidas pelo
    OCR. `erro`: o download falha depois de `dias_antes_do_erro` dias; `erro_no_ocr`: os dias
    ficam com o OCR pendente. `erro` também pode ser a própria exceção (SiteForaDoAr, por exemplo);
    `erros_por_mes` ({"1999-04": erro}): o erro só nesses meses."""

    def __init__(self, monkeypatch, dias=("1999/11/30",), erro=None, erro_no_ocr=None, dias_antes_do_erro=0,
                 erros_por_mes=None):
        self.chamadas: list[str] = []
        self.ocr: list[str] = []
        self.baixados: dict[str, list[str]] = {}  # pasta -> dias completos
        self.feitos: set[str] = set()  # pastas com o OCR feito

        def baixar_mes(acervo, mes, saida, *, registro=None, resultado=None, **_):
            self.chamadas.append(f"acervo {mes} em {saida.as_posix()}")
            erro_do_mes = (erros_por_mes or {}).get(mes, erro)
            completos = list(dias[:dias_antes_do_erro] if erro_do_mes else dias)
            resultado.dias.extend(completos)
            resultado.paginas += 32 * len(completos)
            resultado.baixadas += 32 * len(completos)
            if completos:
                self.baixados[saida.as_posix()] = completos
            if erro_do_mes:
                raise (erro_do_mes if isinstance(erro_do_mes, Exception)
                       else lh.acervo_sdoe.ErroAcervo(erro_do_mes))
            return resultado

        def fazer_ocr_do_mes(saida, *, cfg_ocr=None, registro=None, resultado=None, **_):
            self.ocr.append(saida.as_posix())
            completos = self.baixados.get(saida.as_posix(), [])
            for d in completos:
                if d not in resultado.dias:
                    resultado.dias.append(d)
                    resultado.paginas += 32
            if erro_no_ocr:
                resultado.ocr_pendente.update({d: erro_no_ocr for d in completos})
                return resultado
            self.feitos.add(saida.as_posix())
            resultado.decretos.update({d: ["21.878", "21.879"] for d in completos})
            resultado.conferidos, resultado.corrigidos, resultado.a_revisar = 8, 2, 1
            return resultado

        def dias_sem_ocr(saida):
            return [] if saida.as_posix() in self.feitos else list(self.baixados.get(saida.as_posix(), []))

        monkeypatch.setattr(lh.acervo_sdoe, "baixar_mes", baixar_mes)
        monkeypatch.setattr(lh.acervo_sdoe, "fazer_ocr_do_mes", fazer_ocr_do_mes)
        monkeypatch.setattr(lh.acervo_sdoe, "dias_baixados", lambda saida: self.baixados.get(saida.as_posix(), []))
        monkeypatch.setattr(lh.acervo_sdoe, "dias_sem_ocr", dias_sem_ocr)
        monkeypatch.setattr(lh.acervo_sdoe, "abrir_acervo", lambda cfg: object())


def test_mes_do_acervo_so_baixa_e_faz_ocr(cfg, monkeypatch):
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    mes = lh.Mes(date(1999, 11, 1))
    lh._baixar_cada_mes(cfg, [mes])
    lh.processar_mes(cfg, mes, executar_de_verdade=True)
    assert not mes.parada
    assert a.chamadas == ["acervo 1999-11 em dados/historico/1999/1999-11"]
    assert a.ocr == ["dados/historico/1999/1999-11"]
    assert r.chamadas == []  # nada de captura do S3, separação, lote ou limpeza
    resumo = lh.resumo_do_mes(mes)
    assert "acervo digitalizado, 1 dia(s), 32 página(s)" in resumo and "2 decreto(s)" in resumo
    assert "CNPJ/CACEPE 8 confere(m) e 2 corrigido(s), 1 a revisar" in resumo
    assert "nada vai para a base | ok" in resumo


@pytest.mark.parametrize(("ajustes", "trecho"), [
    ({"dias": ()}, "não tem o Poder Executivo"),
    ({"erro": "HTTP Error 500"}, "acervo digitalizado: HTTP Error 500"),
])
def test_mes_do_acervo_com_problema_para(cfg, monkeypatch, ajustes, trecho):
    AcervoFalso(monkeypatch, **ajustes)
    mes = lh.rodar_mes(cfg, lh.Mes(date(1999, 11, 1)), executar_de_verdade=False)
    assert trecho in mes.parada and "PAROU" in lh.resumo_do_mes(mes)


def test_main_do_acervo_ao_s3_sem_escolher_a_fonte(cfg, monkeypatch, capsys):
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2003-12", "--ate", "2004-01"]) == 0
    assert a.chamadas == ["acervo 2003-12 em dados/historico/2003/2003-12"]
    assert a.ocr == ["dados/historico/2003/2003-12"]
    assert [c for c in r.chamadas if c.startswith("baixar")] == ["baixar 2004-01 s3 em dados/historico/2004/2004-01"]
    saida = capsys.readouterr().out
    assert "MÊS 2003-12 (fonte acervo)" in saida and "Meses do acervo digitalizado (2003-12)" in saida


# O mês do acervo roda inteiro (download e OCR) na fase de download, o OCR depois do download de
# todos os meses (decisão de 14/12/2026), e nada dele vai para a base.
def test_acervo_com_so_baixar_baixa_e_faz_o_ocr(cfg, monkeypatch, capsys):
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2003-12", "--ate", "2004-01", "--so-baixar"]) == 0
    assert a.chamadas == ["acervo 2003-12 em dados/historico/2003/2003-12"]
    assert r.chamadas == ["baixar 2004-01 s3 em dados/historico/2004/2004-01"]
    saida = capsys.readouterr().out
    assert "2003-12: acervo digitalizado, 1 dia(s), 32 página(s)" in saida
    # O OCR vem depois do download do mês seguinte (o do S3).
    assert saida.index("FIM DO DOWNLOAD DE 2004-01") < saida.index("OCR DO ACERVO 2003-12")


def test_acervo_com_so_processar_nao_usa_a_rede_e_nao_para(cfg, monkeypatch, tmp_path, capsys):
    r, a = Roteiro(monkeypatch), AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    monkeypatch.chdir(tmp_path)
    pasta = lh.pasta_do_mes("2004-01")
    pasta.mkdir(parents=True)
    (pasta / "20040102_PoderExecutivo.pdf").write_bytes(b"%PDF")
    assert lh.main(["--de", "2003-12", "--ate", "2004-01", "--so-processar"]) == 0
    assert a.chamadas == a.ocr == [] and "comparar" in r.chamadas
    assert "2003-12: acervo digitalizado, nada a processar (sem dias baixados na pasta) | ok" in capsys.readouterr().out


def test_falha_no_acervo_nao_impede_o_download_do_mes_seguinte(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch)
    AcervoFalso(monkeypatch, erro="HTTP Error 500")
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2003-12", "--ate", "2004-01"]) == 1
    assert [c for c in r.chamadas if c.startswith("baixar")] == ["baixar 2004-01 s3 em dados/historico/2004/2004-01"]
    assert "comparar" not in r.chamadas  # o processamento para no mês do acervo
    saida = capsys.readouterr().out
    assert "FALHA NO DOWNLOAD: acervo digitalizado: HTTP Error 500" in saida
    assert "PAROU: acervo digitalizado: HTTP Error 500" in saida


def test_erro_do_ocr_nao_e_falha_de_download(cfg, monkeypatch, capsys):
    r = Roteiro(monkeypatch)
    a = AcervoFalso(monkeypatch, erro_no_ocr="página 994: o Tesseract falhou (Tesseract process timeout)")
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2003-12", "--ate", "2004-01", "--so-baixar"]) == 0
    assert a.chamadas == ["acervo 2003-12 em dados/historico/2003/2003-12"]
    assert [c for c in r.chamadas if c.startswith("baixar")] == ["baixar 2004-01 s3 em dados/historico/2004/2004-01"]
    saida = capsys.readouterr().out
    assert "FALHA NO DOWNLOAD" not in saida
    assert "2003-12: acervo digitalizado, 1 dia(s), 32 página(s) (32 baixada(s) agora)" in saida
    assert "baixado; OCR PENDENTE: 1 dia(s) sem OCR (1999/11/30: página 994" in saida
    # O --so-processar refaz o OCR com o que está na pasta (sem rede); pendente de novo, o mês para.
    mes = lh.processar_mes(cfg, lh.Mes(date(2003, 12, 1)), executar_de_verdade=False)
    assert a.chamadas == ["acervo 2003-12 em dados/historico/2003/2003-12"] and len(a.ocr) == 2
    assert mes.parada.startswith("OCR PENDENTE: 1 dia(s) sem OCR")


def test_falha_no_meio_do_download_mostra_o_que_ja_veio(cfg, monkeypatch):
    a = AcervoFalso(monkeypatch, dias=("1999/04/01", "1999/04/03"), erro="página 994: sem imagem", dias_antes_do_erro=1)
    mes = lh.Mes(date(1999, 4, 1))
    lh._baixar_cada_mes(cfg, [mes])
    resumo = lh.resumo_do_download(mes)
    assert "1999-04: acervo digitalizado, 1 dia(s), 32 página(s) (32 baixada(s) agora)" in resumo
    assert "FALHA NO DOWNLOAD: acervo digitalizado: página 994: sem imagem" in resumo
    assert a.ocr == ["dados/historico/1999/1999-04"]  # o dia completo já tem o OCR


def test_ocr_dos_meses_vem_depois_do_download_de_todos(cfg, monkeypatch):
    a = AcervoFalso(monkeypatch)
    ordem: list[str] = []
    baixar, ler = lh.acervo_sdoe.baixar_mes, lh.acervo_sdoe.fazer_ocr_do_mes
    monkeypatch.setattr(lh.acervo_sdoe, "baixar_mes", lambda *x, **k: (ordem.append("baixar"), baixar(*x, **k))[1])
    monkeypatch.setattr(lh.acervo_sdoe, "fazer_ocr_do_mes", lambda *x, **k: (ordem.append("ocr"), ler(*x, **k))[1])
    lh._baixar_cada_mes(cfg, [lh.Mes(date(1999, 1, 1)), lh.Mes(date(1999, 2, 1))])
    assert ordem == ["baixar", "baixar", "ocr", "ocr"] and len(a.chamadas) == 2


@pytest.mark.parametrize(("segundos", "texto"), [(4.6, "5 s"), (725, "12 min 05 s"), (7380, "2 h 03 min")])
def test_duracao_legivel(segundos, texto):
    assert lh.duracao_legivel(segundos) == texto


def test_resumo_final_mostra_o_tempo_do_download(cfg, monkeypatch, capsys):
    Roteiro(monkeypatch)
    AcervoFalso(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2003-12", "--ate", "2004-01"]) == 0
    saida = capsys.readouterr().out
    assert "Tempo do download e do OCR do acervo:" in saida
    assert saida.index("Tempo do download") > saida.index("RESUMO DO LOTE HISTÓRICO")


# ----------------------------------------------------------------------------
# Mês até um dia (rotina diária)
# ----------------------------------------------------------------------------


def test_mes_ate_hoje_baixa_so_ate_o_dia(cfg, monkeypatch):
    periodos = []
    r = Roteiro(monkeypatch)
    original = lh.capturar
    monkeypatch.setattr(lh, "capturar", lambda c, i, f, s, fonte, **k: periodos.append((i, f)) or original(c, i, f, s, fonte, **k))
    lh.rodar_mes(cfg, lh.Mes(date(2026, 12, 1), ate=date(2026, 12, 15)), executar_de_verdade=True, limpar=False)
    assert periodos == [(date(2026, 12, 1), date(2026, 12, 15))] and r.chamadas[-1] == "lote"
    assert lh.Mes(date(2026, 11, 1), ate=date(2026, 12, 15)).ultimo_dia == date(2026, 11, 30)


def test_mes_em_andamento_sem_caderno_nao_e_parada(cfg, monkeypatch):
    r = Roteiro(monkeypatch, baixados=0)
    mes = lh.rodar_mes(cfg, lh.Mes(date(2026, 12, 1), ate=date(2026, 12, 1)), True, limpar=False,
                       exigir_cadernos=False)
    assert not mes.parada and mes.nota == "nenhum caderno de 01/12 a 01/12"
    assert [c.split()[0] for c in r.chamadas] == ["baixar"]
    assert "nenhum caderno de 01/12 a 01/12 | ok" in lh.resumo_do_mes(mes)


# ----------------------------------------------------------------------------
# Próximo mês da rotina diária
# ----------------------------------------------------------------------------


def test_anotar_mes_concluido_so_avanca(tmp_path):
    caminho = tmp_path / "rotina.json"
    assert lh.anotar_mes_concluido(date(2026, 11, 1), caminho) and lh.ler_proximo_mes(caminho) == date(2026, 12, 1)
    assert not lh.anotar_mes_concluido(date(2020, 3, 1), caminho)  # um mês antigo rodado de novo
    assert lh.ler_proximo_mes(caminho) == date(2026, 12, 1)
    assert lh.anotar_mes_concluido(date(2026, 12, 1), caminho) and lh.ler_proximo_mes(caminho) == date(2027, 1, 1)


@pytest.mark.parametrize(("extra", "anotado"), [(["--executar"], date(2020, 5, 1)), ([], None)])
def test_main_executar_anota_o_ultimo_mes_concluido(cfg, monkeypatch, extra, anotado):
    Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-04", *extra]) == 0
    assert lh.ler_proximo_mes() == anotado


def test_main_base_nova_passa_as_opcoes_adiante(cfg, monkeypatch):
    r = Roteiro(monkeypatch)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    argumentos = ["--de", "2020-03", "--ate", "2020-03", "--executar", "--permitir-pasta-vazia", "--rebaixar-apagados"]
    assert lh.main(argumentos) == 0
    assert r.rebaixar_apagados == [True] and r.permitir_pasta_vazia == [True] * 4
    for pdf in cfg.pasta_temp.iterdir():  # o dublê do lote não esvazia pendentes
        pdf.unlink()
    r = Roteiro(monkeypatch)
    assert lh.main(["--de", "2020-03", "--ate", "2020-03"]) == 0
    assert r.rebaixar_apagados == [False] and r.permitir_pasta_vazia == [False] * 3


@pytest.mark.parametrize("argumentos", [
    ["--de", "2020-03", "--ate", "2020-03", "--so-processar", "--rebaixar-apagados"],
    ["--automatico", "--permitir-pasta-vazia"],
    ["--automatico", "--rebaixar-apagados"],
])
def test_main_recusa_combinacoes_da_base_nova(argumentos):
    with pytest.raises(SystemExit) as saida:
        lh.main(argumentos)
    assert saida.value.code == 2


def test_main_base_vazia_com_registro_cheio_sai_com_erro_e_sem_traceback(cfg, monkeypatch, capsys):
    from dbf_cepe.pipeline.duplicidade import PastaDbfIndisponivel

    Roteiro(monkeypatch)

    def recusa(*args, **kwargs):
        raise PastaDbfIndisponivel("A pasta da DBF está vazia, mas o registro de publicações tem 3 arquivo(s)")

    monkeypatch.setattr(lh, "relatorio_dos_cadernos", recusa)
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-03", "--permitir-pasta-vazia"]) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_main_mes_com_problema_nao_anota(cfg, monkeypatch):
    Roteiro(monkeypatch, lote=Counter({Destino.FALHA_AO_GRAVAR: 1}))
    monkeypatch.setattr(lh, "carregar_configuracao", lambda: cfg)
    assert lh.main(["--de", "2020-03", "--ate", "2020-04", "--executar"]) == 1
    assert lh.ler_proximo_mes() is None


def test_notificacao_nao_repete_o_resumo_do_fim_do_download_do_mes():
    # Rodada de 16/12/2026: "1999-06 | 1999-06: acervo digitalizado, 4 dia(s), ..." vinha nos avisos, com
    # outra contagem de dias que a do resumo final do mesmo mês.
    avisos = [
        "1999-06 | 1999-06: acervo digitalizado, 4 dia(s), 68 página(s) (0 baixada(s) agora), OCR depois do "
        "download dos meses | FALHA NO DOWNLOAD: acervo digitalizado: o acervo não respondeu",
        "1999-06 | 1999/06/01: a página 1 ficou sem OCR (passou do tempo duas vezes)",
        "Havia uma trava de mais de 11:30:00, de uma rodada que não terminou; foi desfeita.",
        "1999-09 | 1999-09: acervo digitalizado, 2 dia(s) | ok",  # de um mês fora da rodada: fica
    ]
    assert lh.avisos_sem_os_resumos(avisos, ["1999-06", "1999-07"]) == avisos[1:]


def test_notificacao_nao_repete_as_linhas_do_resumo_da_fila():
    # Rodadas de 16 e 17/12/2026: a lista de pendentes vinha na notificação e de novo nos avisos.
    avisos = [
        "Pendentes de download (vão primeiro na próxima rodada, sem ocupar a vaga dos novos): 1999-06, 1999-07.",
        "Os meses com falha vão primeiro na próxima rodada (o manifesto não baixa o que já veio).",
        "Não começaram (limite de tempo da rodada): 1999-10; ficam para a próxima rodada.",
        "1999-06 | 1999/06/01: a página 1 ficou sem OCR (passou do tempo duas vezes)",
    ]
    assert [a for a in avisos if not lh._sem_o_mes(a).startswith(lh._JA_NA_NOTIFICACAO)] == avisos[3:]
