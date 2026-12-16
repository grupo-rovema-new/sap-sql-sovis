-- PREPARADO, NAO IMPLANTADO (vinculo manual de adiantamento da venda futura).
-- Fica fora de src/ de proposito: o execut.py implanta tudo em src/**/*.sql na proxima tag.
-- Para ativar: ver README.md desta pasta.
--
-- Bloco para src/transactions/SBO_SP_VALIDACAO_VENDA_FUTURA.sql, no fim do corpo (antes do END;).

-- Vínculo manual de adiantamento a contrato de venda futura ------------------------------------
-- O portal vincula/substitui adiantamento conferindo tudo (sap-rovema VinculoAdiantamentoService),
-- mas o "U_venda_futura" do ODPI também pode ser editado direto no SAP. Ao preencher ou trocar o
-- contrato, o adiantamento não pode estar cancelado, devolvido (ORIN base 203 não cancelada) nem
-- usado em nota (INV9 de OINV não cancelada), tem que ser do mesmo cliente e filial do contrato e
-- não pode estar saindo de outro contrato.
-- Valor anterior: última linha do histórico (ADOC, ObjType 203, maior "LogInstanc"), o mesmo padrão
-- do bloqueio de imposto desonerado do pedido. Sem histórico não dá para separar "vinculando agora"
-- de "já vinculado": só valem cancelado e cliente/filial, que nunca recusam uma atualização legítima
-- (devolvido e utilizado em nota ficam de fora, senão o PIX e o BankPlus não conseguem mais
-- atualizar um adiantamento vinculado e já apropriado ou devolvido). Se o contrato não mudou, nada é conferido: um adiantamento já vinculado e depois
-- apropriado ou devolvido continua podendo ser atualizado (PIX, comentários). Validar em HMG que o
-- histórico guarda a versão anterior no momento da TN.
IF :object_type = '203' AND :transaction_type = 'U' THEN
	DECLARE contratoVinculo   nvarchar(50) = '';
	DECLARE contratoHistorico nvarchar(50) = '';
	DECLARE linhasHistorico   int = 0;
	DECLARE motivoVinculo     nvarchar(120) = '';

	SELECT
		MAX(IFNULL(TRIM(ADT."U_venda_futura"), ''))
	INTO
		contratoVinculo
	FROM
		"ODPI" ADT
	WHERE
		ADT."DocEntry" = :list_of_cols_val_tab_del;

	SELECT
		COUNT(*)
	INTO
		linhasHistorico
	FROM
		"ADOC" HIST
	WHERE
		HIST."ObjType" = '203'
		AND HIST."DocEntry" = :list_of_cols_val_tab_del;

	IF :linhasHistorico > 0 THEN
		SELECT
			MAX(IFNULL(TRIM(HIST."U_venda_futura"), ''))
		INTO
			contratoHistorico
		FROM
			"ADOC" HIST
		WHERE
			HIST."ObjType" = '203'
			AND HIST."DocEntry" = :list_of_cols_val_tab_del
			AND HIST."LogInstanc" = (
				SELECT MAX(H2."LogInstanc")
				FROM "ADOC" H2
				WHERE H2."ObjType" = '203' AND H2."DocEntry" = :list_of_cols_val_tab_del
			);
	END IF;

	IF IFNULL(:contratoVinculo, '') <> ''
		AND (:linhasHistorico = 0 OR IFNULL(:contratoHistorico, '') <> :contratoVinculo) THEN

		IF :linhasHistorico > 0 AND IFNULL(:contratoHistorico, '') <> '' THEN
			motivoVinculo := 'já pertence ao contrato ' || :contratoHistorico;
		ELSEIF EXISTS (
			SELECT 1 FROM "ODPI" ADT
			WHERE ADT."DocEntry" = :list_of_cols_val_tab_del AND ADT."CANCELED" <> 'N'
		) THEN
			motivoVinculo := 'está cancelado';
		ELSEIF :linhasHistorico > 0 AND EXISTS (
			SELECT 1
			FROM "RIN1" DEVL
				INNER JOIN "ORIN" DEV ON DEV."DocEntry" = DEVL."DocEntry"
			WHERE
				DEVL."BaseType" = 203
				AND DEVL."BaseEntry" = :list_of_cols_val_tab_del
				AND DEV."CANCELED" = 'N'
		) THEN
			motivoVinculo := 'foi devolvido';
		ELSEIF :linhasHistorico > 0 AND EXISTS (
			SELECT 1
			FROM "INV9" APROP
				INNER JOIN "OINV" NOTA ON NOTA."DocEntry" = APROP."DocEntry"
			WHERE
				APROP."BaseAbs" = :list_of_cols_val_tab_del
				AND NOTA."CANCELED" = 'N'
		) THEN
			motivoVinculo := 'já foi utilizado em nota';
		ELSEIF NOT EXISTS (
			SELECT 1
			FROM "ODPI" ADT
				INNER JOIN "@AR_CONTRATO_FUTURO" CTR
					ON  TO_NVARCHAR(CTR."DocEntry") = TRIM(ADT."U_venda_futura")
					AND CTR."U_cardCode" = ADT."CardCode"
					AND CTR."U_filial" = ADT."BPLId"
			WHERE
				ADT."DocEntry" = :list_of_cols_val_tab_del
		) THEN
			motivoVinculo := 'é de outro cliente ou filial, ou o contrato não existe';
		END IF;

		IF :motivoVinculo <> '' THEN
			error := 7;
			error_message := 'Adiantamento não pode ser vinculado ao contrato de venda futura ' ||
				:contratoVinculo || ': ' || :motivoVinculo || '.';
		END IF;
	END IF;
END IF;
