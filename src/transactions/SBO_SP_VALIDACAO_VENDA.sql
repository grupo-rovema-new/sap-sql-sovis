CREATE OR replace  PROCEDURE SBO_SP_VALIDACAO_VENDA

(
    in object_type nvarchar(30),
    in transaction_type nchar(1),
    in num_of_cols_in_key int,
    in list_of_key_cols_tab_del nvarchar(255),
    in list_of_cols_val_tab_del nvarchar(255),
    INOUT error int,
    INOUT error_message nvarchar(200)
)
LANGUAGE SQLSCRIPT
SQL SECURITY INVOKER
AS
BEGIN

DECLARE valorNegociado number;
DECLARE totalDocumento number;
-- Folga para o residuo de arredondamento do desonerado, calculada por documento a partir da
-- quantidade e do numero de linhas. Ver "Tolerancia_Arredondamento_Desonerado".
DECLARE toleranciaResiduo number;

-- Compara o valor combinado com o total FINAL do documento, incluindo frete.
-- Esperado = produtos negociados + frete negociado + demais despesas lancadas.
-- Frete (ExpnsCode 1): U_frete_negociado positivo, senao LineTotal, como no servico.
-- TotalExpns ja inclui frete: substituimos sua parcela bruta pelo valor negociado.
-- As despesas sao agregadas antes do join para nao multiplica-las pelo numero de itens.
-- Encontrado = DocTotal (na nota, mais o adiantamento usado). Nao subtrair novamente impostos de RDR4/INV4, inclusive tipo 10.
-- Cotacao 176603: produtos 27330,71 + frete 3960,00 = 31290,71;
-- DocTotal 31290,73, diferenca 0,02 dentro da tolerancia 0,132.
-- Mantidos os filtros de filial, utilizacao, cliente-filial e calculo pendente.

-- Pedido de venda
IF :object_type = '17' AND :transaction_type IN ('A','U') THEN

    SELECT
        ROUND(
            SUM(
                CASE
                    WHEN COALESCE(linha."U_preco_negociado", 0) > 0
                        THEN ROUND(linha."U_preco_negociado" * linha."Quantity", 2)
                    ELSE ROUND(COALESCE(linha."LineTotal", 0), 2)
                END
            )
            + MAX(
                COALESCE(cab."TotalExpns", 0)
                - COALESCE(frete."FreteLancado", 0)
                + COALESCE(frete."FreteEsperado", 0)
            ),
            2
        ),
        ROUND(MAX(cab."DocTotal"), 2),
        "Tolerancia_Arredondamento_Desonerado"(
            SUM(COALESCE(linha."Quantity", 0)), COUNT(1))
    INTO
        valorNegociado,
        totalDocumento,
        toleranciaResiduo
    FROM "ORDR" cab
    INNER JOIN "RDR1" linha ON linha."DocEntry" = cab."DocEntry"
    INNER JOIN "OUSG" usg ON usg."ID" = linha."Usage"
    LEFT JOIN (
        SELECT d."DocEntry",
            SUM(COALESCE(d."LineTotal", 0)) AS "FreteLancado",
            SUM(
                CASE
                    WHEN COALESCE(d."U_frete_negociado", 0) > 0 THEN d."U_frete_negociado"
                    ELSE COALESCE(d."LineTotal", 0)
                END
            ) AS "FreteEsperado"
        FROM "RDR3" d
        WHERE d."ExpnsCode" = 1
          AND d."DocEntry" = :list_of_cols_val_tab_del
        GROUP BY d."DocEntry"
    ) frete ON frete."DocEntry" = cab."DocEntry"
    WHERE cab."DocEntry" = :list_of_cols_val_tab_del
      AND cab."BPLId" IN (2, 4, 11, 17, 18)
      AND COALESCE(usg."FreeChrgBP", 'N') = 'N'
      AND NOT EXISTS (
          SELECT 1 FROM "OBPL" filial_cliente
          WHERE filial_cliente."DflCust" = cab."CardCode"
            AND COALESCE(filial_cliente."Disabled", 'N') = 'N'
      )
      AND COALESCE(cab."U_pedido_update", '0') <> '1'
      AND EXISTS (
          SELECT 1 FROM "RDR1" linha_negociada
          WHERE linha_negociada."DocEntry" = cab."DocEntry"
            AND COALESCE(linha_negociada."U_preco_negociado", 0) > 0
      );

    IF valorNegociado IS NOT NULL
       AND ABS(ROUND(valorNegociado, 2) - ROUND(totalDocumento, 2)) > :toleranciaResiduo
    THEN
        error := 88;
        error_message :=
              'O total do documento diverge do valor negociado. Esperado '
            || TO_NVARCHAR(valorNegociado)
            || ', encontrado '
            || TO_NVARCHAR(totalDocumento)
            || ' (tolerancia '
            || TO_NVARCHAR(ROUND(:toleranciaResiduo, 2))
            || ')';
    END IF;

