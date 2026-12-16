"""Ferramenta auxiliar (fora do pipeline): mede, com os cadernos e a base que já estão no disco,
como a comparação com a base lida por OCR (fase 5 do plano, docs/plano_ocr.md) decide. Não baixa
nada.

Para cada decreto da DBF dos cadernos (aprovado na leitura em cascata) cujo arquivo na base é
imagem ou tem texto ilegível, lê a base por OCR e conta as diferenças que o OCR não explica
(`pipeline/comparacao_ocr.py`, a medida que decide desde 19/11/2026: duplicata só com 0). Como
controle, compara também cada decreto com o OCR da base de OUTRO número (os decretos têm muito
texto padrão em comum): a regra só separa se nenhum par de controle ficar com 0. Mostra também a
regra do período ruim (`comparacao_ocr.decidir_em_periodo_ruim`) nos dois grupos e lista os pares
de mesmo número com diferença não explicada, para conferir à mão se é erro do OCR ou outro texto
de verdade (republicação).

`--releitura` relê pelo RapidOCR os números que divergem com confiança (`leitura/releitura.py`),
como faria o lote com OCR_RELEITURA=sim, e mostra quantos foram relidos, o que deu e o efeito na
decisão: quantos pares viram duplicata com e sem a releitura, no mesmo número e no controle (no
controle, nenhum pode virar duplicata). `--motor rapidocr` lê a página da base com o RapidOCR em vez do
Tesseract (a confiança dele está em outra escala; o lote continua com o Tesseract).

Só LÊ os cadernos e a base. Grava só o cache do OCR (PASTA_CACHE_OCR) e o JSON pedido em
--json. Usa o Tesseract e a base do .env (ou --base).

Uso:
    python -m ferramentas.medir_ocr dados/historico/2020
    python -m ferramentas.medir_ocr dados/historico/2020 --max-pares 50 --json medicao.json
    python -m ferramentas.medir_ocr dados/historico/2020 --releitura
    python -m ferramentas.medir_ocr dados/historico/2020 --motor rapidocr

Até 14/12/2026 havia também a calibração dos limiares de confiança com páginas de texto como
gabarito (a antiga parte A, que deu OCR_CONFIANCA_CRITICA=90 em 19/11/2026) e as medidas de
similaridade e cobertura (que não separaram o mesmo decreto de outro do mesmo modelo de texto e
foram trocadas pelas diferenças não explicadas). Saíram depois de usadas; estão no histórico do git.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from dbf_cepe.leitura.criterio import da_dbf
from dbf_cepe.leitura.reader import StatusLeitura, ler_pdf
from dbf_cepe.leitura.separador import ErroSeparacao
from dbf_cepe.pipeline.comparacao import palavras_com_origem
from dbf_cepe.pipeline.comparacao_ocr import (
    CONFERIR,
    DUPLICATA,
    NAO_COMPARADO,
    comparar_com_ocr,
    decidir_em_periodo_ruim,
)
from dbf_cepe.saida import imprimir_bloco_de_avisos, imprimir_erro, titulo

MAX_PAGINAS_DA_BASE = 10
FAIXAS_DE_DIFERENCAS = ((0, 0), (1, 1), (2, 2), (3, 5), (6, None))
MAX_PARES_LISTADOS = 40


def _pdfs(pastas: list[Path]) -> list[Path]:
    return sorted({p for pasta in pastas for p in ([pasta] if pasta.is_file() else pasta.rglob("*.pdf"))})


@dataclass
class Par:
    rotulo: str  # "20200115_PoderExecutivo.pdf p. 3 | Decreto 48563"
    arquivo_base: str
    texto_ato: str
    confianca_base: float
    palavras_base: tuple[tuple[str, float], ...] = ()  # (palavra, confiança) do OCR da base
    nao_explicadas: tuple[str, ...] = ()  # diferenças que o OCR não explica
    periodo_ruim: str = ""  # decisão pela regra do período ruim (comparacao_ocr.decidir_em_periodo_ruim)
    releitura: tuple[int, int, int] = (0, 0, 0)  # números relidos: conferem, confirmam a base, divergentes
    relidos: tuple[tuple[str, str, tuple[str, ...]], ...] = ()  # (caderno, base, cada releitura)
    # Com --releitura: o mesmo par comparado sem a releitura, para mostrar o efeito dela.
    sem_releitura: tuple[int, str] | None = None  # (diferenças não explicadas, decisão no período ruim)


def ler_base_por_ocr(pdf: Path, leitor) -> tuple[float, tuple[tuple, ...]]:
    """A confiança média do OCR de todas as páginas (até MAX_PAGINAS_DA_BASE) e as palavras com
    a confiança e a origem (para a releitura)."""
    with pymupdf.open(pdf) as doc:
        paginas = min(doc.page_count, MAX_PAGINAS_DA_BASE)
    lidas = [leitor.ler(pdf, numero) for numero in range(1, paginas + 1)]
    palavras_base = tuple(palavras_com_origem(pdf, lidas, getattr(getattr(leitor, "cfg", None), "dpi", 300)))
    confianca = sum(p[1] for p in palavras_base) / len(palavras_base) if palavras_base else 0.0
    return confianca, palavras_base


def _releitura(resultado) -> tuple[int, int, int]:
    return resultado.relidos_conferem, resultado.relidos_confirmam_a_base, resultado.relidos_divergentes


def _sem_releitura(texto_ato: str, palavras_base, confianca_critica: float) -> tuple[int, str]:
    resultado = comparar_com_ocr(texto_ato, palavras_base, confianca_critica)
    return len(resultado.nao_explicadas), decidir_em_periodo_ruim(resultado)


def _critica(leitor) -> float:
    cfg = getattr(leitor, "cfg", None)
    return getattr(cfg, "confianca_critica", 90.0)


def pares_da_base(
    pastas: list[Path], base: Path, leitor, max_pares: int | None, falhas: list[str], releitor=None
) -> list[Par]:
    from dbf_cepe.leitura.cascata import separar_em_cascata
    from dbf_cepe.pipeline.duplicidade import listar_nomes

    nomes = sorted(listar_nomes(base))
    pares: list[Par] = []
    vistos: set[str] = set()
    for caderno in _pdfs(pastas):
        try:
            atos = separar_em_cascata(caderno).atos
        except ErroSeparacao as erro:
            falhas.append(f"{caderno.name}: {erro}")
            continue
        for ato in atos:
            if ato.nivel_de_leitura is None or not da_dbf(ato):
                continue
            ano = ato.chave_ano
            if ato.especie.usa_ano and not ano:
                continue  # edital sem o ano no cabeçalho: o nome na base exige o ano
            for nome in (n for n in nomes if ato.especie.e_da_familia(n, ato.numero, ano)):
                if nome in vistos or ler_pdf(base / nome).status is not StatusLeitura.IMAGEM:
                    continue
                vistos.add(nome)
                try:
                    confianca, palavras_base = ler_base_por_ocr(base / nome, leitor)
                except Exception as erro:  # ErroOcr, PDF quebrado
                    falhas.append(f"{nome}: OCR falhou: {erro}")
                    continue
                resultado = comparar_com_ocr(ato.texto, palavras_base, _critica(leitor), releitor)
                sem_releitura = _sem_releitura(ato.texto, palavras_base, _critica(leitor)) if releitor else None
                pares.append(Par(
                    f"{caderno.name} p. {ato.pagina_inicial} | {ato.especie.nome} {ato.numero}{f'/{ano}' if ano else ''}", nome,
                    ato.texto, confianca, palavras_base,
                    tuple(str(d) for d in resultado.nao_explicadas), decidir_em_periodo_ruim(resultado),
                    _releitura(resultado), resultado.relidos, sem_releitura,
                ))
                if max_pares is not None and len(pares) >= max_pares:
                    return pares
    return pares


def controles(pares: list[Par], confianca_critica: float = 90.0, releitor=None) -> dict[str, list]:
    """Cada decreto contra o OCR da base do par SEGUINTE (outro número): "nao_explicadas"
    (quantas diferenças o OCR não explica), "periodo_ruim" (a decisão da regra do período ruim),
    a releitura e "exemplos_controle" (o par de controle com menos diferenças não explicadas e
    quais são)."""
    resultado: dict[str, list] = {medida: [] for medida in ("nao_explicadas", "periodo_ruim", "releitura", "relidos")}
    if len(pares) < 2:
        return resultado
    menor: tuple[int, str, list[str]] | None = None
    for i, par in enumerate(pares):
        outro = pares[(i + 1) % len(pares)]
        comparado = comparar_com_ocr(par.texto_ato, outro.palavras_base, confianca_critica, releitor)
        diferencas = comparado.nao_explicadas
        resultado["releitura"].append(_releitura(comparado))
        resultado["relidos"].extend(comparado.relidos)
        resultado["periodo_ruim"].append(decidir_em_periodo_ruim(comparado))
        resultado["nao_explicadas"].append(len(diferencas))
        if releitor is not None:
            resultado.setdefault("sem_releitura", []).append(
                _sem_releitura(par.texto_ato, outro.palavras_base, confianca_critica))
        if menor is None or len(diferencas) < menor[0]:
            menor = (len(diferencas), f"{par.rotulo} x base {outro.arquivo_base}", [str(d) for d in diferencas[:5]])
    resultado["exemplos_controle"] = [menor] if menor else []
    return resultado


def _faixa_de_diferencas(quantas: int) -> tuple[int, int | None]:
    return next(f for f in FAIXAS_DE_DIFERENCAS if quantas >= f[0] and (f[1] is None or quantas <= f[1]))


def _distribuicao_de_diferencas(valores: list[int]) -> str:
    contagem = Counter(_faixa_de_diferencas(v) for v in valores)
    rotulos = {(0, 0): "0", (1, 1): "1", (2, 2): "2", (3, 5): "3 a 5", (6, None): "6 ou mais"}
    return "; ".join(f"{rotulos[f]}: {contagem[f]}" for f in FAIXAS_DE_DIFERENCAS)


def _contar_decisoes(decisoes: list[str]) -> str:
    contagem = Counter(decisoes)
    return "; ".join(f"{d}: {contagem[d]}" for d in (DUPLICATA, CONFERIR, NAO_COMPARADO))


def _linhas_periodo_ruim(pares: list[Par], controle: list[str]) -> list[str]:
    """A regra (c) do período de digitalização ruim, no mesmo número e no controle."""
    linhas = ["  REGRA DO PERÍODO RUIM (duplicata sem diferença; conferir se há número diferente lido com "
              "confiança; senão não comparado)",
              f"  mesmo número ({len(pares)} pares): {_contar_decisoes([p.periodo_ruim for p in pares])}"]
    if controle:
        linhas.append(f"  números diferentes ({len(controle)} pares, controle): {_contar_decisoes(controle)}")
        if controle.count(DUPLICATA):
            linhas.append("  ATENÇÃO: par de números diferentes como duplicata: a regra NÃO separa")
        else:
            linhas.append(f"  no controle, {controle.count(CONFERIR)} de {len(controle)} pegos (conferir); o resto "
                          "passaria como hoje, sem comparar")
    return linhas


def _linha_da_releitura(rotulo: str, releituras: list[tuple[int, int, int]]) -> str | None:
    conferem, base, divergentes = (sum(r[i] for r in releituras) for i in range(3))
    if not conferem + base + divergentes:
        return None
    return (f"  releitura, {rotulo}: {conferem + base + divergentes} número(s) relido(s); {conferem} conferem com o "
            f"caderno, {base} confirmam a leitura da base, {divergentes} divergentes")


def _linha_por_releitura(rotulo: str, relidos: list) -> str | None:
    """Quantas vezes cada releitura deu o número do caderno e o que o OCR leu (só os
    algarismos): para ver qual leitor erra."""
    from dbf_cepe.leitura.releitura import NOMES_DAS_RELEITURAS
    from dbf_cepe.pipeline.comparacao_ocr import _algarismos

    if not relidos:
        return None
    quantas = max(len(leituras) for _, _, leituras in relidos)
    nomes = NOMES_DAS_RELEITURAS if quantas == len(NOMES_DAS_RELEITURAS) else tuple(
        f"releitura {i + 1}" for i in range(quantas))
    caderno, base = [0] * quantas, [0] * quantas
    for numero_caderno, lido, leituras in relidos:
        do_caderno, da_base = _algarismos(numero_caderno), _algarismos(lido)
        for i, leitura in enumerate(leituras):
            algarismos = _algarismos(leitura)
            caderno[i] += algarismos == do_caderno
            base[i] += algarismos == da_base
    partes = "; ".join(f"{nome} {caderno[i]}/{base[i]}" for i, nome in enumerate(nomes))
    return f"  cada releitura, {rotulo} ({len(relidos)}), dá o caderno/dá a base: {partes}"


def _linhas_do_efeito_da_releitura(pares: list[Par], diferentes: dict[str, list]) -> list[str]:
    """Com --releitura: quantos pares viram duplicata (0 diferenças não explicadas) e a regra do
    período ruim, sem e com a releitura, no mesmo número e no controle."""
    if not pares or any(p.sem_releitura is None for p in pares):
        return []
    linhas = ["  EFEITO DA RELEITURA (sem -> com; no controle, nenhum par pode virar duplicata)"]
    grupos = [("mesmo número", [p.sem_releitura for p in pares], [len(p.nao_explicadas) for p in pares],
               [p.periodo_ruim for p in pares])]
    if diferentes.get("sem_releitura"):
        grupos.append(("controle", diferentes["sem_releitura"], diferentes.get("nao_explicadas", []),
                       diferentes.get("periodo_ruim", [])))
    for rotulo, sem, com_diferencas, com_periodo in grupos:
        antes = sum(1 for quantas, _ in sem if quantas == 0)
        depois = sum(1 for quantas in com_diferencas if quantas == 0)
        linhas.append(f"  {rotulo} ({len(sem)} pares): duplicata (0 diferenças) {antes} -> {depois}; período ruim "
                      f"{_contar_decisoes([d for _, d in sem])} -> {_contar_decisoes(com_periodo)}")
    if len(grupos) > 1 and (any(q == 0 for q in grupos[1][2]) or DUPLICATA in grupos[1][3]):
        linhas.append("  ATENÇÃO: com a releitura, par de números diferentes como duplicata: a releitura NÃO é segura")
    return linhas


def tabela_diferencas(pares: list[Par], diferentes: dict[str, list]) -> str:
    """A medida que decide: diferenças que o OCR não explica, no mesmo número e no controle."""
    linhas = ["\n  DIFERENÇAS NÃO EXPLICADAS PELO OCR (a medida da fase 5; ver pipeline/comparacao_ocr.py)"]
    mesmos = [len(p.nao_explicadas) for p in pares]
    linhas.append(f"  mesmo número ({len(pares)} pares): {_distribuicao_de_diferencas(mesmos)}")
    controle = diferentes.get("nao_explicadas", [])
    if not controle:
        return "\n".join(linhas + ["  sugestão: (poucos pares para o controle)"])
    linhas.append(f"  números diferentes ({len(controle)} pares, controle): {_distribuicao_de_diferencas(controle)}")
    for rotulo, releituras in (("mesmo número", [p.releitura for p in pares]),
                               ("controle", diferentes.get("releitura", []))):
        if (linha := _linha_da_releitura(rotulo, releituras)) is not None:
            linhas.append(linha)
    for rotulo, relidos in (("mesmo número", [r for p in pares for r in p.relidos]),
                            ("controle", diferentes.get("relidos", []))):
        if (linha := _linha_por_releitura(rotulo, relidos)) is not None:
            linhas.append(linha)
    for quantas, rotulo, exemplos in diferentes.get("exemplos_controle", []):
        linhas.append(f"  controle com menos diferenças ({quantas}): {rotulo}")
        linhas += [f"      {e}" for e in exemplos]
    if min(controle) == 0:
        linhas.append("  ATENÇÃO: há par de números diferentes sem nenhuma diferença não explicada: a regra NÃO separa; "
                      "não use na fase 5 sem rever")
    else:
        duplicatas = sum(1 for q in mesmos if q == 0)
        linhas.append(f"  regra: duplicata se 0 diferenças não explicadas (o controle tem no mínimo {min(controle)}); "
                      f"{duplicatas} de {len(pares)} pares de mesmo número ficam como duplicata, o resto vai para conferir")
        tolerancias = [k for k in (1, 2) if k < min(controle)]
        if tolerancias:
            linhas.append("  se aceitasse até k diferenças não explicadas: " + "; ".join(
                f"k = {k}: {sum(1 for q in mesmos if q <= k)} de {len(pares)} como duplicata" for k in tolerancias))
    linhas += _linhas_periodo_ruim(pares, diferentes.get("periodo_ruim", []))
    linhas += _linhas_do_efeito_da_releitura(pares, diferentes)
    restantes = sorted((p for p in pares if p.nao_explicadas), key=lambda p: len(p.nao_explicadas))
    if restantes:
        linhas.append("  mesmo número com diferença não explicada (vão para conferir; olhe se é OCR ou texto diferente):")
        for par in restantes[:MAX_PARES_LISTADOS]:
            linhas.append(f"    {par.rotulo} | base {par.arquivo_base} | {len(par.nao_explicadas)} diferença(s), "
                          f"confiança do OCR {par.confianca_base:.0f}")
            linhas += [f"      {d}" for d in par.nao_explicadas[:3]]
        if len(restantes) > MAX_PARES_LISTADOS:
            linhas.append(f"    ... e mais {len(restantes) - MAX_PARES_LISTADOS} (lista completa no --json)")
    return "\n".join(linhas)


def tabela_base(pares: list[Par], diferentes: dict[str, list]) -> str:
    linhas = ["Pares da base (texto do caderno x OCR do PDF da base em imagem ou ilegível)"]
    if not pares:
        return "\n".join(linhas + ["  nenhum decreto da DBF dos cadernos tem arquivo em imagem na base"])
    return "\n".join(linhas) + tabela_diferencas(pares, diferentes)


# ----------------------------------------------------------------------------


def _leitor_e_base(base_pedida: Path | None):
    from dbf_cepe.config import carregar_configuracao
    from dbf_cepe.leitura import ocr

    cfg = carregar_configuracao()
    leitor = ocr.criar_leitor(cfg.ocr, cfg.cache_ocr)
    if leitor is None:
        raise ocr.ErroOcr("Tesseract não encontrado ou OCR_ATIVO=nao; rode python main.py --verificar-ocr")
    base = base_pedida or cfg.pasta_dbf
    if base is None:
        raise ValueError("informe a base com --base ou PASTA_DBF no .env")
    return leitor, base


def _leitores_da_base(leitor, motor: str, releitura: bool):
    """(quem lê a página da base, o releitor ou None). O releitor usa o RapidOCR."""
    from dbf_cepe.leitura.rapido import LeitorRapido, MotorRapido
    from dbf_cepe.leitura.releitura import Releitor

    rapido = MotorRapido() if motor == "rapidocr" or releitura else None
    leitor_da_base = LeitorRapido(leitor.cfg, leitor.cache, rapido) if motor == "rapidocr" else leitor
    return leitor_da_base, (Releitor(rapido) if releitura else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pastas", nargs="+", type=Path, help="cadernos ou pastas com cadernos (procura nas subpastas)")
    parser.add_argument("--base", type=Path, metavar="PASTA", help="base da DBF (padrão: PASTA_DBF do .env)")
    parser.add_argument("--max-pares", type=int, metavar="N", help="para depois de N pares")
    parser.add_argument("--json", type=Path, metavar="ARQUIVO", help="grava o resultado em JSON")
    parser.add_argument("--releitura", action="store_true",
                        help="relê pelo RapidOCR os números que divergem, como OCR_RELEITURA=sim")
    parser.add_argument("--motor", choices=("tesseract", "rapidocr"), default="tesseract",
                        help="motor que lê a página da base (padrão: tesseract)")
    args = parser.parse_args(argv)
    faltando = [p for p in args.pastas if not p.exists()]
    if faltando:
        imprimir_erro(f"Não encontrado: {', '.join(map(str, faltando))}")
        return 2
    try:
        leitor, base = _leitor_e_base(args.base)
    except Exception as erro:
        imprimir_erro(str(erro))
        return 2
    falhas: list[str] = []
    dados: dict[str, object] = {"tesseract": leitor.versao, "modelos": leitor.modelos}
    try:
        leitor_da_base, releitor = _leitores_da_base(leitor, args.motor, args.releitura)
    except Exception as erro:
        imprimir_erro(str(erro))
        return 2
    dados["motor"] = leitor_da_base.versao
    pares = pares_da_base(args.pastas, base, leitor_da_base, args.max_pares, falhas, releitor)
    diferentes = controles(pares, _critica(leitor), releitor)
    print(titulo("PARES CADERNO x BASE"))
    print(tabela_base(pares, diferentes))
    dados["base"] = {
        "pares": [{"rotulo": p.rotulo, "arquivo": p.arquivo_base, "confianca": p.confianca_base,
                   "nao_explicadas": list(p.nao_explicadas), "periodo_ruim": p.periodo_ruim,
                   "releitura": list(p.releitura), "relidos": [list(r) for r in p.relidos],
                   "sem_releitura": list(p.sem_releitura) if p.sem_releitura else None}
                  for p in pares],
        "diferentes": diferentes,
    }
    imprimir_bloco_de_avisos(falhas)
    if args.json:
        args.json.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
