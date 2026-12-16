# Vínculo manual de adiantamento ao contrato de venda futura: TN preparada (não implantada)

O portal (sap-service, `VinculoAdiantamentoService` e `DevolucaoAdiantamentoService`) já confere
tudo antes de vincular, substituir ou devolver um adiantamento (ODPI). Esta TN protege o caminho
que não passa pelo portal: alguém editando o `U_venda_futura` do ODPI direto no cliente SAP.

O bloco fica **fora de `src/` de propósito**. O `execut.py` implanta tudo o que está em
`src/**/*.sql` na próxima tag `v*.*.*`. A regra depende de como o histórico de documentos (`ADOC`)
se comporta para o objeto 203, e isso ainda não foi validado em HMG. Se ela entrar antes dessa
validação, pode barrar atualizações legítimas de adiantamentos já vinculados: PIX, BankPlus,
comentários.

| Arquivo | Onde entra |
| --- | --- |
| `tn-vinculo-adiantamento.sql` | `src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql`, no fim do corpo, antes do `END;`. Erro 7. |

## O que a regra faz

Ela age em `object_type = '203'` com `transaction_type = 'U'`, quando o `U_venda_futura` está
preenchido e é diferente do valor anterior. O valor anterior vem da última linha do `ADOC`
(`ObjType '203'`, maior `LogInstanc`).

| Checagem | Com histórico | Sem histórico |
| --- | --- | --- |
| Já pertence a outro contrato (valor anterior preenchido) | barra | não se aplica |
| Cancelado (`ODPI.CANCELED <> 'N'`) | barra | barra |
| Devolvido (ORIN base 203 não cancelada) | barra | **não confere** |
| Usado em nota (INV9 de OINV não cancelada) | barra | **não confere** |
| Cliente/filial diferente do contrato, ou contrato inexistente | barra | barra |

Sem histórico, a regra não consegue separar "vinculando agora" de "já estava vinculado". Por isso
só ficam as checagens que nunca recusam uma atualização legítima.

## Antes de ativar (HMG)

1. **O `ADOC` guarda a versão anterior no momento da TN?** Num ODPI vinculado ao contrato A, troque
   o `U_venda_futura` para B no cliente SAP e veja se a última linha do `ADOC` (`ObjType '203'`)
   ainda traz A quando a TN roda. Se a linha da versão nova for gravada antes da TN, a checagem
   "já pertence" nunca dispara: nesse caso a regra precisa ler outra fonte.
2. **O histórico (log de alterações) está ligado para adiantamentos?** Confira em Administração >
   Inicialização do sistema > Configurações gerais (log de alterações) se o 203 gera linhas no
   `ADOC`, ou se elas aparecem no `ADPI`. Se for no `ADPI`, troque `"ADOC"` por `"ADPI"` no bloco
   e tire o filtro `ObjType`.
3. Confira que um ODPI sem `U_venda_futura` atualizado pelo BankPlus, pelo PIX do portal ou à mão
   (comentário) passa.
4. Confira que um ODPI já vinculado, apropriado numa nota (INV9) ou devolvido, continua aceitando
   atualizações (PIX, BankPlus, comentário). Atenção: a checagem "cancelado" roda mesmo sem linha de
   histórico. Um ODPI **cancelado e vinculado** a contrato tem qualquer atualização de campo de
   usuário recusada (erro 7), mesmo sem histórico. Confirme em HMG se algum processo (BankPlus, PIX,
   rotina de estorno) atualiza UDF de adiantamento cancelado; se sim, a checagem precisa considerar o
   valor anterior antes de ativar.

## Roteiro de homologação

- Vincular pelo portal (vincular/substituir): passa.
- Desvincular pelo portal (substituir/devolver deixam `U_venda_futura` vazio): a regra não age.
- No cliente SAP, preencher o `U_venda_futura` de um ODPI:
  - livre, pago, do mesmo cliente/filial: passa;
  - cancelado: barra;
  - de outro cliente ou filial, ou com contrato inexistente: barra;
  - devolvido ou usado em nota: barra (só com histórico).
- No cliente SAP, trocar o `U_venda_futura` de um ODPI vinculado ao contrato A para B: barra com
  "já pertence ao contrato A" (só com histórico).

## Para ativar

1. Fazer as checagens de HMG acima e ajustar o bloco se o histórico estiver em outra tabela.
2. Copiar o bloco de `tn-vinculo-adiantamento.sql` (sem o cabeçalho "PREPARADO") para o fim de
   `src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql`, antes do `END;`.
3. Implantar na próxima tag.
