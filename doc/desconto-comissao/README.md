# Desconto acima do limite da comissão — TN preparada (não implantada)

Plano: ClickUp 17tvzmv0qr5, tarefa T6. Estes arquivos ficam **fora de `src/`** de propósito: o
`execut.py` implanta tudo o que está em `src/**/*.sql` na próxima tag `v*.*.*`, e a trava só deve
entrar depois do período em modo log no sap-service (`desconto.limite.modo=log`, decisão 9).

| Arquivo | Onde entra |
| --- | --- |
| `tn-venda-teto-desconto.sql` | `src/transactions/SBO_SP_VALIDACAO_VENDA.sql`: o `DECLARE dataAtivacaoTetoDesconto` junto dos outros `DECLARE` do topo, e os dois blocos (pedido 17 e cotação 23) no corpo. Erro 89. |
| `tn-comissao-faixa-desconto.sql` | `src/transactions/SBO_SP_TransactionNotification_Rovema.sql`, dentro do `IF :object_type = 'comissao'`. |

## Antes de ativar

1. sap-service com os campos novos já criados no SAP: UDO `LIB_DESCONTO` e `OINV.U_lib_desconto`
   (`fields.trava=true`), `@AR_CF_LINHA.U_idTabela` (`fields.vf=true`).
2. Rodar o sap-service em modo log alguns dias com a regra `DESCONTO_ACIMA_COMISSAO` ativa nas
   filiais (Regras por Filial) e conferir no log o que seria retido. Comparar com a base da Força
   (`DESCMAXIMO1`, decisão 7).
3. Levantar as comissões sem teto: `GET /diagnostico-venda-futura/comissoes-sem-desconto`.
4. Trocar `desconto.limite.modo` para `bloqueio` e cadastrar os autorizadores do motivo
   `DESCONTO_ACIMA_COMISSAO`.
5. Copiar os blocos para `src/`, definir `dataAtivacaoTetoDesconto` e implantar.

## Roteiro de homologação

- Pedido dentro do teto passa; no teto exato passa; 0,02 p.p. acima é barrado com item, desconto e teto.
- Desconto escondido no preço (`DiscPrcnt = 0` e `U_preco_negociado` baixo) é barrado.
- Pedido acima do teto aprovado pelo portal (`U_lib_desconto` preenchido) passa, e o PATCH do
  desonerado logo depois também. O `@LIB_DESCONTO` fica com `U_tipoDoc`/`U_docEntry` do pedido,
  status `CONSUMIDA` e `U_tetoLiberado` = maior desconto aprovado.
- Outro pedido (ou cotação) do mesmo cliente com o mesmo `U_lib_desconto` digitado no cliente SAP é
  barrado; desconto acima do teto liberado também.
- Pedido copiado da cotação aprovada pelo portal passa.
- Retirada de venda futura, bonificação e venda para filial-cliente não são afetadas.
- Cotação → pedido feita no cliente SAP acima do teto é barrada.
- Pedido antigo (DocDate antes da ativação) continua editável.
- Comissão com `U_desconto` vazio ou fora de 0–100 é recusada no cadastro.
