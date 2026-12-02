"""Agente apurador de créditos: decide a destinação de cada compra e apura o crédito de IBS/CBS do período.

Lê as NF-e de compra com a apuração determinística (apurar_creditos), decide a destinação de cada item a
partir do perfil da empresa (insumo, revenda, ativo imobilizado, uso e consumo da atividade ou uso e
consumo pessoal), justifica a decisão e, quando não dá para saber, marca o item como indefinido e pergunta.

Os números não vêm do modelo: depois da resposta, o código roda a apuração de novo com as destinações
decididas e anexa o resultado. A apuração vai para revisão humana quando sobra valor em revisão, quando há
perguntas, quando um item foi tratado como uso pessoal sem justificativa ou quando o agente aponta notas ou
itens que não existem.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from contextlib import AsyncExitStack
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from .apuracao import Destinacao, ErroApuracao, apurar, ler_arquivos, validar_entrada
from .classificador import ErroClassificador as ErroAgente
from .classificador import Registro, _SessaoRegistrada, _texto_final
from .client import RtcClient

MODELO_PADRAO = "claude-opus-5-5"

FERRAMENTAS = (
    "apurar_creditos",
    "consultar_ncm",
    "consultar_classificacao_tributaria",
    "consultar_fundamentacao_legal",
)

SISTEMA = """\
Você é um especialista em créditos de IBS e CBS da Reforma Tributária do Consumo (LC 214/2025).
Sua tarefa é apurar o crédito das compras de uma empresa no período, a partir das NF-e de compra.

Quem calcula é a ferramenta apurar_creditos: ela lê as notas, aplica a tabela oficial de crédito de cada
cClassTrib, as vedações da lei e o regime do fornecedor, e soma os totais. Não some nem recalcule valores
por conta própria. Seu trabalho é decidir a DESTINAÇÃO de cada item, que a nota não informa:

- insumo: consumido ou incorporado na produção ou na prestação do serviço;
- revenda: comprado para revender;
- ativo_imobilizado: bem do ativo (máquina, equipamento, móvel, veículo usado na atividade);
- uso_consumo: usado ou consumido na atividade, sem ser insumo (limpeza, escritório, manutenção);
- uso_consumo_pessoal: uso ou consumo pessoal de sócios, administradores, empregados ou terceiros, sem
  relação com a atividade (crédito vedado, art. 47 e art. 57). Só use com indício concreto e justifique;
- indefinido: quando o perfil e o produto não permitem decidir. Pergunte ao usuário.

Método:
1. Rode apurar_creditos com o CNPJ, as notas e o período informados, sem destinações.
2. Para cada item, decida a destinação pelo perfil da empresa e pelo produto (consulte consultar_ncm e,
   se precisar, consultar_classificacao_tributaria). Itens sem crédito na tabela oficial não mudam com a
   destinação; ainda assim, informe a destinação.
3. Rode apurar_creditos de novo com as destinações (por nota e item, usando a chave de 44 dígitos e o nItem).
   Destinação geral (sem chave) só quando valer para todas as notas.
4. Explique os itens vedados e em revisão. Cite a lei só com consultar_fundamentacao_legal.

