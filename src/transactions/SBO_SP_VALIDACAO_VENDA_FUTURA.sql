CREATE OR REPLACE PROCEDURE SBO_SP_VALIDACAO_VENDA_FUTURA

(
    in object_type nvarchar(30),                 -- SBO Object Type
    in transaction_type nchar(1),                -- [A]dd, [U]pdate, [D]elete, [C]ancel, C[L]ose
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

DECLARE totalFrete number;
DECLARE freteAtual number;

IF :object_type IN('14') AND :transaction_type = 'A' then
	DECLARE contratoVfDev int = NULL;
	DECLARE bypassFreteDev int = 0;

	IF( EXISTS(
		SELECT
			1
		FROM
			"ORIN"
		WHERE
			"U_conciliar_automatico" = 0
			AND "DocEntry" = :list_of_cols_val_tab_del)
	) THEN
		error := '88';
    	error_message := 'Modifique o campo "Conciliar automaticamente?" para "SIM"';
END if;

-- Frete da devolução de venda futura ---------------------------------------------------------
-- A devolução estorna exatamente a fatia de frete que a nota devolvida cobrou, não a proporção
-- teórica do contrato:
--
--     frete = SOMA por nota base de ( frete da nota * base devolvida da nota / base da nota )
--
-- Se a nota devolvida saiu com frete a maior ou a menor, é esse mesmo valor que volta - do
-- contrário a devolução seria barrada por divergir de uma proporção que a nota nunca usou. O
-- saldo devolvido volta para o contrato (ver bloco do object_type 13, que desconta as ORIN do
-- acumulado) e as próximas retiradas reabsorvem a diferença.
-- Depende de RIN1."BaseEntry" preenchido, garantido pela validação de devolução avulsa abaixo.
--
-- Bypass: documento cujo "U_Rov_Funcionario" contém "windson" não é barrado pela conferência de
-- frete (ver bloco do object_type 13). Escape manual para regularizar documento que precisa sair
-- com frete fora da regra - o cálculo continua rodando, só o bloqueio é dispensado.
	SELECT
		max("U_venda_futura"),
		max(CASE WHEN UPPER(IFNULL("U_Rov_Funcionario", '')) LIKE '%WINDSON%' THEN 1 ELSE 0 END)
	INTO
		contratoVfDev, bypassFreteDev
	FROM "ORIN"
	WHERE "DocEntry" = :list_of_cols_val_tab_del AND "U_venda_futura" IS NOT NULL;

	IF :contratoVfDev IS NOT NULL THEN
		SELECT
			COALESCE(sum(ROUND(notaBase."frete" * devolvido."base" / NULLIF(notaBase."base", 0), 2, ROUND_HALF_DOWN)), 0)
		INTO
			totalFrete
		FROM (
				SELECT
					linha."BaseEntry" AS "nota",
					sum(ROUND(linha."Quantity" * COALESCE(linha."U_preco_negociado", linha."PriceBefDi", 0), 2)) AS "base"
				FROM "RIN1" linha
				WHERE
					linha."DocEntry" = :list_of_cols_val_tab_del
					AND linha."BaseType" = 13
					AND linha."BaseEntry" IS NOT NULL
				GROUP BY linha."BaseEntry"
			) devolvido
			INNER JOIN (
				SELECT
					nota."DocEntry" AS "nota",
					(SELECT sum(ROUND(l."Quantity" * COALESCE(l."U_preco_negociado", l."PriceBefDi", 0), 2))
					 FROM "INV1" l WHERE l."DocEntry" = nota."DocEntry") AS "base",
					(SELECT COALESCE(sum(COALESCE(NULLIF(e."U_frete_negociado", 0), e."LineTotal", 0)), 0)
					 FROM "INV3" e WHERE e."DocEntry" = nota."DocEntry" AND e."ExpnsCode" = 1) AS "frete"
				FROM "OINV" nota
				WHERE nota."DocEntry" IN (
					SELECT l."BaseEntry" FROM "RIN1" l
					WHERE l."DocEntry" = :list_of_cols_val_tab_del
					  AND l."BaseType" = 13
					  AND l."BaseEntry" IS NOT NULL
				)
			) notaBase ON notaBase."nota" = devolvido."nota";

		SELECT
			COALESCE(sum(COALESCE(NULLIF("U_frete_negociado", 0), "LineTotal", 0)), 0)
		INTO
			freteAtual
		FROM "RIN3"
		WHERE "DocEntry" = :list_of_cols_val_tab_del AND "ExpnsCode" = 1;

		IF IFNULL(:bypassFreteDev, 0) = 0 AND abs(:totalFrete - :freteAtual) > 0.01 THEN
			error := 88;
			error_message := 'O frete da devolução deve estornar o frete da nota devolvida. Sugestão '|| :totalFrete;
		END if;
	END IF;
END IF;

-- Devolução avulsa de venda futura -----------------------------------------------------------------
-- Bloqueia a devolução (ORIN) cujo documento base é venda futura quando a devolução é avulsa: as
-- linhas não têm vínculo com o documento base (RIN1."BaseEntry" nulo), existindo apenas a referência
-- em RIN21 -> nota fiscal base (OINV) com "U_venda_futura" preenchido. Nesse caso a devolução deve ser
-- vinculada ao documento base, não avulsa.
IF :object_type = '14' AND :transaction_type = 'A' THEN
	IF EXISTS (
		SELECT 1
		FROM "ORIN" D
			INNER JOIN "RIN1"  DL  ON D."DocEntry" = DL."DocEntry"
			INNER JOIN "RIN21" REF ON D."DocEntry" = REF."DocEntry" AND REF."RefObjType" = 13
			INNER JOIN "OINV"  NF  ON NF."DocEntry" = REF."RefDocEntr"
		WHERE
			D."DocEntry" = :list_of_cols_val_tab_del
			AND D."CANCELED" = 'N'
			AND DL."BaseEntry" IS NULL              -- linha sem vínculo com a nota base (avulsa)
			AND NF."U_venda_futura" IS NOT NULL     -- documento base é venda futura
	) THEN
		error := 7;
		error_message := 'Não é permitido devolução avulsa de contrato de venda futura';
	END IF;
END IF;


-- Cancelamento de devolução de venda futura ---------------------------------------------------
-- Devolução de contrato não se cancela, nem no cliente SAP nem pelo Service Layer: devolução errada
-- se desfaz com uma nova nota de saída. Vale para a devolução com o contrato no cabeçalho e para a que
-- só chega a ele pela nota devolvida, por linha (RIN1) ou por referência (RIN21, devolução avulsa).
-- O SAP cancela criando outra ORIN com "CANCELED" = 'C' e linhas com base na original (BaseType 14):
-- é ela que chega aqui na inclusão. O evento 'C', quando vem, traz a própria devolução.
IF :object_type = '14' AND :transaction_type IN ('A','C') THEN
	DECLARE devolucaoVfCancelada int = 0;

	SELECT COUNT(*) INTO devolucaoVfCancelada
	FROM "ORIN" DEV
	WHERE
		(
			(:transaction_type = 'C' AND DEV."DocEntry" = :list_of_cols_val_tab_del)
			OR (:transaction_type = 'A' AND DEV."DocEntry" IN (
				SELECT CL."BaseEntry"
				FROM "RIN1" CL
					INNER JOIN "ORIN" CANC ON CANC."DocEntry" = CL."DocEntry"
				WHERE
					CANC."DocEntry" = :list_of_cols_val_tab_del
					AND CANC."CANCELED" = 'C'
					AND CL."BaseType" = 14
			))
		)
		AND (
			IFNULL(DEV."U_venda_futura", 0) > 0
			OR EXISTS (
				SELECT 1
				FROM "RIN1" DL
					INNER JOIN "OINV" NF ON NF."DocEntry" = DL."BaseEntry"
				WHERE
					DL."DocEntry" = DEV."DocEntry"
					AND DL."BaseType" = 13
					AND (IFNULL(NF."U_venda_futura", 0) > 0 OR IFNULL(NF."U_entrega_vf", '0') = '1')
			)
			OR EXISTS (
				SELECT 1
				FROM "RIN21" REF
					INNER JOIN "OINV" NF ON NF."DocEntry" = REF."RefDocEntr"
				WHERE
					REF."DocEntry" = DEV."DocEntry"
					AND REF."RefObjType" = 13
					AND (IFNULL(NF."U_venda_futura", 0) > 0 OR IFNULL(NF."U_entrega_vf", '0') = '1')
			)
		);

	IF :devolucaoVfCancelada > 0 THEN
		error := 7;
		error_message := 'Devolução não pode ser cancelada; para desfazer, emita uma nova nota de saída.';
	END IF;
END IF;

-- Frete da nota de entrega de venda futura ----------------------------------------------------
-- O frete é rateado sobre o SALDO do contrato, não sobre o contrato inteiro:
--
--     frete = (valorFrete do contrato - frete já faturado) * QUANTIDADE desta nota
--             / (quantidade do contrato - quantidade já faturada)
--
-- A base é QUANTIDADE DE ITENS, não valor: o frete é calculado multiplicando pela quantidade
-- (ver Regiao.calcularFrete no sap-rovema), então retirar 1 item de 100 leva 1% do frete,
-- independente de aquele item ser o mais caro ou o mais barato do contrato.
--
-- Assim a nota absorve o desvio das anteriores: se alguma saiu com frete a maior ou a menor, o
-- residual encolhe/aumenta e as seguintes se ajustam sozinhas. Na última entrega a base da nota
-- iguala a base residual, então o frete dela é exatamente o residual e o somatório do contrato
-- sempre fecha no valorFrete contratado. Mesma fórmula de PedidoRetirada.freteResidual no
-- sap-rovema - as duas precisam andar juntas, senão toda nota nova é barrada aqui.
--
-- Residual não positivo (contrato já cobrou todo o frete, ou cobrou a maior) sugere zero: a nota
-- sai sem despesa de frete e passa, não se lança despesa adicional negativa.
--
-- Valor do frete de uma despesa = COALESCE(NULLIF("U_frete_negociado",0), "LineTotal", 0). Quando
-- o frete tem ICMS desonerado o DesoneradoService majora o "LineTotal" para que o líquido volte ao
-- combinado, então é o "U_frete_negociado" que representa o valor real - comparar com o "LineTotal"
-- majorado barraria a nota. Campo vazio ou zero é documento anterior a essa funcionalidade e cai no
-- "LineTotal", mantendo o comportamento antigo.
IF :object_type IN('13') AND :transaction_type IN('A') then
	DECLARE contratoVf        int    = NULL;
	DECLARE bypassFrete       int    = 0;
	DECLARE freteContrato     number = 0;
	DECLARE baseContrato      number = 0;
	DECLARE freteAcumulado    number = 0;
	DECLARE baseAcumulada     number = 0;
	DECLARE baseAtual         number = 0;
	DECLARE freteResidual     number = 0;
	DECLARE baseResidual      number = 0;

	-- só nota de entrega real; a nota de apropriação de adiantamento (INV9) nunca seta
	-- U_entrega_vf, então fica de fora.
	-- bypassFrete: "U_Rov_Funcionario" contendo "windson" dispensa o bloqueio (o valor sugerido
	-- continua sendo calculado, só não vira erro).
	SELECT
		max("U_venda_futura"),
		max(CASE WHEN UPPER(IFNULL("U_Rov_Funcionario", '')) LIKE '%WINDSON%' THEN 1 ELSE 0 END)
	INTO
		contratoVf, bypassFrete
	FROM "OINV"
	WHERE
		"DocEntry" = :list_of_cols_val_tab_del
		AND "U_venda_futura" IS NOT NULL
		AND IFNULL("U_entrega_vf", '0') = '1';

	IF :contratoVf IS NOT NULL THEN
		SELECT max(contrato."U_valorFrete"), max(contratoTotal."total")
		INTO freteContrato, baseContrato
		FROM "@AR_CONTRATO_FUTURO" contrato
			INNER JOIN (
				SELECT "DocEntry", sum("U_quantity") AS "total"
				FROM "@AR_CF_LINHA"
				GROUP BY "DocEntry"
			) contratoTotal ON contratoTotal."DocEntry" = contrato."DocEntry"
		WHERE contrato."DocEntry" = :contratoVf;

		-- tudo que o contrato faturou ANTES desta nota; devolução entra negativa, devolvendo
		-- saldo de base e de frete para o contrato
		SELECT COALESCE(sum("base"), 0), COALESCE(sum("frete"), 0)
		INTO baseAcumulada, freteAcumulado
		FROM (
			SELECT
				COALESCE(linha."Quantity", 0)                    AS "base",
				COALESCE(despesa."LineTotal", 0)                 AS "frete"
			FROM "OINV" nota
				LEFT JOIN (
					SELECT "DocEntry", sum("Quantity") AS "Quantity"
					FROM "INV1" GROUP BY "DocEntry"
				) linha ON linha."DocEntry" = nota."DocEntry"
				LEFT JOIN (
					SELECT "DocEntry", sum(COALESCE(NULLIF("U_frete_negociado", 0), "LineTotal", 0)) AS "LineTotal"
					FROM "INV3" WHERE "ExpnsCode" = 1 GROUP BY "DocEntry"
				) despesa ON despesa."DocEntry" = nota."DocEntry"
			WHERE
				nota."U_venda_futura" = :contratoVf
				AND nota."CANCELED" = 'N'
				AND IFNULL(nota."U_entrega_vf", '0') = '1'
				AND nota."DocEntry" <> :list_of_cols_val_tab_del   -- a própria nota fica de fora
			UNION ALL
			SELECT
				-COALESCE(linha."Quantity", 0),
				-COALESCE(despesa."LineTotal", 0)
			FROM "ORIN" devolucao
				LEFT JOIN (
					SELECT "DocEntry", sum("Quantity") AS "Quantity"
					FROM "RIN1" GROUP BY "DocEntry"
				) linha ON linha."DocEntry" = devolucao."DocEntry"
				LEFT JOIN (
					SELECT "DocEntry", sum(COALESCE(NULLIF("U_frete_negociado", 0), "LineTotal", 0)) AS "LineTotal"
					FROM "RIN3" WHERE "ExpnsCode" = 1 GROUP BY "DocEntry"
				) despesa ON despesa."DocEntry" = devolucao."DocEntry"
			WHERE
				devolucao."U_venda_futura" = :contratoVf
				AND devolucao."CANCELED" = 'N'
				-- devolução que estorna adiantamento (base 203) fica de fora: a linha dele tem
				-- quantidade = valor, e somada como itens devolvidos zerava o frete (contrato 699).
				-- Mesmo filtro de PedidoRetirada.freteResidual no sap-service.
				AND NOT EXISTS (
					SELECT 1 FROM "RIN1" adto
					WHERE adto."DocEntry" = devolucao."DocEntry" AND adto."BaseType" = 203
				)
		) faturado;

		SELECT
			COALESCE(max(linha."Quantity"), 0),
			COALESCE(max(despesa."LineTotal"), 0)
		INTO baseAtual, freteAtual
		FROM "OINV" nota
			LEFT JOIN (
				SELECT "DocEntry", sum("Quantity") AS "Quantity"
				FROM "INV1" GROUP BY "DocEntry"
			) linha ON linha."DocEntry" = nota."DocEntry"
			LEFT JOIN (
				SELECT "DocEntry", sum(COALESCE(NULLIF("U_frete_negociado", 0), "LineTotal", 0)) AS "LineTotal"
				FROM "INV3" WHERE "ExpnsCode" = 1 GROUP BY "DocEntry"
			) despesa ON despesa."DocEntry" = nota."DocEntry"
		WHERE nota."DocEntry" = :list_of_cols_val_tab_del;

		freteResidual := :freteContrato - :freteAcumulado;
		baseResidual  := :baseContrato  - :baseAcumulada;

		-- residual não positivo: o contrato já cobrou todo o frete (ou cobrou a maior). A nota
		-- sai sem frete e passa - não se lança despesa adicional negativa.
		IF :freteResidual <= 0 OR :baseResidual <= 0 THEN
			totalFrete := 0;
		ELSE
			SELECT ROUND(:freteResidual * :baseAtual / :baseResidual, 2, ROUND_HALF_DOWN)
			INTO totalFrete
			FROM "DUMMY";
		END IF;

		IF IFNULL(:bypassFrete, 0) = 0 AND abs(:totalFrete - :freteAtual) > 0.01 THEN
			error := 88;
			error_message := 'O frete deve ser proporcional ao saldo do contrato. Sugestão '|| :totalFrete;
		END if;
	END IF;
END IF;

IF :object_type IN('24','46') then
	IF( EXISTS(
		SELECT
			"ORCT".*
		FROM
			"RCT2"
			INNER JOIN "OJDT" ON "RCT2"."DocEntry" = "OJDT"."TransId"
			LEFT JOIN "ORCT" ON "RCT2"."DocNum" = "ORCT"."DocEntry"
		WHERE
			"InvType" = 30 AND "OJDT"."TransCode" in('VFET','VFEC')
			AND "ORCT"."DocEntry" = :list_of_cols_val_tab_del)) THEN
		error := '88';
    	error_message := 'Não e permitido efeturar contas a receber de uma reclassificação';
END if;
END IF;



    IF :object_type = '23' AND ( :transaction_type = 'A' OR :transaction_type = 'U') THEN
    	DECLARE v_isbn    VARCHAR(20) = '';

    	DECLARE v_contract_docentry INT;
	    DECLARE v_item_code nvarchar(50);

        DECLARE CURSOR c_cursor1 (v_isbn VARCHAR(20)) FOR
SELECT OQUT."U_venda_futura", QUT1."ItemCode"
FROM OQUT
         JOIN QUT1 ON OQUT."DocEntry" = QUT1."DocEntry"
WHERE OQUT."DocEntry" = :list_of_cols_val_tab_del;

FOR cur_row AS c_cursor1(v_isbn) DO
	      	--CALL ins_msg_proc('book title is: ' || :cur_row.title);

			-- Declaração de variáveis para armazenar o DocEntry do contrato e o ItemCode
			v_contract_docentry = cur_row."U_venda_futura";
			v_item_code = cur_row."ItemCode";


	        -- Verifica se o campo "U_venda_futura" é diferente de NULL
	        IF v_contract_docentry IS NOT NULL THEN
	            -- Verifica se existe algum valor negativo na subtração do total de contrato menos as quantidades de cotação, pedido e nota para o mesmo ItemCode
	            -- Cotação e pedido reservam só a quantidade em aberto da linha (OpenQty), como em saldo-itens-contrato.sql no sap-service:
	            -- o que já virou pedido ou nota é contado lá, e por Quantity contava duas vezes. A cotação que está sendo adicionada
	            -- ainda não teve baixa e vale inteira, por Quantity.
	            IF EXISTS (
	              WITH
				    CONTRATO AS
				    (
				        SELECT "DocEntry", "U_itemCode", SUM("U_quantity")AS TOTAL_CONTRATO
				        FROM "@AR_CF_LINHA"
				        WHERE "DocEntry" = :v_contract_docentry
				        GROUP BY "DocEntry", "U_itemCode"
				    ),
				    COTACAO AS
				    (
				        SELECT LINHACOTACAO."ItemCode", SUM(CASE WHEN COTACAO."DocEntry" = :list_of_cols_val_tab_del AND :transaction_type = 'A'
				                THEN LINHACOTACAO."Quantity" ELSE LINHACOTACAO."OpenQty" END) AS TOTAL_COTACAO
				        FROM OQUT COTACAO
				        INNER JOIN QUT1 LINHACOTACAO ON COTACAO."DocEntry" = LINHACOTACAO."DocEntry"
				        INNER JOIN CONTRATO ON CONTRATO."DocEntry" = COTACAO."U_venda_futura" AND LINHACOTACAO."ItemCode" = CONTRATO."U_itemCode"
				      	WHERE COTACAO."DocStatus" = 'O' AND COTACAO."CANCELED" = 'N' AND LINHACOTACAO."LineStatus" = 'O'
				        GROUP BY LINHACOTACAO."ItemCode"
				    ),
				    PEDIDO AS
				    (
				        SELECT LINHAPEDIDO."ItemCode", SUM(LINHAPEDIDO."OpenQty") AS TOTAL_PEDIDO
				        FROM ORDR PEDIDO
				        INNER JOIN RDR1 LINHAPEDIDO ON PEDIDO."DocEntry" = LINHAPEDIDO."DocEntry"
				        INNER JOIN CONTRATO ON CONTRATO."DocEntry" = PEDIDO."U_venda_futura" AND LINHAPEDIDO."ItemCode" = CONTRATO."U_itemCode"
				        WHERE PEDIDO."DocStatus" = 'O' AND PEDIDO."CANCELED" = 'N' AND LINHAPEDIDO."LineStatus" = 'O'
				        GROUP BY LINHAPEDIDO."ItemCode"
				    ),
				    NOTA AS
				    (
				        SELECT LINHANOTA."ItemCode", SUM(LINHANOTA."Quantity") AS TOTAL_NOTA
				        FROM OINV NOTA
				        INNER JOIN INV1 LINHANOTA ON NOTA."DocEntry" = LINHANOTA."DocEntry"
				        INNER JOIN CONTRATO ON CONTRATO."DocEntry" = NOTA."U_venda_futura" AND LINHANOTA."ItemCode" = CONTRATO."U_itemCode"
				        WHERE "CANCELED" = 'N'
				        GROUP BY LINHANOTA."ItemCode"
				    ),
				    DEVOLUCAO AS
				    (
				        SELECT LINHANOTA."ItemCode", SUM(LINHANOTA."Quantity") AS TOTAL_NOTA
				        FROM ORIN NOTA
				        INNER JOIN RIN1 LINHANOTA ON NOTA."DocEntry" = LINHANOTA."DocEntry"
				        INNER JOIN CONTRATO ON CONTRATO."DocEntry" = NOTA."U_venda_futura" AND LINHANOTA."ItemCode" = CONTRATO."U_itemCode"
				        WHERE "CANCELED" = 'N'
				        GROUP BY LINHANOTA."ItemCode"
				    )
				    SELECT
				        CONTRATO."U_itemCode",
				        COALESCE(CONTRATO.TOTAL_CONTRATO, 0) +
				        COALESCE(DEVOLUCAO.TOTAL_NOTA, 0) -
				        COALESCE(COTACAO.TOTAL_COTACAO, 0) -
				        COALESCE(PEDIDO.TOTAL_PEDIDO, 0) -
				        COALESCE(NOTA.TOTAL_NOTA, 0) AS RESULTADO
				    FROM CONTRATO
				    LEFT JOIN COTACAO ON CONTRATO."U_itemCode" = COTACAO."ItemCode"
				    LEFT JOIN PEDIDO ON CONTRATO."U_itemCode" = PEDIDO."ItemCode"
				    LEFT JOIN NOTA ON CONTRATO."U_itemCode" = NOTA."ItemCode"
				    LEFT JOIN DEVOLUCAO ON CONTRATO."U_itemCode" = DEVOLUCAO."ItemCode"
				    WHERE
				    	CONTRATO."U_itemCode" = :v_item_code AND
						COALESCE(CONTRATO.TOTAL_CONTRATO, 0) +
				       	COALESCE(DEVOLUCAO.TOTAL_NOTA, 0) -
				  		COALESCE(COTACAO.TOTAL_COTACAO, 0) -
						COALESCE(PEDIDO.TOTAL_PEDIDO, 0) -
				      	COALESCE(NOTA.TOTAL_NOTA, 0) < 0
	            ) THEN
	                -- Se qualquer resultado for negativo para o item específico e o item está na cotação, defina o erro e a mensagem de erro
	                error := 7;
	                error_message := 'Erro: Não pode ocorrer retirada pois a quantidade é inferior ao contrato para o item ' || v_item_code;
END IF;

END IF;
END FOR;
END IF;

-- Adiantamento de venda futura fora do contrato -----------------------------------------------
-- Um adiantamento (ODPI) marcado com "U_venda_futura" é dinheiro que o cliente pagou por aquele
-- contrato. Só pode ser apropriado (INV9) por uma nota do MESMO contrato. Sem isso o passivo do
-- contrato é baixado sem a saída da mercadoria e a conciliação automática (VFET -> VFEC) nunca
-- fecha, deixando o contrato preso.

IF :object_type = '13' AND :transaction_type IN ('A') THEN
	DECLARE contratoAdt nvarchar(50) = '';

	SELECT
		MAX(IFNULL(TRIM(ADT."U_venda_futura"), ''))
	INTO
		contratoAdt
	FROM
		"OINV" NOTA
		INNER JOIN "INV9" APROP ON APROP."DocEntry" = NOTA."DocEntry"
		INNER JOIN "ODPI" ADT   ON ADT."DocEntry"   = APROP."BaseAbs"
	WHERE
		NOTA."DocEntry" = :list_of_cols_val_tab_del
		AND NOTA."CANCELED" = 'N'
		AND IFNULL(TRIM(ADT."U_venda_futura"), '') <> ''                            -- adiantamento é de venda futura
		AND IFNULL(TRIM(NOTA."U_venda_futura"), '')
			<> IFNULL(TRIM(ADT."U_venda_futura"), '');                              -- nota é de outro contrato (ou de nenhum)

	IF IFNULL(contratoAdt, '') <> '' THEN
		error := 7;
		error_message := 'Adiantamento do contrato de venda futura ' || contratoAdt ||
			' só pode ser utilizado em nota do próprio contrato.';
	END IF;
END IF;

-- Adiantamento abatido na própria nota de entrega ---------------------------------------------
-- A entrega de venda futura sai sem pagamento: o adiantamento é usado depois, na nota de apropriação
-- (INV9 na nota que aponta para a entrega em "U_TX_DocEntryRef", sempre com "U_entrega_vf" = '0').
-- Entrega que abate o adiantamento nela mesma (INV9 na própria nota) nasce fechada no SAP: não gera
-- apropriação e o Service Layer recusa a devolução dela pelo portal.
-- Casos reais, todos lançados no cliente SAP: contratos 318, 353, 656, 693, 727 e 745.
--
-- Vale para qualquer adiantamento, não só o marcado com o contrato: no 353 (NF 70021) o adiantamento
-- não tinha "U_venda_futura". Exceção: o PIX pago do próprio pedido faturado, que a
-- SBO_SP_VALIDACAO_FINANCEIRA obriga a abater - sem ela as duas regras barrariam a nota. O pedido é achado
-- como lá: pela linha da nota ou pela linha da entrega (DLN1) em que a nota se baseia.
-- Só na inclusão: o abatimento não muda depois, e na atualização travaria as notas que já existem.
-- Documento de cancelamento ('C') fica de fora, para essas notas poderem ser canceladas.
IF :object_type = '13' AND :transaction_type = 'A' THEN
	DECLARE entregaComAdiantamento int = 0;

	SELECT COUNT(*) INTO entregaComAdiantamento
	FROM
		"OINV" NOTA
		INNER JOIN "INV9" APROP ON APROP."DocEntry" = NOTA."DocEntry"
		LEFT JOIN "ODPI" ADT    ON ADT."DocEntry"   = APROP."BaseAbs"
	WHERE
		NOTA."DocEntry" = :list_of_cols_val_tab_del
		AND NOTA."CANCELED" = 'N'
		AND IFNULL(TRIM(NOTA."U_venda_futura"), '') <> ''
		AND IFNULL(NOTA."U_entrega_vf", '0') = '1'                                  -- é a nota de entrega/retirada
		AND NOT EXISTS (
			SELECT 1
			FROM "INV1" LINHA
			LEFT JOIN "DLN1" LINHA_ENTREGA
				ON LINHA."BaseType" = 15
				AND LINHA_ENTREGA."DocEntry" = LINHA."BaseEntry"
				AND LINHA_ENTREGA."LineNum" = LINHA."BaseLine"
			WHERE
				LINHA."DocEntry" = NOTA."DocEntry"
				AND ADT."U_TX_DocTypeRef" = 17                                      -- PIX do pedido desta nota
				AND (
					(LINHA."BaseType" = 17 AND LINHA."BaseEntry" = ADT."U_TX_DocEntryRef")
					OR (LINHA_ENTREGA."BaseType" = 17 AND LINHA_ENTREGA."BaseEntry" = ADT."U_TX_DocEntryRef")
				)
		);

	IF :entregaComAdiantamento > 0 THEN
		error := 7;
		error_message := 'Adiantamento não pode ser usado diretamente pelos documentos';
	END IF;
END IF;

-- Cobrança em entrega de venda futura ---------------------------------------------------------
-- A cobrança da venda futura já foi emitida nos boletos dos adiantamentos do contrato. A nota de
-- entrega da retirada não pode sair com forma de pagamento ligada a carteira do BankPlus, senão
-- é emitido um segundo boleto sobre a mesma mercadoria.
IF :object_type = '13' AND :transaction_type IN ('A','U') THEN
	IF EXISTS (
		SELECT 1
		FROM "OINV" NOTA
		WHERE
			NOTA."DocEntry" = :list_of_cols_val_tab_del
			AND NOTA."CANCELED" = 'N'
			AND NOTA."DocStatus" = 'O'
			AND IFNULL(TRIM(NOTA."U_venda_futura"), '') <> ''
			AND IFNULL(NOTA."U_entrega_vf", '0') = '1'                              -- é a nota de entrega/retirada
			AND EXISTS (
				SELECT 1
				FROM "IV_IB_ContractBank" CB
				WHERE CB."PayMethCode" = NOTA."PeyMethod"                           -- forma de pagamento gera boleto
			)
	) THEN
		error := 7;
		error_message := 'Entrega de venda futura não pode ter forma de pagamento de cobrança. ' ||
			'Retire a forma de pagamento de boleto — a cobrança já foi feita nos boletos do contrato.';
	END IF;
END IF;

-- Faturamento de retirada sem boleto do contrato ----------------------------------------------
-- O pedido de retirada pode ser lançado antes de os boletos do contrato existirem (o sap-rovema
-- deixou de exigir na retirada), mas a nota não: a entrega é paga pelos adiantamentos do contrato,
-- e faturar sem eles entrega a mercadoria sem cobrança nenhuma - a nota de entrega também não pode
-- ter boleto próprio (ver "Cobrança em entrega de venda futura").
-- Boleto = adiantamento (ODPI) do contrato que vale: não cancelado e sem devolução (ORIN base 203)
-- não cancelada; pago ou não, basta existir. ODPI devolvido e ainda vinculado ao contrato (caso do
-- nº 6854 do contrato 658) não conta - é a mesma definição de "boleto que vale" do emitir-boletos
-- e da troca no sap-rovema e da regra de inadimplência (SBO_SP_VALIDACAO_FINANCEIRA). Documento de
-- cancelamento ('C') fica de fora, para a nota poder ser cancelada.
IF :object_type = '13' AND :transaction_type = 'A' THEN
	DECLARE contratoSemBoleto nvarchar(50) = '';

	SELECT
		MAX(IFNULL(TRIM(NOTA."U_venda_futura"), ''))
	INTO
		contratoSemBoleto
	FROM
		"OINV" NOTA
	WHERE
		NOTA."DocEntry" = :list_of_cols_val_tab_del
		AND NOTA."CANCELED" = 'N'
		AND IFNULL(TRIM(NOTA."U_venda_futura"), '') <> ''
		AND IFNULL(NOTA."U_entrega_vf", '0') = '1'                                  -- é a nota de entrega/retirada
		AND NOT EXISTS (
			SELECT 1
			FROM "ODPI" ADT
			WHERE
				IFNULL(TRIM(ADT."U_venda_futura"), '') = IFNULL(TRIM(NOTA."U_venda_futura"), '')
				AND ADT."CANCELED" = 'N'
				AND NOT EXISTS (
					SELECT 1
					FROM "RIN1" DEVL
						INNER JOIN "ORIN" DEV ON DEV."DocEntry" = DEVL."DocEntry"
					WHERE
						DEVL."BaseEntry" = ADT."DocEntry"
						AND DEVL."BaseType" = 203
						AND DEV."CANCELED" = 'N'
				)
		);

	IF IFNULL(contratoSemBoleto, '') <> '' THEN
		error := 7;
		error_message := 'Contrato de venda futura ' || contratoSemBoleto ||
			' sem boletos emitidos. Emita os boletos do contrato antes de faturar a retirada.';
	END IF;
END IF;

-- Reclassificação de entrega de venda futura duplicada ----------------------------------------
-- O sap-rovema lança um VFET por nota de entrega (ReclassificacaoEntregaVendaFuturaSchedule) e,
-- quando a apropriação do adiantamento concilia, o código muda para VFEC. A checagem de
-- idempotência do serviço procurava só VFET pela referência, então quando a nota voltava a aparecer
-- aberta o schedule lançava um segundo VFET da mesma entrega, e a conciliação seguinte apropriava
-- adiantamento do contrato de novo sobre mercadoria já paga.
-- Caso real: contrato 585, NF 73782 - VFEC 1502448 (25/09) e 1516918 (15/10); o segundo consumiu
-- os R$ 160 do adiantamento de devolução 6087. Também contrato 342, NF 72733 (1491666/1491668).
--
-- Mesma entrega = mesmo "Ref1" (DocNum da nota) e mesmo "Memo", que o serviço monta com o número
-- do contrato e da nota (memoReclassificacao em ReclassificacaoEntregaVendaFuturaSchedule - mudar
-- o texto lá exige mudar aqui). Lançamento estornado (o original com estorno apontando para ele, ou o
-- próprio estorno) não conta, para a sanitização poder refazer a reclassificação.
IF :object_type = '30' AND :transaction_type = 'A' THEN
	DECLARE reclassificacaoAnterior int = NULL;

	SELECT
		MAX(ANT."TransId")
	INTO
		reclassificacaoAnterior
	FROM
		"OJDT" NOVO
		INNER JOIN "OJDT" ANT
			ON  ANT."Ref1" = NOVO."Ref1"
			AND ANT."Memo" = NOVO."Memo"
			AND ANT."TransId" <> NOVO."TransId"
	WHERE
		NOVO."TransId" = :list_of_cols_val_tab_del
		AND NOVO."TransCode" = 'VFET'
		AND NOVO."StornoToTr" IS NULL
		AND ANT."TransCode" IN ('VFET', 'VFEC')
		AND ANT."StornoToTr" IS NULL
		AND NOT EXISTS (
			SELECT 1 FROM "OJDT" EST WHERE EST."StornoToTr" = ANT."TransId"
		);

	IF :reclassificacaoAnterior IS NOT NULL THEN
		error := 7;
		error_message := 'Entrega de venda futura já reclassificada no lançamento ' ||
			:reclassificacaoAnterior || '. Estorne-o antes de reclassificar de novo.';
	END IF;
END IF;
-- Apropriação de adiantamento acima do valor da entrega -----------------------------------------
-- A apropriação (nota com INV9 que aponta para a entrega em "U_TX_DocEntryRef") é uma por entrega e
-- nunca passa do total da nota menos as devoluções, nem por centavos: o que sobra do adiantamento é
-- crédito do cliente e fica no adiantamento dele, não vira ganho. A menos pode (baixa com spread, a
-- diferença vai para perda), por isso só o excesso é barrado. Sem tolerância: o app saca exatamente o
-- saldo líquido. Em produção, 39 entregas já têm apropriação ativa acima dele, a maioria devolvida por
-- inteiro (conferido em 2026-12-23): elas ficam como estão, só uma nova apropriação é recusada. O
-- ConciliacaoVendaFuturaSchedule do sap-rovema apropriava uma vez para cada VFET da mesma nota,
-- então reclassificação duplicada (duas instâncias rodando o schedule ao mesmo tempo) virava
-- adiantamento do cliente consumido em dobro.
-- Casos reais: contrato 342, NF 72733 (R$ 19.714,37 apropriados duas vezes, 72736 e 72737); contrato
-- 585, NF 73782 (R$ 160, 73871 e 74682); contrato 22, NF 53787 (três apropriações de R$ 3.780).
-- Conta as apropriações não canceladas, inclusive esta; cancelada ('Y') e documento de cancelamento
-- ('C') ficam de fora, para a sanitização poder cancelar e refazer.
IF :object_type = '13' AND :transaction_type = 'A' THEN
	DECLARE notaEntrega    int    = NULL;
	DECLARE totalEntrega   number = 0;
	DECLARE totalApropriado number = 0;
	DECLARE totalDevolvido number = 0;
	DECLARE devolucoesAmbiguas int = 0;
	DECLARE entregaCancelada int = 0;

	SELECT
		MAX(ENTREGA."DocEntry"),
		MAX(ENTREGA."DocTotal")
	INTO
		notaEntrega, totalEntrega
	FROM
		"OINV" NOVA
		INNER JOIN "OINV" ENTREGA ON ENTREGA."DocEntry" = NOVA."U_TX_DocEntryRef"
	WHERE
		NOVA."DocEntry" = :list_of_cols_val_tab_del
		AND NOVA."CANCELED" = 'N'
		AND IFNULL(TRIM(NOVA."U_venda_futura"), '') <> ''
		AND EXISTS (SELECT 1 FROM "INV9" WHERE "INV9"."DocEntry" = NOVA."DocEntry");

	IF :notaEntrega IS NOT NULL THEN
		SELECT COUNT(*) INTO entregaCancelada
		FROM "OINV" ENTREGA
		WHERE ENTREGA."DocEntry" = :notaEntrega
		  AND COALESCE(ENTREGA."CANCELED", '') <> 'N';

		-- DocTotal inclui impostos e frete. Quando uma ORIN cobre mais de uma nota (ou tem
		-- linhas sem base), nao ha rateio seguro do total por entrega: recusa para analise.
		SELECT COUNT(*) INTO devolucoesAmbiguas
		FROM "ORIN" DEV
		WHERE DEV."CANCELED" = 'N'
		  AND (EXISTS (SELECT 1 FROM "RIN1" L WHERE L."DocEntry" = DEV."DocEntry"
		               AND L."BaseType" = 13 AND L."BaseEntry" = :notaEntrega)
		       OR EXISTS (SELECT 1 FROM "RIN21" R WHERE R."DocEntry" = DEV."DocEntry"
		                  AND R."RefObjType" = 13 AND R."RefDocEntr" = :notaEntrega))
		  AND (NOT EXISTS (SELECT 1 FROM "RIN1" L WHERE L."DocEntry" = DEV."DocEntry")
		       OR EXISTS (SELECT 1 FROM "RIN1" L WHERE L."DocEntry" = DEV."DocEntry"
		                  AND (COALESCE(L."BaseType", -1) <> 13 OR COALESCE(L."BaseEntry", -1) <> :notaEntrega))
		       OR EXISTS (SELECT 1 FROM "RIN21" R WHERE R."DocEntry" = DEV."DocEntry"
		                  AND R."RefObjType" = 13 AND R."RefDocEntr" <> :notaEntrega));

		SELECT COALESCE(SUM(DEV."DocTotal"), 0) INTO totalDevolvido
		FROM "ORIN" DEV
		WHERE DEV."CANCELED" = 'N'
		  AND (EXISTS (SELECT 1 FROM "RIN1" L WHERE L."DocEntry" = DEV."DocEntry"
		               AND L."BaseType" = 13 AND L."BaseEntry" = :notaEntrega)
		       OR EXISTS (SELECT 1 FROM "RIN21" R WHERE R."DocEntry" = DEV."DocEntry"
		                  AND R."RefObjType" = 13 AND R."RefDocEntr" = :notaEntrega));

		SELECT
			COALESCE(SUM(APROP."DrawnSum"), 0)
		INTO
			totalApropriado
		FROM
			"OINV" APROPRIACAO
			INNER JOIN "INV9" APROP ON APROP."DocEntry" = APROPRIACAO."DocEntry"
		WHERE
			APROPRIACAO."U_TX_DocEntryRef" = :notaEntrega
			AND APROPRIACAO."CANCELED" = 'N';

		IF :entregaCancelada > 0 THEN
			error := 7;
			error_message := 'Entrega de venda futura cancelada não pode ser apropriada.';
		ELSEIF :devolucoesAmbiguas > 0 THEN
			error := 7;
			error_message := 'Devolução com múltiplas bases ou linhas sem base: confira antes de apropriar.';
		ELSEIF :totalApropriado > 0 AND :totalApropriado > :totalEntrega - :totalDevolvido THEN
			error := 7;
			error_message := 'A entrega de venda futura já foi apropriada. Apropriado ' || :totalApropriado ||
				' para saldo líquido de ' || (:totalEntrega - :totalDevolvido) || '.';
		END IF;
	END IF;
END IF;

-- Nota única na devolução de venda futura -----------------------------------------------------
-- O estorno usa o total da devolução para uma nota. A mesma nota pode constar na base e na referência.
IF :object_type = '14' AND :transaction_type IN ('A','U') AND IFNULL(:error, 0) = 0 THEN
	IF EXISTS (
		SELECT 1
		FROM "ORIN" DEV
		CROSS JOIN (
			SELECT COUNT(NOTAS."DocEntry") AS "Quantidade",
				MAX(CASE WHEN IFNULL(NF."U_venda_futura", 0) > 0 OR IFNULL(NF."U_entrega_vf", '0') = '1' THEN 1 ELSE 0 END) AS "VendaFutura"
			FROM (
				SELECT "BaseEntry" AS "DocEntry" FROM "RIN1"
				WHERE "DocEntry" = :list_of_cols_val_tab_del AND "BaseType" = 13
				UNION
				SELECT "RefDocEntr" FROM "RIN21"
				WHERE "DocEntry" = :list_of_cols_val_tab_del AND "RefObjType" = 13
			) NOTAS
			LEFT JOIN "OINV" NF ON NF."DocEntry" = NOTAS."DocEntry"
		) COBERTURA
		WHERE DEV."DocEntry" = :list_of_cols_val_tab_del
			AND DEV."CANCELED" = 'N'
			AND (IFNULL(DEV."U_venda_futura", 0) > 0 OR COBERTURA."VendaFutura" = 1)
			AND (
				COBERTURA."Quantidade" > 1
				OR (
					EXISTS (
						SELECT 1 FROM "RIN1" DL WHERE DL."DocEntry" = DEV."DocEntry"
							AND DL."BaseType" = 13 AND DL."BaseEntry" IS NOT NULL
					)
					AND EXISTS (
						SELECT 1 FROM "RIN1" DL WHERE DL."DocEntry" = DEV."DocEntry"
							AND IFNULL(DL."BaseEntry", -1) = -1
					)
				)
			)
	) THEN
		error := 7;
		error_message := 'Devolução de contrato deve ter uma única nota, sem misturar linhas com e sem documento base.';
	END IF;
END IF;

-- Atualização de nota de venda futura após a devolução -----------------------------------------
-- A devolução ativa não pode abranger outra nota nem misturar linhas com e sem documento base.
IF :object_type = '13' AND :transaction_type = 'U' AND IFNULL(:error, 0) = 0 THEN
	IF EXISTS (
		SELECT 1
		FROM "OINV" NF
		WHERE NF."DocEntry" = :list_of_cols_val_tab_del
			AND (IFNULL(NF."U_venda_futura", 0) > 0 OR IFNULL(NF."U_entrega_vf", '0') = '1')
			AND EXISTS (
				SELECT 1 FROM "ORIN" DEV
				WHERE DEV."CANCELED" = 'N'
					AND DEV."DocEntry" IN (
						SELECT "DocEntry" FROM "RIN1" WHERE "BaseType" = 13 AND "BaseEntry" = :list_of_cols_val_tab_del
						UNION ALL
						SELECT "DocEntry" FROM "RIN21" WHERE "RefObjType" = 13 AND "RefDocEntr" = :list_of_cols_val_tab_del
					)
					AND (
						EXISTS (
							SELECT 1 FROM "RIN1" DL WHERE DL."DocEntry" = DEV."DocEntry"
								AND DL."BaseType" = 13 AND DL."BaseEntry" <> :list_of_cols_val_tab_del
						)
						OR EXISTS (
							SELECT 1 FROM "RIN21" REF WHERE REF."DocEntry" = DEV."DocEntry"
								AND REF."RefObjType" = 13 AND REF."RefDocEntr" <> :list_of_cols_val_tab_del
						)
						OR (
							EXISTS (
								SELECT 1 FROM "RIN1" DL WHERE DL."DocEntry" = DEV."DocEntry"
									AND DL."BaseType" = 13 AND DL."BaseEntry" IS NOT NULL
								)
							AND EXISTS (
								SELECT 1 FROM "RIN1" DL WHERE DL."DocEntry" = DEV."DocEntry"
									AND IFNULL(DL."BaseEntry", -1) = -1
							)
						)
					)
			)
	) THEN
		error := 7;
		error_message := 'A devolução vinculada a esta nota abrange mais de uma nota ou mistura linhas com e sem documento base.';
	END IF;
END IF;

END;
