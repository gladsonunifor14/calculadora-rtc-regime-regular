# rtc-mcp: servidor MCP das calculadoras da Reforma Tributária

Servidor [MCP (Model Context Protocol)](https://modelcontextprotocol.io) que expõe as calculadoras oficiais da
Reforma Tributária do Consumo (CBS, IBS e Imposto Seletivo, LC 214/2025) como ferramentas para agentes de IA:

- **Regime regular**: esta aplicação (`calculadora-rtc-regime-regular`, porta 8080);
- **Simples Nacional**: `calculadora-rtc-simples-nacional` (porta 8082);
- **DANFSe**: `calculadora-rtc-gerador-danfse`, que gera o PDF da NFS-e (porta 8083).

O servidor **não calcula tributo**. Ele só repassa as chamadas às APIs. O agente monta a entrada, interpreta a
saída e explica a fundamentação, e os valores vêm sempre da calculadora oficial.

## Ferramentas

| Ferramenta | API | O que faz |
|---|---|---|
| `calcular_tributos_regime_geral` | regime regular | Cálculo de CBS/IBS/IS. Modo `observabilidade` (erros por item) ou `estrito` (devolve o ROC) |
| `descrever_erro_regime_geral` | regime regular | Explica um código `REG-xxx` |
| `calcular_base_calculo_unificada` | regime regular | Base de cálculo unificada da NF-e/NFC-e ou da NFS-e |
| `gerar_xml_documento` | regime regular | Gera o grupo XML de tributação a partir do ROC |
| `validar_xml_documento` | regime regular | Valida grupo ou nota contra o XSD oficial |
| `consultar_ncm` / `consultar_nbs` | regime regular | Descrição da mercadoria ou do serviço |
| `listar_situacoes_tributarias` | regime regular | CSTs com as cClassTrib aninhadas (CBS/IBS ou IS) |
| `consultar_classificacao_tributaria` | regime regular | Detalhe de uma cClassTrib |
| `listar_classificacoes_aplicaveis_ncm` | regime regular | Separa as cClassTrib cujo anexo inclui a NCM das que não restringem NCM |
| `listar_classificacoes_por_cst` / `listar_classificacoes_por_nbs` | regime regular | cClassTrib candidatas |
| `verificar_ncm_aplicavel` / `verificar_nbs_aplicavel` | regime regular | Confere a combinação NCM/NBS × cClassTrib |
| `consultar_fundamentacao_legal` | regime regular | Texto e referência normativa, com filtro por cClassTrib/CST |
| `consultar_aliquotas_referencia` | regime regular | Alíquotas da União, da UF e do município |
| `listar_municipios` | regime regular | Códigos IBGE de uma UF |
| `calcular_tributos_simples_nacional` | Simples Nacional | Cálculo de CBS/IBS no Simples (NT 2026.005) |
| `descrever_erro_simples_nacional` | Simples Nacional | Explica um código `VSN-xxx` |
| `listar_atividades_simples_nacional` / `consultar_atividade_simples_nacional` | Simples Nacional | Atividades (cAtivSN) vigentes |
| `gerar_danfse` | gerador de DANFSe | Gera o DANFSe (PDF da NFS-e) a partir do XML, com situação e canhoto, e grava o arquivo |
| `diagnosticar_operacao` | regime regular | Erros estruturados de uma operação, inclusive quando ela é rejeitada inteira (HTTP 422) |
| `auditar_nfe` | regime regular | Audita o IBS/CBS de uma NF-e/NFC-e: XSD, classificação, base, reduções, valores e totais |
| `apurar_creditos` | regime regular | Apura o crédito de IBS/CBS das NF-e de compra: creditável, vedado e em revisão, por item |
| `comparar_regimes_simples_regular` | Simples + regime regular | Compara o IBS/CBS no Simples e no regime regular, com créditos |
| `consultar_versoes` | todas | Versão das calculadoras e disponibilidade dos três serviços |

Toda resposta tem o formato `{"dados": ..., "metadados": {...}}`. Os `metadados` trazem `versaoAplicacao`,
`versaoBaseDados` e, quando a API sinaliza, `avisoDadosSimulados`, o que permite que o agente cite a origem e a
versão de cada número. Os erros da API (problem+json) voltam ao modelo como erro da ferramenta, com o campo
inválido, para que ele corrija a entrada.

As ferramentas são marcadas como somente leitura: os cálculos são simulações sobre tabelas que não são alteradas.
A exceção é `gerar_danfse`, que grava um arquivo novo no disco e nunca sobrescreve um existente.

## Instalação

Requer Python 3.10+ e os serviços em execução: as calculadoras no perfil `offline` (veja o README de cada
projeto) e, para o DANFSe, o gerador em Go na porta 8083. A porta padrão dele, 8080, conflita com a calculadora
do regime regular:

```bash
cd calculadora-rtc-gerador-danfse
SERVER_PORT=8083 go run ./cmd/danfse
```

A calculadora do Simples Nacional não traz os scripts do banco, mas usa as mesmas tabelas do banco do regime
regular (`ATIVIDADE_SIMPLES_NACIONAL` etc.). Basta copiar o banco gerado por este projeto:

```bash
cd calculadora-rtc-simples-nacional
mkdir -p calculadora/db && cp ../calculadora-rtc-regime-regular/calculadora/db/calculadora-pro.db calculadora/db/
./mvnw clean package -DskipTests && java -Dspring.profiles.active=offline -jar target/api-simples-nacional.jar
```

```bash
cd mcp-server
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

## Configuração

| Variável | Padrão | Descrição |
|---|---|---|
| `RTC_REGIME_GERAL_URL` | `http://localhost:8080/api` | URL base da calculadora do regime regular |
| `RTC_SIMPLES_NACIONAL_URL` | `http://localhost:8082/api` | URL base da calculadora do Simples Nacional |
| `RTC_DANFSE_URL` | `http://localhost:8083` | URL base do gerador de DANFSe (sem `/api`) |
| `RTC_DANFSE_DIR` | `~/rtc-danfse` | Diretório onde `gerar_danfse` grava os PDFs |
| `RTC_TIMEOUT` | `30` | Tempo limite das requisições, em segundos |

Os serviços são independentes: se um não estiver em execução, só as ferramentas dele devolvem um erro explicativo.

## Uso

### Claude Code

```bash
claude mcp add rtc -- /caminho/para/mcp-server/.venv/bin/rtc-mcp
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "rtc": {
      "command": "/caminho/para/mcp-server/.venv/bin/rtc-mcp",
      "env": {
        "RTC_REGIME_GERAL_URL": "http://localhost:8080/api",
        "RTC_SIMPLES_NACIONAL_URL": "http://localhost:8082/api",
        "RTC_DANFSE_URL": "http://localhost:8083"
      }
    }
  }
}
```

### Transporte HTTP (agentes remotos)

```bash
rtc-mcp --transport streamable-http --host 127.0.0.1 --port 8765
# endpoint MCP: http://127.0.0.1:8765/mcp
```

O transporte HTTP não tem autenticação. Para expor fora da máquina local, coloque-o atrás de um proxy com
autenticação.

### Inspecionar as ferramentas

```bash
npx @modelcontextprotocol/inspector .venv/bin/rtc-mcp
```

## Exemplo de pedido a um agente

> "Vendo 20 kg de arroz (NCM 1006.30.21) em Porto Alegre em março de 2027 por R$ 100. Quanto de CBS e IBS
> incide e por quê?"

Fluxo esperado do agente: `consultar_ncm` → `listar_classificacoes_aplicaveis_ncm` → `verificar_ncm_aplicavel`
(para a cClassTrib escolhida) → `consultar_aliquotas_referencia` → `calcular_tributos_regime_geral` →
`consultar_fundamentacao_legal`. A resposta final cita os valores da calculadora, a cClassTrib, o dispositivo
legal e a versão da base.

### DANFSe

> "Gere o DANFSe da NFS-e em ~/notas/nfse-123.xml, que foi cancelada, sem canhoto."

O agente chama `gerar_danfse` com `caminho_xml`, `situacao="cancelada"` e `canhoto=false`. O PDF, com a marca
d'água de cancelada, fica em `~/rtc-danfse/danfse-<Id da NFS-e>.pdf`.

No transporte HTTP remoto, o arquivo é gravado na máquina do servidor MCP. Para que o cliente receba o PDF, use
`incluir_pdf_base64=true`.

## Agente classificador fiscal

`rtc-classificador` recebe a descrição de um item e o contexto da operação e propõe NCM/NBS, CST e cClassTrib
de CBS/IBS, com a fundamentação legal. Ele usa o Claude (Claude Opus 5.5, pela API da Anthropic) com as
ferramentas de consulta deste servidor MCP, iniciado automaticamente como subprocesso.

```bash
pip install -e ".[agente]"
export ANTHROPIC_API_KEY=...        # ou: ant auth login
rtc-classificador "arroz branco polido, pacote 5 kg" --data 2027-03-10 \
  --contexto "venda de supermercado a consumidor final"
```

Opções: `--ncm`/`--nbs` (quando o código já é conhecido), `--contexto` (adquirente, finalidade, regime,
destino), `--esforco` (`low` a `max`, padrão `high`), `--json` (saída estruturada) e `--silencioso` (oculta as
ferramentas chamadas). Também pode ser usado em código: `await classificar(descricao, data=..., contexto=...)`.

Como ele chega à classificação:

1. Confirma ou propõe a NCM/NBS e compara a descrição oficial com o item.
2. Levanta as candidatas. Para mercadorias, `listar_classificacoes_aplicaveis_ncm` separa as cClassTrib cujo
   anexo inclui a NCM (por exemplo, a cesta básica) das que dependem só do contexto da operação.
3. Escolhe considerando o contexto. Condições não informadas viram premissas ou perguntas, nunca suposições.
4. Busca o dispositivo legal e devolve a resposta num esquema JSON fixo (structured outputs).

**Conferência independente do modelo:** depois da resposta, o próprio código confere na calculadora se a
cClassTrib existe, se pertence ao CST e se aceita a NCM/NBS proposta. Uma falha nessa conferência, confiança
abaixo de "alta" ou falta de informação marcam o resultado com `revisaoHumanaRecomendada`, e a CLI sai com
código 2. Uma classificação proposta por IA é um apoio à decisão; a responsabilidade fiscal continua com o
contribuinte.

Exemplo de saída (ilustrativo, no formato da CLI):

```text
Item: Arroz branco polido, pacote de 5 kg
Status: classificado  |  Confiança: alta
NCM: 10063021  NBS: -
CST: 200  cClassTrib: 200003  Vendas de produtos destinados à alimentação humana (Anexo I)
Tratamento: Alíquota zero
Redução: CBS 100.0%  IBS UF 100.0%  IBS Mun 100.0%
Fundamentação: LC 214/2025, art. 125: "Ficam reduzidas a zero as alíquotas do IBS e da CBS ..."
...
Conferência na calculadora:
  - CST, cClassTrib e NCM/NBS confirmados na calculadora.
Classificação confirmada.
```

Detalhes técnicos: tool runner do SDK `anthropic` (que usa message threads), pensamento adaptativo, cache de
prompt e fallback automático do servidor em caso de recusa indevida (`fallbacks: "default"`). Para ver o log do
servidor MCP, defina `RTC_DEBUG=1`.

## Agente comparador de regimes (Simples x regime regular)

A partir de 2027, a empresa do Simples Nacional pode recolher o IBS e a CBS dentro do DAS ou apurá-los pelo
regime regular, por fora do DAS. `rtc-comparador` ajuda nessa decisão: monta o cenário a partir da descrição da
empresa, roda as duas calculadoras e escreve um parecer.

```bash
pip install -e ".[agente]"
rtc-comparador "Mercadinho em Porto Alegre, Simples anexo I. Num mês típico vendo R$ 30 mil em arroz, feijão \
  e café e R$ 20 mil em produtos de limpeza e papelaria, quase tudo a consumidor final. No PGDAS a alíquota \
  efetiva é 1,25% de IBS e 2,75% de CBS. Nas compras do mês paguei uns R$ 900 de CBS e R$ 10 de IBS."
```

O que ele compara, item a item e no total:

| | Simples (no DAS) | Regime regular (por fora) |
|---|---|---|
| IBS/CBS sobre as vendas | alíquotas efetivas do PGDAS | alíquotas nominais com as reduções da cClassTrib |
| Créditos das compras | não há | abatidos do débito |
| Crédito do cliente contribuinte | o IBS/CBS devido no Simples | o IBS/CBS destacado na nota |

- **Só IBS/CBS.** IRPJ, CSLL, ICMS, ISS e os demais tributos do DAS ficam fora, e o parecer diz isso.
- **Dados que vêm do usuário:** as alíquotas efetivas do Simples (PGDAS), o perfil dos clientes e o IBS/CBS
  pago nas compras. O agente pergunta em vez de estimar.
- **Alíquotas nominais do regime regular:** em 2027 e 2028, premissa padrão editável (CBS 8,8%, a estimativa
  dos exemplos oficiais, e IBS de 0,05% + 0,05%); de 2029 em diante, precisam ser informadas. Os valores são
  simulações e vêm marcados como tal.
- **Números conferidos:** o modelo não escreve os números do resultado. Depois do parecer, o código roda a
  comparação de novo com o cenário final e anexa o resultado das calculadoras. Se os clientes são consumidores
  finais e a recomendação contraria o menor tributo a pagar, o parecer vai para revisão humana (código de
  saída 2), assim como quando falta informação.

A comparação também está disponível sem IA, pela ferramenta MCP `comparar_regimes_simples_regular` ou em código
(`rtc_mcp.comparador.comparar`).

## Agente auditor de NF-e

`rtc-auditor` confere o grupo IBSCBS de uma NF-e ou NFC-e contra as calculadoras oficiais e explica cada
divergência, com o impacto e a correção sugerida.

```bash
pip install -e ".[agente]"
rtc-auditor nota.xml
rtc-auditor nota.xml --contexto "o adquirente é produtor rural não contribuinte"
```

O que a auditoria confere, item a item:

| Verificação | Como |
|---|---|
| Estrutura | XML contra o XSD oficial da nota |
| Classificação | cClassTrib existe, pertence ao CST e aceita a NCM (erros REG-xxx do cálculo) |
| Base de cálculo | vBC contra a base recalculada a partir de vProd, frete, seguro, outras despesas, desconto e os tributos deduzidos no ano |
| Reduções e valores | pRedAliq, pAliqEfet e valores de IBS UF, IBS municipal e CBS recalculados sobre o vBC declarado |
| Alíquotas nominais | em 2026, contra as alíquotas de referência; de 2027 em diante, as declaradas são usadas como premissa |
| Totais | soma dos itens contra o grupo IBSCBSTot |

- **Fora do escopo:** ICMS, IPI, PIS/COFINS, diferimento (gDif), devolução de tributos (gDevTrib), tributação
  regular (gTribRegular), crédito presumido e Imposto Seletivo. Para emitentes do Simples Nacional (CRT 1, 2 ou
  4), só a estrutura e a classificação são conferidas.
- **Achados conferidos pelo código:** a auditoria em si é determinística (`rtc_mcp.auditoria.auditar`, ou a
  ferramenta MCP `auditar_nfe`). Depois do relatório do agente, o código roda a auditoria de novo e confere:
  se a situação declarada é a mesma, se todo item com erro foi explicado e se cada cClassTrib sugerida existe,
  pertence ao CST e aceita a NCM. Qualquer falha, ou uma nota com divergências, sai com código 2.
- **Segurança:** XML com DOCTYPE ou ENTITY é recusado.

As notas de teste em `tests/fixtures/` foram geradas com as calculadoras (`python tests/fixtures/gerar_nfe.py`)
e passam no XSD; os testes de mutação alteram um campo por vez e conferem que a auditoria acusa o erro certo.

## Agente corretor de erros

`rtc-corretor` recebe uma operação que a calculadora rejeitou (o JSON de entrada do regime regular, montado por
um ERP, por exemplo), corrige o que dá para corrigir com as tabelas oficiais e diagnostica de novo até zerar os
erros. A operação corrigida é gravada em `<arquivo>.corrigida.json`; o original não é alterado.

```bash
pip install -e ".[agente]"
rtc-corretor operacao.json
```

- **Corrige:** NCM/NBS inexistente ou mal formatada (REG-002), NCM não vinculada à cClassTrib (REG-011),
  cClassTrib fora do CST (REG-006) e campos técnicos ausentes (VAL-001).
- **Não inventa:** alíquotas nominais de 2027 em diante (REG-037), dados do Imposto Seletivo (REG-013) e
  município/UF incompatíveis viram pendências com pergunta ao usuário.
- **Erros em camadas:** a calculadora mostra um erro por vez em cada item, e a validação de campos obrigatórios
  esconde as regras de negócio. O agente diagnostica de novo a cada rodada.
- **Conferência pelo código:** depois da resposta, o código diagnostica a operação corrigida e a compara campo a
  campo com a original (`rtc_mcp.correcao`). A correção é recusada se remover, acrescentar ou reordenar itens,
  se mudar um campo sem declarar a correção, se o valor declarado não for o gravado ou se restarem erros não
  declarados como pendência. Mudar base de cálculo, quantidade, valores, data ou id exige revisão humana. Só uma
  operação sem erros e sem nenhuma dessas ocorrências sai como pronta (código 0).
- **Sem erros, sem modelo:** se a operação já passa na calculadora, o modelo nem é chamado.
- **Limite:** o corretor parte dos erros da calculadora. Uma classificação errada que a calculadora aceita (por
  exemplo, um serviço com uma cClassTrib de mercadoria) não gera erro e não é corrigida; para isso, use o
  classificador ou o auditor.

## Agente consultor jurídico

`rtc-consultor` responde perguntas sobre o IBS e a CBS citando a fundamentação legal oficial: os trechos da LC
214/2025 que a calculadora associa a cada classificação tributária, mais as tabelas de consulta (reduções, CST,
NCM/NBS, alíquotas de referência).

```bash
pip install -e ".[agente]"
rtc-consultor "Serviços de educação têm redução de IBS e CBS? De quanto?"
rtc-consultor "Como fica a venda de dispositivos médicos para hospital público?" --data 2027-06-01
```

- **Base inteira no prompt:** os cerca de 160 trechos da base (cerca de 110 mil caracteres) vão no prompt de
  sistema, em cache, em vez de passar por uma busca que poderia não achar o trecho certo. A base é carregada da
  calculadora na data de referência e a versão dela aparece na resposta.
- **Citações conferidas pelo código:** cada citação traz o id do trecho (`F-<cClassTrib>`) e o texto copiado.
  O código confere que o trecho existe e que o texto está nele palavra por palavra (ignorando maiúsculas,
  espaços e aspas), que todo artigo mencionado na resposta está num trecho citado e que toda cClassTrib
  mencionada existe. Citação parafraseada ou artigo sem apoio mandam a resposta para revisão (código 2).
- **Fora da base:** a base cobre os dispositivos ligados às classificações tributárias, não a lei inteira.
  Perguntas sobre cashback, split payment, prazos de apuração e afins são respondidas como fora da base, sem
  fundamentação de memória, e também vão para revisão.
- Não substitui parecer profissional para o caso concreto.

## Agente apurador de créditos

`rtc-apurador` lê as NF-e de compra de um período e apura o crédito de IBS/CBS da empresa: separa, item a item,
o que é creditável, o que é vedado e o que precisa de revisão, e monta o total no formato `creditosCompras`
que o comparador de regimes pede.

```bash
pip install -e ".[agente]"
rtc-apurador compras/2027-03/ --cnpj 22.222.222/0001-22 --periodo 2027-03 \
  --perfil "Restaurante; compra alimentos para preparo, produtos de limpeza e utensílios de cozinha"
rtc-apurador nota1.xml nota2.xml --cnpj 22222222000122 --perfil "Supermercado" --auditar
```

O modelo só decide a **destinação** de cada item, que a nota não informa (insumo, revenda, ativo imobilizado,
uso e consumo da atividade, uso e consumo pessoal ou indefinido), com justificativa a partir do perfil da
empresa. Quem decide o crédito é a apuração determinística (`rtc_mcp.apuracao.apurar`, ou a ferramenta MCP
`apurar_creditos`), nesta ordem:

| Regra | Resultado |
|---|---|
| Item sem grupo IBSCBS | vedado (nada destacado) |
| cClassTrib sem `indicaApropriacaoCreditoAdquirenteCbs/Ibs` na tabela oficial da data da nota (ex.: cesta básica com alíquota zero) | vedado para o tributo correspondente |
| Uso ou consumo pessoal | vedado (LC 214/2025, art. 47, que remete ao art. 57) |
| Combustível monofásico (CST 620) para revenda | vedado (art. 180); fora da revenda, em revisão (o valor gMono não é lido) |
| Destinação indefinida, fornecedor do Simples Nacional (CRT 1, 2 ou 4) ou item com erro na auditoria da nota (`--auditar`) | em revisão |
| Demais itens | creditável pelo vIBS e pelo vCBS destacados |

- **Notas fora da apuração:** destinatário com outra raiz de CNPJ (a apuração é centralizada, então filiais
  entram), nota fora do período, repetida (mesma chave), anterior a 2026 ou que não é NF-e/NFC-e.
- **Números conferidos pelo código:** depois do parecer, o código refaz a apuração com as destinações
  decididas. Vão para revisão humana (código 2): valor em revisão, perguntas ao usuário, uso pessoal sem
  justificativa, item sem destinação e destinação ou observação sobre nota ou item que não existe ou com
  situação diferente da apuração.
- **Ressalvas que acompanham o resultado:** o crédito depende da extinção do débito do fornecedor (art. 47); o
  estorno por perecimento, furto ou extravio (art. 47, § 6º), o crédito presumido, o crédito de ativo
  imobilizado em parcelas e os ajustes por devolução não são calculados. Em 2026 (ano de teste) o resultado é
  informativo.

O total creditável sai também na linha `creditosCompras = {"ibs": ..., "cbs": ...}`, pronta para o cenário do
`rtc-comparador` ou da ferramenta `comparar_regimes_simples_regular`.

## API HTTP comercial (`rtc-api`)

Backend FastAPI que vende o acesso aos agentes e aos cálculos. Só responde a quem tem uma **chave de acesso
expirável**, emitida pelo administrador depois da compra. Documentação interativa (Swagger) em `/docs` e ReDoc em
`/redoc`.

```bash
pip install -e ".[api]"
export RTC_API_ADMIN_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
export RTC_API_PEPPER=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
export ANTHROPIC_API_KEY=...          # usado pelas rotas de agentes
rtc-api --host 0.0.0.0 --port 8000
```

| Variável | Padrão | Descrição |
|---|---|---|
| `RTC_API_ADMIN_TOKEN` | obrigatória | Token do administrador (32+ caracteres). Sem ela a API não sobe |
| `RTC_API_PEPPER` | obrigatória | Segredo usado no hash das chaves (32+ caracteres). Trocar invalida todas as chaves |
| `RTC_API_BANCO` | `rtc-api.db` | Arquivo SQLite das chaves e do consumo |
| `RTC_API_PLANOS` | planos padrão | JSON com os planos (mesmo formato de `PLANOS_PADRAO` em `rtc_api/config.py`) |
| `RTC_API_AGENTES_SIMULTANEOS` | `4` | Máximo de agentes de IA rodando ao mesmo tempo |
| `RTC_API_DOCS_ADMIN` | desligado | `true` mostra as rotas de administração no Swagger |

Também valem as variáveis das calculadoras (`RTC_REGIME_GERAL_URL` etc.).

### Rotas

| Rota | Escopo | O que faz |
|---|---|---|
| `GET /v1/conta` | qualquer | Plano, validade, limites e consumo da chave |
| `POST /v1/calculo/comparacao-regimes` | `calculo` | Comparação Simples x regime regular (sem IA) |
| `POST /v1/calculo/auditoria-nfe` | `calculo` | Auditoria de NF-e (corpo `application/xml`, sem IA) |
| `POST /v1/calculo/diagnostico-operacao` | `calculo` | Diagnóstico dos erros de uma operação (sem IA) |
| `POST /v1/calculo/apuracao-creditos` | `calculo` | Apuração dos créditos das NF-e de compra, com destinações informadas (sem IA) |
| `POST /v1/agentes/{classificador,comparador,auditor,corretor,consultor,apurador}` | `agentes` | Os seis agentes de IA |
| `GET /saude` | pública | Disponibilidade da API e das calculadoras |

### Venda e liberação das chaves

Depois de confirmar a compra, o seu sistema (ou você) chama a rota administrativa:

```bash
curl -X POST https://sua-api/admin/chaves -H "X-Admin-Token: $RTC_API_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"cliente": "12345678000199", "referenciaCompra": "pedido-42", "plano": "completo", "validadeDias": 365}'
```

A resposta traz a chave completa (`rtc_<prefixo>_<segredo>`) **uma única vez**: entregue ao cliente, que a envia
no cabeçalho `X-API-Key`. Outras rotas administrativas: listar (`GET /admin/chaves`), detalhar com consumo e
últimas requisições (`GET /admin/chaves/{id}`), renovar (`POST /admin/chaves/{id}/renovar`, soma dias à
validade), revogar (`POST /admin/chaves/{id}/revogar`) e ver os planos (`GET /admin/planos`).

| Plano padrão | Escopos | Cota mensal de cálculo | Cota mensal de agentes | Por minuto |
|---|---|---|---|---|
| `calculo` | `calculo` | 5.000 | 0 | 60 |
| `completo` | `calculo`, `agentes` | 5.000 | 300 | 30 |

A emissão aceita `limites` próprios para uma chave e `expiraEm` no lugar de `validadeDias`.

### Venda pelo Mercado Pago (Checkout Pro)

O webhook do Mercado Pago confirma os pagamentos, e o comprador resgata a chave sozinho, sem intervenção manual.

```bash
export RTC_API_MP_WEBHOOK_SECRET=...   # assinatura secreta: Suas integrações > Webhooks > Configurar notificação
export RTC_API_MP_ACCESS_TOKEN=...     # access token da aplicação (para consultar o pagamento)
```

No painel do Mercado Pago, cadastre a URL `https://sua-api/webhooks/mercadopago` no tópico **Pagamentos**.

1. **Pedido:** antes de criar a preferência do Checkout Pro, o seu sistema registra o pedido:

   ```bash
   curl -X POST https://sua-api/admin/pedidos -H "X-Admin-Token: $RTC_API_ADMIN_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"cliente": "12345678000199", "plano": "completo", "validadeDias": 365, "valor": "199.90"}'
   ```

   A resposta traz `externalReference` (ponha em `external_reference` da preferência) e `codigoResgate`
   (mostre ao comprador na página de retorno, a `back_url`). O código aparece só nessa resposta.
2. **Pagamento:** o Mercado Pago chama o webhook. A API confere a assinatura `x-signature` com o validador do
   SDK oficial (`mercadopago`) e consulta o pagamento em `GET /v1/payments/{id}`, porque o corpo da notificação
   não é confiável. O pedido só é pago se o pagamento estiver `approved`, em BRL, com valor igual ou maior que
   o do pedido e com a `external_reference` dele. Falha na API do Mercado Pago responde 503, para ele
   reenviar (o Mercado Pago tenta de novo a cada 15 minutos).
3. **Resgate:** o comprador chama `POST /v1/resgate` com o código (rota pública, no Swagger) e recebe a chave
   uma única vez. A validade conta da aprovação do pagamento. A chave só é gerada no resgate, então nunca fica
   guardada, nem cifrada. Resgates simultâneos emitem uma chave só.
4. **Estorno:** se uma notificação posterior do mesmo pagamento mostrar status diferente de `approved` ou valor
   reembolsado (`transaction_amount_refunded` > 0), o pedido é estornado e a chave, se já resgatada, revogada.

Notificações repetidas são idempotentes. Pagamentos de outros sistemas (outra `external_reference`) são
ignorados. Um segundo pagamento do mesmo pedido fica registrado no log para reembolso manual. `GET
/admin/pedidos/{id}` mostra a situação do pedido. O webhook e as rotas de pedido ficam fora do Swagger
público.

### Segurança e regras

- **Chaves:** 256 bits de entropia. O banco guarda só o HMAC-SHA256 da chave com o pepper do servidor, nunca a
  chave. Comparações em tempo constante. A chave completa nunca vai para o log, só o prefixo.
- **Validade:** chave expirada ou revogada recebe 401 com o motivo. A renovação soma dias à validade (ou a partir
  de agora, se já expirou). Chave revogada não pode ser renovada.
- **Idempotência por compra:** uma segunda emissão com a mesma `referenciaCompra` devolve 409 com o id da chave
  existente, sem gerar outra. Reenvios do sistema de vendas não duplicam chaves.
- **Cota e limite por minuto:** conferidos e consumidos numa única transação SQLite, sem passar do limite com
  requisições simultâneas. Só requisições com sucesso (2xx) consomem cota; as demais são estornadas.
- **Erros:** formato *problem details* (RFC 9457). Erros 5xx não expõem detalhes internos. Corpos acima de 5 MB
  recebem 413. O registro de requisições guarda rota, status e latência, nunca o conteúdo.
- **Rotas administrativas:** ficam fora do Swagger público, a menos que `RTC_API_DOCS_ADMIN=true`.
- **Produção:** rode atrás de um proxy com HTTPS. A página `/docs` carrega a interface do Swagger de
  `cdn.jsdelivr.net`. O SQLite atende uma instância; para várias, migre o banco para PostgreSQL.

## Deploy no Render

O `render.yaml` na raiz do repositório cria três serviços Docker no Render, num projeto `calculadora-rtc`:

| Serviço | Tipo | Imagem |
|---|---|---|
| `rtc-api` | web (público) | `mcp-server/Dockerfile`: a API, os seis agentes e o servidor MCP; SQLite no disco `/data` |
| `rtc-calculadora-regime` | privado | `deploy/calculadora-regime.Dockerfile`: banco gerado pelo Flyway no build |
| `rtc-calculadora-simples` | privado | `deploy/calculadora-simples.Dockerfile`: código do repositório do Simples numa revisão fixa (`SIMPLES_REF`) e o mesmo banco |

- A API acha as calculadoras pela rede privada (`REGIME_HOST`/`SIMPLES_HOST`). Elas não ficam expostas.
- `RTC_API_ADMIN_TOKEN` e `RTC_API_PEPPER` são gerados pelo Render. `ANTHROPIC_API_KEY` e as variáveis do
  Mercado Pago são preenchidas no painel (rtc-api > Environment).
- Cada serviço cabe no plano `starter` (512 MB): as calculadoras rodam com heap limitado (cerca de 370 MB de uso
  medido), e a API roda até dois agentes ao mesmo tempo.
- Para atualizar a calculadora do Simples, troque `SIMPLES_REF` no Dockerfile dela.
- O gerador de DANFSe não entra no deploy: nenhuma rota da API usa.

## Testes

```bash
pip install -e ".[dev]"
pytest
```

Os testes do servidor simulam as APIs com `respx` e não precisam das calculadoras em execução. Os testes de
integração do classificador usam um servidor local que imita a API da Anthropic (sem chave), o `rtc-mcp` real e
a calculadora do regime regular; são pulados quando ela não está acessível em `RTC_REGIME_GERAL_URL`.

## Avaliação do classificador

A pasta `avaliacao/` mede a qualidade do `rtc-classificador` em 41 casos (31 com resposta definida e 10 em que
falta informação e o certo é pedir revisão). Os casos derivam dos pares NCM/NBS → cClassTrib dos testes oficiais
e cada gabarito é conferido na calculadora; a lista para revisão está em [`avaliacao/CASOS.md`](avaliacao/CASOS.md).

```bash
pip install -e ".[agente]"
python avaliacao/avaliar.py --aprovar-harness            # registra o harness aprovado
python avaliacao/avaliar.py --casos arroz-varejo,dipirona,hotel --reps 1   # piloto
python avaliacao/avaliar.py --reps 2                     # rodada completa (retomável)
```

A nota é programática, sem juiz de IA. Métrica principal: `acerto` (cClassTrib dentro do gabarito nos casos
definidos; nos ambíguos, sinalizar revisão e propor uma classificação plausível). Também são medidos CST,
NCM/NBS, revisão indevida, conferência na calculadora, recusas, tokens, custo e latência. Os resultados vão para
`.claude/hillclimb/classificador/<variante>/` na raiz do repositório. Para mudar os casos, edite
`avaliacao/casos_rascunho.py` e rode `python avaliacao/gerar_casos.py` com a calculadora em execução.

O gabarito foi revisado e aprovado (registro em `origem_gabarito` de cada caso). Ao fim de cada rodada o
runner gera `report.html` com `avaliacao/build-report-lite.mjs`, se o Node estiver instalado.