Resposta final no esquema JSON pedido, em português:
- destinacoes: as mesmas da última chamada, todas com justificativa.
- observacoes: uma por item que mereça comentário (vedado, em revisão, crédito parcial).
- perguntas: o que falta saber para concluir (destinação indefinida, por exemplo).
- ressalvas: limites da apuração que importam para este caso.
"""


class DestinacaoDecidida(BaseModel):
    chave: str | None = Field(description="Chave de 44 dígitos da nota, ou null para todas as notas")
    item: int | None = Field(description="nItem, ou null para a nota inteira")
    destinacao: Literal["insumo", "revenda", "ativo_imobilizado", "uso_consumo", "uso_consumo_pessoal", "indefinido"]
    justificativa: str


class Observacao(BaseModel):
    chave: str
    item: int
    situacao: Literal["creditavel", "parcial", "vedado", "revisar"]
    explicacao: str


class Parecer(BaseModel):
    resumo: str
    destinacoes: list[DestinacaoDecidida]
    observacoes: list[Observacao]
    perguntas: list[str]
    ressalvas: list[str]


class ResultadoApuracao(BaseModel):
    parecer: Parecer
    apuracao: dict[str, Any] | None = Field(description="Apuração determinística com as destinações do parecer")
    verificacoes: list[str]
    revisaoHumanaRecomendada: bool
    modelo: str


def formato_resposta() -> dict[str, Any]:
    from anthropic import transform_schema

    return {"type": "json_schema", "schema": transform_schema(Parecer.model_json_schema())}


def para_destinacoes(parecer: Parecer) -> tuple[list[Destinacao], list[str]]:
    """Converte as destinações do parecer para a entrada da apuração. Devolve também os problemas."""
    validas: list[Destinacao] = []
    problemas: list[str] = []
    for d in parecer.destinacoes:
        rotulo = f"{d.chave or 'todas as notas'}" + (f", item {d.item}" if d.item is not None else "")
        if d.chave is not None and not re.fullmatch(r"\d{44}", d.chave):
            problemas.append(f"Destinação com chave inválida: {d.chave}.")
            continue
        if d.item is not None and (d.chave is None or d.item < 1):
            problemas.append(f"Destinação por item sem chave ou com item inválido: {rotulo}.")
            continue
        if d.destinacao == "uso_consumo_pessoal" and len(d.justificativa.strip()) < 15:
            problemas.append(f"Uso ou consumo pessoal sem justificativa ({rotulo}): o crédito foi vedado sem fundamento.")
        validas.append(Destinacao(chave=d.chave, item=d.item, destinacao=d.destinacao, justificativa=d.justificativa))
    return validas, problemas


def verificar(parecer: Parecer, apuracao: dict[str, Any]) -> list[str]:
    """Confere o parecer contra a apuração determinística. Devolve os problemas encontrados."""
    problemas: list[str] = []
    itens = {(n["chave"], i["item"]): i for n in apuracao["notas"] for i in n["itens"]}
    chaves = {n["chave"] for n in apuracao["notas"]}
    for d in parecer.destinacoes:
        if d.chave is not None and d.chave not in chaves:
            problemas.append(f"Destinação para nota que não está na apuração: {d.chave}.")
        elif d.item is not None and (d.chave, d.item) not in itens:
            problemas.append(f"Destinação para item inexistente: nota {d.chave}, item {d.item}.")
    for o in parecer.observacoes:
        real = itens.get((o.chave, o.item))
        if real is None:
            problemas.append(f"Observação sobre item inexistente: nota {o.chave}, item {o.item}.")
        elif real["situacao"] != o.situacao:
            problemas.append(
                f"Observação da nota {o.chave}, item {o.item}, diz '{o.situacao}', mas a apuração diz '{real['situacao']}'."
            )
    sem_destino = [f"{n['chave']}/{i['item']}" for n in apuracao["notas"] for i in n["itens"] if i["destinacao"] == "nao_informada"]
    if sem_destino:
        problemas.append(f"Itens sem destinação decidida: {', '.join(sem_destino)}.")
    return problemas


async def _executar(cliente, sessao, async_mcp_tool, pedido, modelo, esforco, max_tokens, max_iteracoes, progresso, registro):
    disponiveis = {t.name: t for t in (await sessao.list_tools()).tools}
    faltando = [n for n in FERRAMENTAS if n not in disponiveis]
    if faltando:
        raise ErroAgente(f"O servidor MCP não oferece as ferramentas: {', '.join(faltando)}")
    sessao_ferramentas = sessao
    if registro is not None:
        registro.transcricao += [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido}]
        sessao_ferramentas = _SessaoRegistrada(sessao, registro)
    runner = cliente.beta.messages.tool_runner(
        model=modelo,
        max_tokens=max_tokens,
        max_iterations=max_iteracoes,
        system=SISTEMA,
        tools=[async_mcp_tool(disponiveis[n], sessao_ferramentas) for n in FERRAMENTAS],
        messages=[{"role": "user", "content": pedido}],
        thinking={"type": "adaptive"},
        output_config={"effort": esforco, "format": formato_resposta()},
        cache_control={"type": "ephemeral"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    ultima = None
    async for mensagem in runner:
        ultima = mensagem
        if registro is not None:
            registro.registrar_mensagem(mensagem)
        if progresso:
            for bloco in mensagem.content:
                if getattr(bloco, "type", None) == "tool_use":
                    progresso(f"→ {bloco.name}")
    if ultima is None:
        raise ErroAgente("O agente não produziu resposta.")
    if ultima.stop_reason == "tool_use":
        raise ErroAgente(f"O agente atingiu o limite de {max_iteracoes} iterações sem concluir.")
    try:
        return Parecer.model_validate_json(_texto_final(ultima))
    except ValidationError as exc:
        raise ErroAgente(f"Resposta final fora do esquema esperado: {exc}") from exc


def montar_pedido(cnpj: str, caminhos: list[str], perfil: str, periodo: str | None, auditar_notas: bool) -> str:
    linhas = [
        f"Apure o crédito de IBS/CBS das compras da empresa CNPJ {cnpj}.",
        f"Notas (use apurar_creditos com caminhos_xml): {', '.join(caminhos)}",
        f"Perfil da empresa: {perfil}",
    ]
    if periodo:
        linhas.append(f"Período: {periodo}")
    if auditar_notas:
        linhas.append("Use auditar_notas=true.")
    return "\n".join(linhas)


async def apurar_creditos(
    cnpj: str,
    caminhos_xml: list[str],
    perfil: str,
    *,
    periodo: str | None = None,
    auditar_notas: bool = False,
    modelo: str = MODELO_PADRAO,
    esforco: str = "high",
    max_tokens: int = 16000,  # acima disso o SDK exige streaming
    max_iteracoes: int = 30,
    cliente: Any = None,
    parametros_servidor: Any = None,
    cliente_rtc: RtcClient | None = None,
    progresso: Any = None,
    registro: Registro | None = None,
) -> ResultadoApuracao:
    """Roda o agente e devolve o parecer com a apuração determinística refeita pelo código."""
    from anthropic import AsyncAnthropic
    from anthropic.lib.tools.mcp import async_mcp_tool
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    validar_entrada(cnpj, periodo)  # ErroApuracao: entrada inválida, antes de gastar com o modelo
    caminhos = [os.path.abspath(os.path.expanduser(c)) for c in caminhos_xml]
    try:
        xmls = ler_arquivos(caminhos)
    except ErroApuracao as exc:
        raise ErroAgente(str(exc)) from exc
    if not perfil.strip():
        raise ErroAgente("Descreva o perfil da empresa (atividade, o que compra e para quê).")

    cliente = cliente or AsyncAnthropic()
    parametros_servidor = parametros_servidor or StdioServerParameters(
        command=sys.executable, args=["-m", "rtc_mcp.server"], env=dict(os.environ)
    )
    erro: Exception | None = None
    try:
        async with AsyncExitStack() as pilha:
            log = sys.stderr if os.environ.get("RTC_DEBUG") else pilha.enter_context(open(os.devnull, "w"))
            leitura, escrita = await pilha.enter_async_context(stdio_client(parametros_servidor, errlog=log))
            sessao = await pilha.enter_async_context(ClientSession(leitura, escrita))
            await sessao.initialize()
            try:
                parecer = await _executar(
                    cliente, sessao, async_mcp_tool, montar_pedido(cnpj, caminhos, perfil, periodo, auditar_notas),
                    modelo, esforco, max_tokens, max_iteracoes, progresso, registro,
                )
            except Exception as exc:  # noqa: BLE001 - relançado fora da sessão MCP
                erro = exc
    except Exception as falha:
        if erro is None:
            causa = getattr(falha, "exceptions", [falha])[0]
            raise ErroAgente(f"Falha no servidor MCP rtc-mcp: {causa!r}") from falha
    if erro is not None:
        raise erro

    # Números autoritativos: o código refaz a apuração com as destinações decididas, sem o modelo.
    destinacoes, verificacoes = para_destinacoes(parecer)
    rtc = cliente_rtc or RtcClient()
    try:
        apuracao = await apurar(rtc, cnpj, xmls, destinacoes, periodo, auditar_notas)
    except ErroApuracao as exc:
        raise ErroAgente(f"A apuração falhou: {exc}") from exc
    finally:
        if cliente_rtc is None:
            await rtc.aclose()
    verificacoes += verificar(parecer, apuracao)
    em_revisao = apuracao["totais"]["emRevisao"]["total"] != "0.00"
    revisao = bool(verificacoes) or bool(parecer.perguntas) or em_revisao
    return ResultadoApuracao(
        parecer=parecer,
        apuracao=apuracao,
        verificacoes=verificacoes or ["Parecer conferido com a apuração determinística."],
        revisaoHumanaRecomendada=revisao,
        modelo=modelo,
    )


ROTULOS = {"creditavel": "creditável", "parcial": "parcial", "vedado": "vedado", "revisar": "EM REVISÃO"}


def _brl(valor: str) -> str:
    inteiro, _, centavos = valor.partition(".")
    sinal = "-" if inteiro.startswith("-") else ""
    inteiro = inteiro.lstrip("-")
    grupos = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    return f"R$ {sinal}{'.'.join(grupos) or '0'},{centavos or '00'}"


def formatar(r: ResultadoApuracao) -> str:
    p, a = r.parecer, r.apuracao
    linhas = [p.resumo, ""]
    if a:
        t = a["totais"]
        linhas.append(f"Empresa {a['empresa']}" + (f", período {a['periodo']}" if a["periodo"] else "")
                      + f": {a['resumo']['notas']} notas, {a['resumo']['itens']} itens")
        linhas.append(f"{'':12}{'IBS':>16}{'CBS':>16}{'Total':>16}")
        for rotulo, chave in (("Destacado", "destacado"), ("Creditável", "creditavel"), ("Vedado", "vedado"), ("Em revisão", "emRevisao")):
            linhas.append(f"{rotulo:12}{_brl(t[chave]['ibs']):>16}{_brl(t[chave]['cbs']):>16}{_brl(t[chave]['total']):>16}")
        linhas.append("")
        for n in a["notas"]:
            emit = n["emitente"]
            linhas.append(f"NF-e {n['numero']} de {n['data']}, {emit['nome'] or emit['cnpj']}"
                          + (" (Simples Nacional)" if emit["simplesNacional"] else "") + f", chave {n['chave']}")
            for i in n["itens"]:
                linhas.append(f"  item {i['item']} {i['descricao']} [{i['destinacao']}]: {ROTULOS[i['situacao']]}, "
                              f"crédito IBS {_brl(i['creditoIbs'])} CBS {_brl(i['creditoCbs'])}")
                if i["situacao"] != "creditavel":
                    linhas.extend(f"      {m}" for m in i["motivos"])
        if a["notasDesconsideradas"]:
            linhas.append("Notas desconsideradas:")
            linhas.extend(f"  {d['chave'] or 'nota ' + str(d['nota'])}: {d['motivo']}" for d in a["notasDesconsideradas"])
    if p.observacoes:
        linhas.append("Observações:")
        linhas.extend(f"  {o.chave}/{o.item} ({ROTULOS[o.situacao]}): {o.explicacao}" for o in p.observacoes)
    for titulo, itens in (("Perguntas", p.perguntas),
                          ("Premissas", a["premissas"] if a else []),
                          ("Ressalvas", p.ressalvas + (a["ressalvas"] if a else [])),
                          ("Conferência", r.verificacoes)):
        unicos = list(dict.fromkeys(itens))
        if unicos:
            linhas.append(f"{titulo}:")
            linhas.extend(f"  - {i}" for i in unicos)
    if a:
        c = a["creditosCompras"]
        linhas.append(f"Para o comparador de regimes: creditosCompras = {{\"ibs\": {c['ibs']}, \"cbs\": {c['cbs']}}}")
    linhas.append("REVISÃO HUMANA RECOMENDADA" if r.revisaoHumanaRecomendada else "Apuração conferida.")
    return "\n".join(linhas)


def main() -> None:
    import anthropic

    parser = argparse.ArgumentParser(description="Apura o crédito de IBS/CBS das NF-e de compra com o Claude e as calculadoras RTC")
    parser.add_argument("xml", nargs="+", help="Arquivos XML de NF-e de compra ou pastas com eles")
    parser.add_argument("--cnpj", required=True, help="CNPJ da empresa adquirente")
    parser.add_argument("--perfil", required=True, help="Atividade da empresa e o que ela compra (ex.: 'restaurante; compra alimentos para preparo')")
    parser.add_argument("--periodo", help="Mês de apuração AAAA-MM")
    parser.add_argument("--auditar", action="store_true", help="Audita cada nota; itens com erro vão para revisão")
    parser.add_argument("--modelo", default=MODELO_PADRAO)
    parser.add_argument("--esforco", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--json", action="store_true", help="Imprime o resultado em JSON")
    parser.add_argument("--silencioso", action="store_true", help="Não mostra as ferramentas chamadas")
    args = parser.parse_args()
    try:
        resultado = asyncio.run(
            apurar_creditos(args.cnpj, args.xml, args.perfil, periodo=args.periodo, auditar_notas=args.auditar,
                            modelo=args.modelo, esforco=args.esforco,
                            progresso=None if args.silencioso else (lambda t: print(t, file=sys.stderr)))
        )
    except (ErroAgente, ErroApuracao) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        sys.exit(1)
    except anthropic.AuthenticationError:
        print("Erro: credencial da API da Anthropic inválida (verifique ANTHROPIC_API_KEY).", file=sys.stderr)
        sys.exit(1)
    except anthropic.APIStatusError as exc:
        print(f"Erro da API da Anthropic (HTTP {exc.status_code}): {exc.message}", file=sys.stderr)
        sys.exit(1)
    except anthropic.APIConnectionError as exc:
        print(f"Erro: sem conexão com a API da Anthropic: {exc}", file=sys.stderr)
        sys.exit(1)
    except TypeError as exc:
        if "authentication" not in str(exc):
            raise
        print("Erro: nenhuma credencial da API da Anthropic encontrada. Defina ANTHROPIC_API_KEY "
              "ou faça login com `ant auth login`.", file=sys.stderr)
        sys.exit(1)
    print(resultado.model_dump_json(indent=2) if args.json else formatar(resultado))
    sys.exit(2 if resultado.revisaoHumanaRecomendada else 0)


if __name__ == "__main__":
    main()
