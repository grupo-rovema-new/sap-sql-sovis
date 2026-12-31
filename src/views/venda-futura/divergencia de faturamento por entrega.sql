-- Divergencia de faturamento por entrega - Venda Futura
--
-- Objetivo: dado um contrato de venda futura, mostrar qual entrega (nota/devolucao)
-- saiu com valor diferente do previsto.
--
-- Previsto por documento:
--   produtos = SUM(Quantity * U_preco_negociado) das linhas
--   frete da NOTA      = (frete do contrato - frete ja faturado antes dela) * quantidade da nota
--                        / (quantidade do contrato - quantidade ja faturada antes dela)
--                        Sem saldo de frete ou de quantidade, o previsto e zero.
--   frete da DEVOLUCAO = a fatia do frete que a nota devolvida cobrou (por valor devolvido)
--   E a mesma regra de PedidoRetirada.freteResidual (sap-rovema) e da
--   SBO_SP_VALIDACAO_VENDA_FUTURA: mudou la, tem que mudar aqui.
-- Faturado por documento:
--   frete    = despesa adicional 1, pelo U_frete_negociado quando preenchido (frete com ICMS
--              desonerado tem o LineTotal majorado; o combinado e o negociado)
--   produtos = DocTotal - frete
--
-- Filtro: so entram notas com U_entrega_vf = '1' (marcado pela aplicacao na entrega,
-- PedidoRetirada.kt) - notas do contrato que nao sao entrega ficam de fora.
-- A devolucao NAO usa esse filtro de proposito: devolucao avulsa vinculada depois ao
-- contrato (ContratoVendaFuturaController / VincularDevolucao) nao tem a flag marcada e
-- sumiria da conferencia. Devolucao de adiantamento (linha com base 203) nao e devolucao de
-- mercadoria e fica de fora, como na regra do frete.
--
-- "SituacaoFrete":
--   OK                      -> diferenca de ate R$ 0,01, a mesma tolerancia do SAP
--   DIVERGENTE              -> frete fora da regra
--   ANTERIOR A REGRA ATUAL  -> nota criada antes de 04/09/2026, quando o rateio era outro. A
--                              diferenca e so indicativa, nao quer dizer erro
--   SEM NOTA BASE           -> devolucao avulsa: nao ha nota para calcular o previsto
--
-- Ressalvas:
--  - "ja faturado antes" segue a ordem de criacao dos documentos. Nota cancelada conta ate a
--    criacao do cancelamento, porque era esse o saldo que o SAP via.
--  - usa a quantidade e o frete ATUAIS do contrato: se uma troca mudou o contrato depois, as
--    notas anteriores a ela podem aparecer divergentes sem erro.
--  - a nota seguinte absorve o desvio da anterior, entao a soma de "DiferencaTotal" nao e a
--    diferenca do contrato: uma nota pode divergir e o contrato fechar certo. Para o contrato
--    use a consulta "contratos entregues com erro no faturamento.sql".


-- =====================================================================
-- 1) QUAL ENTREGA DIVERGIU  (informar o DocEntry do contrato em "parametro")
-- =====================================================================

WITH parametro AS (
    SELECT 161 AS "Contrato" FROM DUMMY          -- <<< DocEntry do contrato aqui
),

contrato AS (
    SELECT
        vf."DocEntry",
        vf."DocNum",
        COALESCE(vf."U_valorFrete", 0)                     AS "FreteContrato",
        SUM(l."U_quantity")                                AS "QtdContrato"
    FROM "@AR_CONTRATO_FUTURO" vf
    INNER JOIN "@AR_CF_LINHA" l ON l."DocEntry" = vf."DocEntry"
    INNER JOIN parametro p      ON p."Contrato" = vf."DocEntry"
    GROUP BY vf."DocEntry", vf."DocNum", vf."U_valorFrete"
),

