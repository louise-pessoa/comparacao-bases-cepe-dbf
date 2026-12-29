"""Etapa 1 da base nova: lista os decretos e editais de 1999 a 2003 citados pela base.

Lê os PDFs da base nova (PASTA_DBF) e, se configurada, da base da DBF (PASTA_DBF_REFERENCIA, como
lista extra de pistas) e grava um CSV com um ato citado por linha: espécie, número, ano (citado ou
estimado pelo número do decreto), os tipos de referência (prorrogação, alteração, errata...), quem
cita, a origem (base nova, base da DBF ou as duas) e se o ato já está na base nova. As etapas
seguintes buscam os atos da lista no acervo do Diário e, se falhar, na ALEPE. Regras em
src/dbf_cepe/pipeline/citacoes.py.

Só lê: nenhum PDF das bases é movido, renomeado ou alterado. O CSV não pode ficar dentro de
nenhuma das duas bases. Os PDFs sem texto (imagem) não são lidos: o resumo os conta.

Uso (da raiz do repositório):
    python -m ferramentas.citacoes_antigas                       # 1999 a 2003, CSV ao lado do registro
    python -m ferramentas.citacoes_antigas --sem-referencia      # só a base nova
    python -m ferramentas.citacoes_antigas --de-ano 1995 --ate-ano 2003 --saida dados/citacoes.csv
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from dbf_cepe import saida
from dbf_cepe.config import ErroConfiguracao, carregar_configuracao
from dbf_cepe.pipeline import citacoes
from dbf_cepe.pipeline.registro import ErroRegistro, Registro

_AVISAR_A_CADA = 500


class ErroDeUso(Exception):
    """Opção ou configuração que impede o levantamento."""


def _dentro(caminho: Path, pasta: Path | None) -> bool:
    return pasta is not None and caminho.resolve().is_relative_to(pasta.resolve())


def destino_padrao(registro: Path, de_ano: int, ate_ano: int) -> Path:
    """Ao lado do registro de publicações: com a base nova, em dados/base_nova (docs/uso.md)."""
    return registro.parent / f"citacoes_{de_ano}_a_{ate_ano}.csv"


def resumo(resultado: citacoes.ResultadoDasCitacoes, destino: Path) -> list[str]:
    linhas = [saida.titulo("ATOS ANTIGOS CITADOS PELA BASE")]
    for origem, lidos in resultado.arquivos_lidos.items():
        sem_texto = len(resultado.sem_texto.get(origem, []))
        linhas.append(f"{origem}: {lidos} PDF(s) lido(s)" + (f", {sem_texto} sem texto (imagem), não lido(s)"
                                                             if sem_texto else ""))
    atos = resultado.atos
    a_buscar = [a for a in atos if not a.na_base_nova]
    linhas.append(f"Atos citados no período: {len(atos)} ({len(a_buscar)} a buscar; "
                  f"{len(atos) - len(a_buscar)} já na base nova).")
    situacoes = Counter(a.situacao for a in atos)
    if situacoes[citacoes.ANO_A_CONFIRMAR]:
        linhas.append(f"  {situacoes[citacoes.ANO_A_CONFIRMAR]} com o ano a confirmar (estimado pelo número, "
                      "ou citado com anos diferentes): confira a coluna ano_estimado.")
    por_especie = Counter(a.especie for a in a_buscar)
    for especie, quantidade in sorted(por_especie.items()):
        linhas.append(f"  a buscar, {especie.lower()}: {quantidade}")
    origens = Counter(" e ".join(sorted({c.origem for c in a.citacoes})) for a in a_buscar)
    for origem, quantidade in sorted(origens.items()):
        linhas.append(f"  a buscar, citado só na {origem}: {quantidade}" if " e " not in origem
                      else f"  a buscar, citado nas duas bases: {quantidade}")
    if resultado.editais_sem_ano:
        linhas.append(f"Citações a edital sem o ano (não entram: a numeração recomeça todo ano): "
                      f"{resultado.editais_sem_ano}.")
    linhas.append(f"Atos citados de outros anos (fora da lista): {resultado.fora_do_periodo}.")
    linhas.append(f"CSV: {destino}")
    return linhas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--de-ano", type=int, default=citacoes.DE_ANO_PADRAO, metavar="AAAA",
                        help=f"primeiro ano dos atos citados (padrão {citacoes.DE_ANO_PADRAO})")
    parser.add_argument("--ate-ano", type=int, default=citacoes.ATE_ANO_PADRAO, metavar="AAAA",
                        help=f"último ano dos atos citados (padrão {citacoes.ATE_ANO_PADRAO})")
    parser.add_argument("--sem-referencia", action="store_true",
                        help="não lê a base da DBF (PASTA_DBF_REFERENCIA), só a base nova")
    parser.add_argument("--saida", type=Path, metavar="CSV",
                        help="onde gravar o CSV (padrão: ao lado do registro de publicações)")
    args = parser.parse_args(argv)
    if args.de_ano > args.ate_ano:
        parser.error("--de-ano não pode ser depois de --ate-ano")
    try:
        cfg = carregar_configuracao()
        if cfg.pasta_dbf is None:
            raise ErroDeUso("PASTA_DBF não está no .env: aponte a pasta da base nova")
        referencia = None if args.sem_referencia else cfg.pasta_dbf_referencia
        destino = args.saida or destino_padrao(cfg.registro, args.de_ano, args.ate_ano)
        if destino.suffix.casefold() != ".csv":
            raise ErroDeUso(f"--saida precisa terminar em .csv: {destino}")
        for nome, pasta in (("PASTA_DBF", cfg.pasta_dbf), ("PASTA_DBF_REFERENCIA", cfg.pasta_dbf_referencia)):
            if _dentro(destino, pasta):
                raise ErroDeUso(f"O CSV ({destino}) não pode ficar dentro da base ({nome}={pasta})")
        registro = Registro.carregar(cfg.registro)
    except (ErroDeUso, ErroConfiguracao, ErroRegistro) as erro:
        saida.imprimir_erro(str(erro))
        return 2

    def progresso(origem: str, i: int, total: int) -> None:
        if i == 1 or i % _AVISAR_A_CADA == 0 or i == total:
            print(f"{origem}: {i} de {total} PDF(s)", file=sys.stderr, flush=True)

    try:
        resultado = citacoes.levantar(cfg.pasta_dbf, registro, referencia, args.de_ano, args.ate_ano, progresso)
        citacoes.gravar_csv(resultado.atos, destino)
    except (citacoes.ErroCitacoes, OSError) as erro:
        saida.imprimir_erro(str(erro))
        return 2
    except KeyboardInterrupt:
        saida.imprimir_erro("Interrompido (Ctrl+C). Nada foi gravado.")
        return 130
    print("\n".join(resumo(resultado, destino)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