END IF;

-- Nota fiscal de saida
-- Encontrado = DocTotal + DpmAmnt: o adiantamento usado na nota (PIX pago, por exemplo) abate o DocTotal, que
-- chega a zero. Sem somar de volta, toda nota paga por adiantamento seria recusada.
IF :object_type = '13' AND :transaction_type IN ('A','U') THEN

    SELECT
        ROUND(
            SUM(
                CASE
                    WHEN COALESCE(linha."U_preco_negociado", 0) > 0
                        THEN ROUND(linha."U_preco_negociado" * linha."Quantity", 2)
                    ELSE ROUND(COALESCE(linha."LineTotal", 0), 2)
                END
            )
            + MAX(
                COALESCE(cab."TotalExpns", 0)
                - COALESCE(frete."FreteLancado", 0)
                + COALESCE(frete."FreteEsperado", 0)
            ),
            2
        ),
        ROUND(MAX(cab."DocTotal" + COALESCE(cab."DpmAmnt", 0)), 2),
        "Tolerancia_Arredondamento_Desonerado"(
            SUM(COALESCE(linha."Quantity", 0)), COUNT(1))
    INTO
        valorNegociado,
        totalDocumento,
        toleranciaResiduo
    FROM "OINV" cab
    INNER JOIN "INV1" linha ON linha."DocEntry" = cab."DocEntry"
    INNER JOIN "OUSG" usg ON usg."ID" = linha."Usage"
    LEFT JOIN (
        SELECT d."DocEntry",
            SUM(COALESCE(d."LineTotal", 0)) AS "FreteLancado",
            SUM(
                CASE
                    WHEN COALESCE(d."U_frete_negociado", 0) > 0 THEN d."U_frete_negociado"
                    ELSE COALESCE(d."LineTotal", 0)
                END
            ) AS "FreteEsperado"
        FROM "INV3" d
        WHERE d."ExpnsCode" = 1
          AND d."DocEntry" = :list_of_cols_val_tab_del
        GROUP BY d."DocEntry"
    ) frete ON frete."DocEntry" = cab."DocEntry"
    WHERE cab."DocEntry" = :list_of_cols_val_tab_del
      AND cab."BPLId" IN (2, 4, 11, 17, 18)
      AND COALESCE(usg."FreeChrgBP", 'N') = 'N'
      AND NOT EXISTS (
          SELECT 1 FROM "OBPL" filial_cliente
          WHERE filial_cliente."DflCust" = cab."CardCode"
            AND COALESCE(filial_cliente."Disabled", 'N') = 'N'
      )
      AND COALESCE(cab."U_pedido_update", '0') <> '1'
      AND EXISTS (
          SELECT 1 FROM "INV1" linha_negociada
          WHERE linha_negociada."DocEntry" = cab."DocEntry"
            AND COALESCE(linha_negociada."U_preco_negociado", 0) > 0
      );

    IF valorNegociado IS NOT NULL
       AND ABS(ROUND(valorNegociado, 2) - ROUND(totalDocumento, 2)) > :toleranciaResiduo
    THEN
        error := 88;
        error_message :=
              'O total do documento diverge do valor negociado. Esperado '
            || TO_NVARCHAR(valorNegociado)
            || ', encontrado '
            || TO_NVARCHAR(totalDocumento)
            || ' (tolerancia '
            || TO_NVARCHAR(ROUND(:toleranciaResiduo, 2))
            || ')';
    END IF;

END IF;