-- todos os documentos, inclusive cancelados ('Y') e os cancelamentos ('C'), para o saldo
docs AS (
    SELECT
        'NOTA'                                  AS "Tipo",
        CASE WHEN n."CANCELED" = 'C' THEN -1 ELSE 1 END    AS "Sinal",
        n."CANCELED", n."CreateDate", n."CreateTS",
        n."DocEntry", n."DocNum", n."DocDate", n."U_entrega_vf" AS "EntregaVF",
        n."DocTotal",
        (SELECT COALESCE(SUM(l."Quantity"), 0)
         FROM INV1 l WHERE l."DocEntry" = n."DocEntry")    AS "Qtd",
        (SELECT COALESCE(SUM(l."Quantity" * COALESCE(l."U_preco_negociado", 0)), 0)
         FROM INV1 l WHERE l."DocEntry" = n."DocEntry")    AS "ProdutosPrevisto",
        (SELECT COALESCE(SUM(COALESCE(NULLIF(e."U_frete_negociado", 0), e."LineTotal", 0)), 0)
         FROM INV3 e WHERE e."DocEntry" = n."DocEntry" AND e."ExpnsCode" = 1) AS "Frete"
    FROM OINV n
    INNER JOIN parametro p ON n."U_venda_futura" = TO_NVARCHAR(p."Contrato")
    WHERE n."U_entrega_vf" = '1'          -- so notas de entrega de venda futura

    UNION ALL

    SELECT
        'DEVOLUCAO',
        CASE WHEN d."CANCELED" = 'C' THEN 1 ELSE -1 END,
        d."CANCELED", d."CreateDate", d."CreateTS",
        d."DocEntry", d."DocNum", d."DocDate", d."U_entrega_vf",
        d."DocTotal",
        (SELECT COALESCE(SUM(l."Quantity"), 0)
         FROM RIN1 l WHERE l."DocEntry" = d."DocEntry"),
        (SELECT COALESCE(SUM(l."Quantity" * COALESCE(l."U_preco_negociado", 0)), 0)
         FROM RIN1 l WHERE l."DocEntry" = d."DocEntry"),
        (SELECT COALESCE(SUM(COALESCE(NULLIF(e."U_frete_negociado", 0), e."LineTotal", 0)), 0)
         FROM RIN3 e WHERE e."DocEntry" = d."DocEntry" AND e."ExpnsCode" = 1)
    FROM ORIN d
    INNER JOIN parametro p ON d."U_venda_futura" = TO_NVARCHAR(p."Contrato")
    WHERE NOT EXISTS (
        SELECT 1 FROM RIN1 a WHERE a."DocEntry" = d."DocEntry" AND a."BaseType" = 203
    )
),

