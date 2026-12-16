-- PREPARADO, NAO IMPLANTADO (plano do desconto da comissao, tarefa T6).
-- Fica fora de src/ de proposito: o execut.py implanta tudo em src/**/*.sql na proxima tag.
-- Para ativar: ver README.md desta pasta.
--
-- Blocos para SBO_SP_VALIDACAO_VENDA.sql (dentro do BEGIN, depois dos DECLARE do topo).
-- Mesma regra do sap-rovema (LimiteDescontoService.avaliarDocumento):
--   teto        = @COMISSAO.U_desconto da comissao de OPLN.U_tipoComissao da linha (vazio = 0)
--   precoCond   = U_preco_base x (1 - cond.U_desconto/100) x (1 + cond.U_juros/100),
--                 cond = @CONDICOESFV da comissao com U_prazo = condicao do documento
--   desconto    = maior entre DiscPrcnt e (1 - U_preco_negociado / precoCond) x 100
--                 (condicao que nao existe na comissao: so o DiscPrcnt)
--   bloqueia se desconto > teto + 0,01, salvo U_lib_desconto apontando para @LIB_DESCONTO do
--   mesmo cliente, regra DESCONTO_ACIMA_COMISSAO, ATIVA/CONSUMIDA, teto liberado preenchido e
--   >= desconto, e ligado a ESTE documento:
--     - U_tipoDoc/U_docEntry deste documento (o sap-rovema liga logo depois de criar e consome); ou
--     - ATIVA, sem U_docEntry, e nenhum outro documento do mesmo tipo com o mesmo Code (a janela
--       entre o 'A' e a ligacao); ou
--     - pedido: copiado (RDR1.BaseType 23) da cotacao ligada a liberacao.
--   U_lib_desconto so e preenchido pelo sap-rovema: o campo e ignorado no JSON que chega ao portal.
-- A referencia ao @LIB_DESCONTO nao tem janela de tempo: o PATCH do desonerado logo depois da
-- criacao continua passando (o OTP cru em U_otp_liberacao venceria).
-- Em 'U' so vale para documento com DocDate a partir da ativacao: documento antigo com desconto
-- acima do teto nao fica travado para edicao.

-- No topo da procedure, junto dos outros DECLARE (troque pela data da ativacao):
-- DECLARE dataAtivacaoTetoDesconto DATE = '2027-01-01';

