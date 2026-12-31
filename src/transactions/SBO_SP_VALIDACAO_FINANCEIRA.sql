CREATE OR REPLACE PROCEDURE SBO_SP_VALIDACAO_FINANCEIRA

(
	in object_type nvarchar(30), 				-- SBO Object Type
	in transaction_type nchar(1),				-- [A]dd, [U]pdate, [D]elete, [C]ancel, C[L]ose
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

DECLARE qtdPixPendente int;
DECLARE pixDocNum int;
DECLARE pixExigido decimal(19,6);
DECLARE valorNegociado number;
DECLARE totalDocumento number;
DECLARE toleranciaResiduo number;

IF :object_type IN ('17') AND :transaction_type IN ('A','U') THEN

--    IF EXISTS (
--        SELECT
--            1
--        FROM
--            ORDR
--        WHERE
--             ORDR."BPLId" IN (2,4,11,17, 18)
--            AND ORDR."DocEntry" = :list_of_cols_val_tab_del
--            AND EXISTS (
--                SELECT
--                    1
--                FROM
--                    CLIENTEINADIMPLENTES CI
--                WHERE
--                    CI."CardCode" = ORDR."CardCode"
--            )
--    ) THEN
--
--        error := 7;
--        error_message := 'Não é permitido realizar venda para cliente com titulo vencido';
--
--    END IF;
 	IF EXISTS (
        SELECT
            1
        FROM
            ORDR
        WHERE
            ORDR."DocEntry" = :list_of_cols_val_tab_del
            AND EXISTS (
                SELECT
                    1
                FROM
                    CLIENTEINADIMPLENTES CI
                WHERE
                    CI."CardCode" = ORDR."CardCode"
            )
            AND fnValidaOtpBypass('INADIMPLENCIA', ORDR."U_otp_liberacao") = 0
            -- Consumidor Final (cadastro generico de balcao) nao trava por inadimplencia
            AND ORDR."CardCode" <> 'CLI0003676'
            -- Retirada de contrato de venda futura quitado nao bloqueia: todo adiantamento
            -- (ODPI do cliente, nao cancelado e sem devolucao) do contrato existente esta pago, sem parcela em aberto.
            AND NOT (
                EXISTS (
                    SELECT 1 FROM "@AR_CONTRATO_FUTURO" ACF
                    WHERE TO_NVARCHAR(ACF."DocEntry") = TRIM(TO_NVARCHAR(ORDR."U_venda_futura"))
                )
                AND EXISTS (
                    SELECT 1
                    FROM ODPI AD
                    WHERE TO_NVARCHAR(AD."U_venda_futura") = TRIM(TO_NVARCHAR(ORDR."U_venda_futura"))
                        AND AD."CardCode" = ORDR."CardCode"
                        AND AD."CANCELED" = 'N'
                        AND NOT EXISTS (
                            SELECT 1
                            FROM RIN1 RL
                                INNER JOIN ORIN R2 ON R2."DocEntry" = RL."DocEntry"
                            WHERE RL."BaseEntry" = AD."DocEntry"
                                AND RL."BaseType" = 203
                                AND R2."CANCELED" = 'N'
                        )
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM ODPI AD
                        INNER JOIN DPI6 PA ON PA."DocEntry" = AD."DocEntry"
                    WHERE TO_NVARCHAR(AD."U_venda_futura") = TRIM(TO_NVARCHAR(ORDR."U_venda_futura"))
                        AND AD."CardCode" = ORDR."CardCode"
                        AND AD."CANCELED" = 'N'
                        AND PA."InsTotal" - IFNULL(PA."PaidToDate", 0) - IFNULL(PA."TotalBlck", 0) > 0
                        AND NOT EXISTS (
                            SELECT 1
                            FROM RIN1 RL
                                INNER JOIN ORIN R2 ON R2."DocEntry" = RL."DocEntry"
                            WHERE RL."BaseEntry" = AD."DocEntry"
                                AND RL."BaseType" = 203
                                AND R2."CANCELED" = 'N'
                        )
                )
            )
    ) THEN

        error := 17;
        error_message := 'Não é permitido realizar venda para cliente com titulo vencido';

    END IF;

END IF;

-- Nota de pedido que ainda espera o calculo do ICMS desonerado (erro 89) -----------------------
-- O pedido nasce com U_pedido_update = '1' e o job do sap-rovema (SalesOrderCalculaDesoneradoSchedule,
-- a cada 15 s) sobe o preco e volta para '0'. Nota feita antes disso sai com o preco sem o desonerado, e a
-- conferencia do valor negociado (erro 88) nao pega: a nota copia o '1' do pedido. 19 contratos de venda futura sairam assim.
-- Filiais: as mesmas do job (imposto.icms.desonerado.filiais). Nas outras o pedido fica em '1' para sempre,
-- entao sem esse filtro elas nao faturariam mais.
-- So na inclusao, sem o documento de cancelamento: nota antiga com pedido parado em '1' continua podendo ser alterada e cancelada.
-- Nota feita de uma entrega: o pedido e o da linha da entrega (DLN1).
-- Fica aqui, e nao na SBO_SP_VALIDACAO_VENDA com a regra da entrega, porque a SBO_SP_TransactionNotification_Rovema, chamada
-- depois da VENDA, zera o erro das notas. Nao troca a recusa de uma regra anterior.
IF :object_type = '13' AND :transaction_type = 'A' AND IFNULL(:error, 0) = 0 THEN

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
            'O pedido ainda está calculando o ICMS desonerado e fica pendente até o cálculo terminar. Tente de novo depois do cálculo.';
    END IF;

END IF;

-- Nota diferente do valor negociado (erro 88) ---------------------------------------------------
-- Mesma conta e mesma folga da trava do pedido, explicadas na SBO_SP_VALIDACAO_VENDA. Fica aqui, e nao la, pelo mesmo
-- motivo do erro 89 acima. Nao troca a recusa de uma regra anterior.
-- Encontrado = DocTotal + DpmAmnt: o adiantamento usado na nota (PIX pago, por exemplo) abate o DocTotal, que
-- chega a zero. Sem somar de volta, toda nota paga por adiantamento seria recusada.
-- So na inclusao e nunca no documento de cancelamento ('C'): ha nota antiga fora da regra, e ela tem que continuar
-- podendo ser alterada e cancelada.
IF :object_type = '13' AND :transaction_type = 'A' AND IFNULL(:error, 0) = 0 THEN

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
      AND cab."CANCELED" <> 'C'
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

-- Nota fiscal de saida de pedido com PIX pago: obriga apropriar o adiantamento ---------------
-- O PIX gerado pelo pedido (sap-service, PixController.gerarChavePixByValor) vira um
-- adiantamento ODPI com U_TX_DocTypeRef = 17 e U_TX_DocEntryRef = DocEntry do pedido.
-- Se esse adiantamento esta pago (DocStatus 'C'), sem devolucao e com saldo, a nota que vem
-- do pedido (direto ou pela entrega) tem que abater em INV9 o menor valor entre o saldo e o total da nota.
-- Com mais de um PIX no pedido vale a soma dos saldos. Nota menor que o saldo usa so o total dela, e o resto fica
-- para a proxima; usar mais que o total da nota tambem e recusado.
-- Conta: a pagar = DocTotal, ja sem o abatido. Tem que ser zero o menor entre a sobra dos PIX e o a pagar.
-- Saldo = DocTotal do adiantamento - DrawnSum das outras notas nao canceladas (INV9) + DrawnSum das
-- devolucoes nao canceladas dessas notas (RIN9), que devolvem o valor ao adiantamento. E a conta do proprio
-- SAP (ODPI.DpmAppl) e tem que ser a mesma do sap-rovema (carregamento-pix-pago.sql), que monta o abatimento.
-- Caso real: adiantamento 5150 (ODPI 11928), R$ 6.757,73 livres no SAP e tidos como usados aqui. O pedido dele
-- (138180) so tem R$ 3.790,02 a faturar: exigir o saldo inteiro deixava o pedido sem nota possivel.
-- Devolucao = ORIN nao cancelada com base no adiantamento (devolucao-adiantamento.sql).
IF :object_type = '13' AND :transaction_type = 'A' THEN

    pedidosDaNota =
        SELECT L."BaseEntry" AS "Pedido"
        FROM INV1 L
        INNER JOIN OINV NF ON NF."DocEntry" = L."DocEntry"
        WHERE L."DocEntry" = :list_of_cols_val_tab_del
            AND NF."CANCELED" = 'N'
            AND L."BaseType" = 17
        UNION
        SELECT E."BaseEntry" AS "Pedido"
        FROM INV1 L
        INNER JOIN OINV NF ON NF."DocEntry" = L."DocEntry"
        INNER JOIN DLN1 E ON E."DocEntry" = L."BaseEntry" AND E."LineNum" = L."BaseLine"
        WHERE L."DocEntry" = :list_of_cols_val_tab_del
            AND NF."CANCELED" = 'N'
            AND L."BaseType" = 15
            AND E."BaseType" = 17;

    pixPendente =
        SELECT
            P."DocNum",
            P."Usado" + P."Falta" AS "Exigido"
        FROM (
        SELECT
            COALESCE(MIN(CASE WHEN ABS(A."Saldo" - A."NestaNota") > 0.01 THEN A."DocNum" END), MIN(A."DocNum")) AS "DocNum",
            SUM(A."NestaNota") AS "Usado",
            LEAST(SUM(A."Saldo" - A."NestaNota"), MAX(A."APagar")) AS "Falta"
        FROM (
            SELECT
                DPI."DocNum",
                DPI."DocTotal" - COALESCE((
                    SELECT SUM(AP."DrawnSum")
                    FROM INV9 AP
                    INNER JOIN OINV OUTRA ON OUTRA."DocEntry" = AP."DocEntry"
                    WHERE AP."BaseAbs" = DPI."DocEntry"
                        AND OUTRA."CANCELED" = 'N'
                        AND OUTRA."DocEntry" <> :list_of_cols_val_tab_del
                ), 0) + COALESCE((
                    SELECT SUM(DVA."DrawnSum")
                    FROM RIN9 DVA
                    INNER JOIN ORIN DVN ON DVN."DocEntry" = DVA."DocEntry"
                    WHERE DVA."BaseAbs" = DPI."DocEntry"
                        AND DVN."CANCELED" = 'N'
                ), 0) AS "Saldo",
                COALESCE((
                    SELECT SUM(AP."DrawnSum")
                    FROM INV9 AP
                    WHERE AP."BaseAbs" = DPI."DocEntry"
                        AND AP."DocEntry" = :list_of_cols_val_tab_del
                ), 0) AS "NestaNota",
                (
                    SELECT NF."DocTotal"
                    FROM OINV NF
                    WHERE NF."DocEntry" = :list_of_cols_val_tab_del
                ) AS "APagar"
            FROM ODPI DPI
            INNER JOIN :pedidosDaNota P
                ON DPI."U_TX_DocEntryRef" = P."Pedido"
            WHERE DPI."U_TX_DocTypeRef" = 17
                AND DPI."CANCELED" = 'N'
                AND DPI."DocStatus" = 'C'
                AND NOT EXISTS (
                    SELECT 1
                    FROM RIN1 DV
                    INNER JOIN ORIN DEV ON DEV."DocEntry" = DV."DocEntry"
                    WHERE DV."BaseType" = 203
                        AND DV."BaseEntry" = DPI."DocEntry"
                        AND DEV."CANCELED" = 'N'
                )
        ) A
        WHERE A."Saldo" > 0.01
        ) P
        WHERE ABS(P."Falta") > 0.01;

    SELECT COUNT(1) INTO qtdPixPendente FROM :pixPendente;

    -- Recusa anterior continua valendo (89 ou 88 acima, por exemplo): o PIX e cobrado na proxima tentativa.
    IF :qtdPixPendente > 0 AND IFNULL(:error, 0) = 0 THEN

        SELECT "DocNum", "Exigido"
        INTO pixDocNum, pixExigido
        FROM :pixPendente;

        error := 7;
        error_message :=
            'Pedido com PIX pago: a nota tem que usar o adiantamento ' || TO_NVARCHAR(:pixDocNum) ||
            ', no total de R$ ' || REPLACE(TO_NVARCHAR(CAST(ROUND(:pixExigido, 2) AS DECIMAL(19,2))), '.', ',') ||
            ' (o menor entre o saldo dos PIX do pedido e o total da nota).';

    END IF;

END IF;

END;