-- o que o contrato ja tinha faturado antes de cada documento
saldo AS (
    SELECT
        d.*,
        COALESCE(SUM(d."Sinal" * d."Frete") OVER (
            ORDER BY d."CreateDate", d."CreateTS", d."Tipo", d."DocEntry"
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0)  AS "FreteAntes",
        COALESCE(SUM(d."Sinal" * d."Qtd") OVER (
            ORDER BY d."CreateDate", d."CreateTS", d."Tipo", d."DocEntry"
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0)  AS "QtdAntes"
    FROM docs d
),

-- base (valor negociado) devolvida de cada nota, por devolucao
devolvido AS (
    SELECT l."DocEntry", l."BaseEntry" AS "Nota",
           SUM(ROUND(l."Quantity" * COALESCE(l."U_preco_negociado", l."PriceBefDi", 0), 2)) AS "Base"
    FROM RIN1 l
    INNER JOIN docs dd ON dd."Tipo" = 'DEVOLUCAO' AND dd."DocEntry" = l."DocEntry"
    WHERE l."BaseType" = 13
      AND l."BaseEntry" IS NOT NULL
    GROUP BY l."DocEntry", l."BaseEntry"
),

frete_devolucao AS (
    SELECT dv."DocEntry",
           SUM(ROUND(
               (SELECT COALESCE(SUM(COALESCE(NULLIF(e."U_frete_negociado", 0), e."LineTotal", 0)), 0)
                FROM INV3 e WHERE e."DocEntry" = dv."Nota" AND e."ExpnsCode" = 1)
               * dv."Base"
               / NULLIF((SELECT SUM(ROUND(l."Quantity" * COALESCE(l."U_preco_negociado", l."PriceBefDi", 0), 2))
                         FROM INV1 l WHERE l."DocEntry" = dv."Nota"), 0)
           , 2, ROUND_HALF_DOWN))                          AS "FreteEsperado"
    FROM devolvido dv
    GROUP BY dv."DocEntry"
),

conferencia AS (
    SELECT
        c."DocNum"                                         AS "Contrato",
        s."Tipo", s."DocNum", s."DocDate", s."CreateDate", s."CreateTS", s."DocEntry", s."EntregaVF",
        s."Sinal" * s."ProdutosPrevisto"                   AS "ProdutosPrevisto",
        s."Sinal" * (s."DocTotal" - s."Frete")             AS "Produtos",
        s."Sinal" * s."Frete"                              AS "Frete",
        CASE
            WHEN s."Tipo" = 'DEVOLUCAO'
                THEN -fd."FreteEsperado"                   -- nulo quando nao ha nota base
            WHEN c."FreteContrato" - s."FreteAntes" <= 0 OR c."QtdContrato" - s."QtdAntes" <= 0
                THEN 0
            ELSE ROUND((c."FreteContrato" - s."FreteAntes") * s."Qtd"
                       / NULLIF(c."QtdContrato" - s."QtdAntes", 0), 2, ROUND_HALF_DOWN)
        END                                                AS "FreteEsperado"
    FROM saldo s
    CROSS JOIN contrato c
    LEFT JOIN frete_devolucao fd ON s."Tipo" = 'DEVOLUCAO' AND fd."DocEntry" = s."DocEntry"
    WHERE s."CANCELED" = 'N'
)

SELECT
    x."Contrato",
    x."Tipo",
    x."DocNum"                                                       AS "Documento",
    x."DocDate"                                                      AS "Data",
    x."EntregaVF",

    ROUND(x."ProdutosPrevisto", 2)                                   AS "ProdutosPrevisto",
    ROUND(x."Produtos", 2)                                           AS "ProdutosFaturado",
    ROUND(x."Produtos" - x."ProdutosPrevisto", 2)                    AS "DiferencaProdutos",

    x."FreteEsperado",
    ROUND(x."Frete", 2)                                              AS "FreteFaturado",
    ROUND(x."Frete" - x."FreteEsperado", 2)                          AS "DiferencaFrete",
    CASE
        WHEN x."FreteEsperado" IS NULL                          THEN 'SEM NOTA BASE'
        WHEN ABS(x."Frete" - x."FreteEsperado") <= 0.01         THEN 'OK'
        WHEN x."Tipo" = 'NOTA' AND x."CreateDate" < '2026-09-04' THEN 'ANTERIOR A REGRA ATUAL'
        ELSE 'DIVERGENTE'
    END                                                              AS "SituacaoFrete",

    ROUND(x."ProdutosPrevisto" + x."FreteEsperado", 2)               AS "TotalEsperado",
    ROUND(x."Produtos" + x."Frete", 2)                               AS "TotalFaturado",
    ROUND((x."Produtos" + x."Frete")
          - (x."ProdutosPrevisto" + x."FreteEsperado"), 2)           AS "DiferencaTotal"

FROM conferencia x
ORDER BY x."CreateDate", x."CreateTS", x."Tipo", x."DocEntry";


-- =====================================================================
-- 2) DRILL-DOWN POR ITEM  (informar o DocNum da nota encontrada acima)
-- =====================================================================

SELECT
    n."DocNum"                                              AS "Nota",
    l."LineNum",
    l."ItemCode",
    l."Dscription",
    l."Quantity",
    l."U_preco_negociado"                                   AS "PrecoNegociado",
    l."PriceBefDi"                                          AS "PrecoNota",
    l."DiscPrcnt"                                           AS "DescontoPct",
    ROUND(l."Quantity" * COALESCE(l."U_preco_negociado", 0), 2) AS "Previsto",
    ROUND(l."LineTotal", 2)                                 AS "Faturado",
    ROUND(l."LineTotal" - l."Quantity" * COALESCE(l."U_preco_negociado", 0), 2) AS "Diferenca"
FROM OINV n
INNER JOIN INV1 l ON l."DocEntry" = n."DocEntry"
WHERE n."DocNum" = 61534                                    -- <<< DocNum da nota aqui
ORDER BY l."LineNum";