-- Pedido de venda (17) com desconto do vendedor acima do teto da comissao ---------------------------
IF :object_type = '17' AND (:transaction_type = 'A' OR (:transaction_type = 'U' AND EXISTS (
	SELECT 1 FROM "ORDR" d WHERE d."DocEntry" = :list_of_cols_val_tab_del AND d."DocDate" >= :dataAtivacaoTetoDesconto
))) THEN
	DECLARE linhaAcimaTeto nvarchar(200) = NULL;

	SELECT MAX(x."Mensagem")
	INTO linhaAcimaTeto
	FROM (
		SELECT TOP 1
			d."ItemCode" || ': desconto de ' || TO_NVARCHAR(ROUND(d."Desconto", 2)) ||
			'% acima do limite de ' || TO_NVARCHAR(ROUND(d."Teto", 2)) || '% da comissao ' || d."Comissao" AS "Mensagem"
		FROM (
			SELECT
				l."ItemCode",
				c."Code" AS "Comissao",
				COALESCE(c."U_desconto", 0) AS "Teto",
				GREATEST(
					COALESCE(l."DiscPrcnt", 0),
					CASE WHEN cond."U_prazo" IS NULL THEN 0
					ELSE (1 - l."U_preco_negociado" / NULLIF(
						l."U_preco_base" * (1 - COALESCE(cond."U_desconto", 0) / 100) * (1 + COALESCE(cond."U_juros", 0) / 100), 0)) * 100
					END
				) AS "Desconto"
			FROM "ORDR" cab
				INNER JOIN "RDR1" l ON l."DocEntry" = cab."DocEntry"
				INNER JOIN "OPLN" t ON t."ListNum" = l."U_idTabela"
				INNER JOIN "@COMISSAO" c ON c."Code" = t."U_tipoComissao"
				LEFT JOIN "@CONDICOESFV" cond ON cond."Code" = c."Code" AND cond."U_prazo" = cab."GroupNum"
				LEFT JOIN "OUSG" usg ON usg."ID" = l."Usage"
			WHERE
				cab."DocEntry" = :list_of_cols_val_tab_del
				AND IFNULL(TRIM(TO_NVARCHAR(cab."U_venda_futura")), '') = ''          -- retirada de venda futura: preco do contrato
				AND COALESCE(usg."FreeChrgBP", 'N') = 'N'                              -- bonificacao
				AND NOT EXISTS (                                                        -- venda para filial-cliente
					SELECT 1 FROM "OBPL" filial_cliente
					WHERE filial_cliente."DflCust" = cab."CardCode"
						AND COALESCE(filial_cliente."Disabled", 'N') = 'N'
				)
				AND COALESCE(l."U_preco_negociado", 0) > 0
				AND COALESCE(l."U_preco_base", 0) > 0
		) d
		WHERE
			d."Desconto" > d."Teto" + 0.01
			AND NOT EXISTS (                                                            -- liberado pelo sap-rovema
				SELECT 1
				FROM "ORDR" cab2
					INNER JOIN "@LIB_DESCONTO" lib ON lib."Code" = cab2."U_lib_desconto"
				WHERE
					cab2."DocEntry" = :list_of_cols_val_tab_del
					AND lib."U_cardCode" = cab2."CardCode"
					AND lib."U_regra" = 'DESCONTO_ACIMA_COMISSAO'
					AND lib."U_status" IN ('ATIVA', 'CONSUMIDA')
					AND lib."U_tetoLiberado" IS NOT NULL                                   -- nunca ilimitado
					AND lib."U_tetoLiberado" + 0.01 >= d."Desconto"
					AND (                                                                    -- uso unico, ligado ao documento
						(lib."U_tipoDoc" = 'PEDIDO' AND lib."U_docEntry" = cab2."DocEntry")
						OR (lib."U_tipoDoc" = 'PEDIDO' AND lib."U_docEntry" IS NULL AND lib."U_status" = 'ATIVA'
							AND NOT EXISTS (                                                 -- ainda nao usada por outro documento
								SELECT 1 FROM "ORDR" outro
								WHERE outro."U_lib_desconto" = lib."Code" AND outro."DocEntry" <> cab2."DocEntry"
							))
						OR (lib."U_tipoDoc" = 'COTACAO' AND EXISTS (                       -- pedido copiado da cotacao liberada
							SELECT 1 FROM "RDR1" base
							WHERE base."DocEntry" = cab2."DocEntry" AND base."BaseType" = 23 AND base."BaseEntry" = lib."U_docEntry"
						))
					)
			)
	) x;

	IF linhaAcimaTeto IS NOT NULL THEN
		error := 89;
		error_message := LEFT('Pedido de venda: ' || linhaAcimaTeto || '. Envie pelo portal para autorizacao do desconto.', 200);
	END IF;
END IF;