-- Nota de pedido que ainda espera o calculo do ICMS desonerado
-- O pedido nasce com U_pedido_update = '1' e o job do sap-rovema (SalesOrderCalculaDesoneradoSchedule,
-- a cada 15 s) sobe o preco e volta para '0'. Nota feita antes disso sai com o preco sem o desonerado, e a
-- conferencia acima nao pega: a nota copia o '1' do pedido. 19 contratos de venda futura sairam assim.
-- Filiais: as mesmas do job (imposto.icms.desonerado.filiais). Nas outras o pedido fica em '1' para sempre,
-- entao sem esse filtro elas nao faturariam mais.
-- So na criacao: nota antiga com pedido parado em '1' continua podendo ser alterada.
-- Nota feita de uma entrega: o pedido e o da linha da entrega (DLN1), como na SBO_SP_VALIDACAO_FINANCEIRA.
IF :object_type = '13' AND :transaction_type = 'A' THEN

    IF EXISTS (
        SELECT 1
        FROM "OINV" cab
        INNER JOIN "INV1" linha ON linha."DocEntry" = cab."DocEntry"
        LEFT JOIN "DLN1" entrega
            ON linha."BaseType" = 15
            AND entrega."DocEntry" = linha."BaseEntry"
            AND entrega."LineNum" = linha."BaseLine"
        INNER JOIN "ORDR" pedido
            ON (linha."BaseType" = 17 AND pedido."DocEntry" = linha."BaseEntry")
            OR (entrega."BaseType" = 17 AND pedido."DocEntry" = entrega."BaseEntry")
        WHERE cab."DocEntry" = :list_of_cols_val_tab_del
            AND cab."CANCELED" = 'N'
            AND pedido."BPLId" IN (2, 4, 11, 17, 18)
            AND pedido."U_pedido_update" = '1'
    )
    THEN
        error := 89;
        error_message :=
            'O pedido ainda está calculando o ICMS desonerado; aguarde alguns segundos e tente de novo. Se continuar, confira o preço do pedido e peça a liberação manual.';
    END IF;

END IF;

-- Entrega de pedido que ainda espera o calculo: mesma regra. A entrega fecha o pedido e o job so le pedido
-- aberto, entao o calculo nunca mais rodaria e a nota da entrega ficaria barrada para sempre.
IF :object_type = '15' AND :transaction_type = 'A' THEN

    IF EXISTS (
        SELECT 1
        FROM "ODLN" cab
        INNER JOIN "DLN1" linha ON linha."DocEntry" = cab."DocEntry"
        INNER JOIN "ORDR" pedido ON pedido."DocEntry" = linha."BaseEntry"
        WHERE cab."DocEntry" = :list_of_cols_val_tab_del
            AND cab."CANCELED" = 'N'
            AND linha."BaseType" = 17
            AND pedido."BPLId" IN (2, 4, 11, 17, 18)
            AND pedido."U_pedido_update" = '1'
    )
    THEN
        error := 89;
        error_message :=
            'O pedido ainda está calculando o ICMS desonerado; aguarde alguns segundos e tente de novo. Se continuar, confira o preço do pedido e peça a liberação manual.';
    END IF;

END IF;

-- Devolucao de saida na sequencia 1 (Cancelado, modelo 0, sem NF-e)
-- Essa sequencia e so para devolucao de adiantamento: todas as linhas tem que ter base no
-- adiantamento (RIN1."BaseType" = 203, ODPI). O sap-service usa ela em
-- DownPaymentService.estornarPorDevolucao. Devolucao de nota, sem base ou com base mista tem
-- que sair em sequencia que emite NF-e. O documento de cancelamento (CANCELED = 'C') fica de
-- fora, senao nao daria para cancelar uma devolucao de adiantamento.
IF :object_type = '14' AND :transaction_type = 'A' THEN

    IF EXISTS (
        SELECT 1
        FROM "ORIN" cab
        INNER JOIN "RIN1" linha ON linha."DocEntry" = cab."DocEntry"
        WHERE cab."DocEntry" = :list_of_cols_val_tab_del
            AND cab."SeqCode" = 1
            AND cab."CANCELED" = 'N'
            AND COALESCE(linha."BaseType", -1) <> 203
    )
    THEN
        error := 7;
        error_message :=
            'A sequencia Cancelado so pode ser usada em devolucao de adiantamento. '
            || 'Para devolucao de nota, use uma sequencia que emite NF-e.';
    END IF;

END IF;

END;