-- Cotacao (23) com desconto do vendedor acima do teto da comissao ---------------------------
IF :object_type = '23' AND (:transaction_type = 'A' OR (:transaction_type = 'U' AND EXISTS (
	SELECT 1 FROM "OQUT" d WHERE d."DocEntry" = :list_of_cols_val_tab_del AND d."DocDate" >= :dataAtivacaoTetoDesconto
))) THEN
	DECLARE linhaAcimaTeto nvarchar(200) = NULL;

	SELECT MAX(x."Mensagem")
	INTO linhaAcimaTeto
	FROM (
		SELECT TOP 1
			d."ItemCode" || ': desconto de ' || TO_NVARCHAR(ROUND(d."Desconto", 2)) ||
			'% acima do limite de ' || TO_NVARCHAR(ROUND(d."Teto", 2)) || '% da comissao ' || d."Comissao" AS "Mensagem"
		FROM (
			SELECT
				l."ItemCode",
				c."Code" AS "Comissao",
				COALESCE(c."U_desconto", 0) AS "Teto",
				GREATEST(
					COALESCE(l."DiscPrcnt", 0),
					CASE WHEN cond."U_prazo" IS NULL THEN 0
					ELSE (1 - l."U_preco_negociado" / NULLIF(
						l."U_preco_base" * (1 - COALESCE(cond."U_desconto", 0) / 100) * (1 + COALESCE(cond."U_juros", 0) / 100), 0)) * 100
					END
				) AS "Desconto"
			FROM "OQUT" cab
				INNER JOIN "QUT1" l ON l."DocEntry" = cab."DocEntry"
				INNER JOIN "OPLN" t ON t."ListNum" = l."U_idTabela"
				INNER JOIN "@COMISSAO" c ON c."Code" = t."U_tipoComissao"
				LEFT JOIN "@CONDICOESFV" cond ON cond."Code" = c."Code" AND cond."U_prazo" = cab."GroupNum"
				LEFT JOIN "OUSG" usg ON usg."ID" = l."Usage"
			WHERE
				cab."DocEntry" = :list_of_cols_val_tab_del
				AND IFNULL(TRIM(TO_NVARCHAR(cab."U_venda_futura")), '') = ''          -- retirada de venda futura: preco do contrato
				AND COALESCE(usg."FreeChrgBP", 'N') = 'N'                              -- bonificacao
				AND NOT EXISTS (                                                        -- venda para filial-cliente
					SELECT 1 FROM "OBPL" filial_cliente
					WHERE filial_cliente."DflCust" = cab."CardCode"
						AND COALESCE(filial_cliente."Disabled", 'N') = 'N'
				)
				AND COALESCE(l."U_preco_negociado", 0) > 0
				AND COALESCE(l."U_preco_base", 0) > 0
		) d
		WHERE
			d."Desconto" > d."Teto" + 0.01
			AND NOT EXISTS (                                                            -- liberado pelo sap-rovema
				SELECT 1
				FROM "OQUT" cab2
					INNER JOIN "@LIB_DESCONTO" lib ON lib."Code" = cab2."U_lib_desconto"
				WHERE
					cab2."DocEntry" = :list_of_cols_val_tab_del
					AND lib."U_cardCode" = cab2."CardCode"
					AND lib."U_regra" = 'DESCONTO_ACIMA_COMISSAO'
					AND lib."U_status" IN ('ATIVA', 'CONSUMIDA')
					AND lib."U_tetoLiberado" IS NOT NULL                                   -- nunca ilimitado
					AND lib."U_tetoLiberado" + 0.01 >= d."Desconto"
					AND (                                                                    -- uso unico, ligado ao documento
						(lib."U_tipoDoc" = 'COTACAO' AND lib."U_docEntry" = cab2."DocEntry")
						OR (lib."U_tipoDoc" = 'COTACAO' AND lib."U_docEntry" IS NULL AND lib."U_status" = 'ATIVA'
							AND NOT EXISTS (                                                 -- ainda nao usada por outro documento
								SELECT 1 FROM "OQUT" outro
								WHERE outro."U_lib_desconto" = lib."Code" AND outro."DocEntry" <> cab2."DocEntry"
							))
					)
			)
	) x;

	IF linhaAcimaTeto IS NOT NULL THEN
		error := 89;
		error_message := LEFT('Cotacao: ' || linhaAcimaTeto || '. Envie pelo portal para autorizacao do desconto.', 200);
	END IF;
END IF;
