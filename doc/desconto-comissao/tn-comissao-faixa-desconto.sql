-- PREPARADO, NAO IMPLANTADO (plano do desconto da comissao, tarefa T6 / decisao 6).
-- Bloco para o IF :object_type = 'comissao' de SBO_SP_TransactionNotification_Rovema.sql,
-- junto das outras validacoes da comissao. Teto vazio passa a ser recusado no cadastro; antes de
-- ativar, levantar as comissoes sem teto (GET /diagnostico-venda-futura/comissoes-sem-desconto
-- no sap-service) e preencher, senao a proxima edicao delas e barrada.

	IF EXISTS(
		SELECT 1
		FROM "@COMISSAO" comi
		WHERE comi."Code" = :list_of_cols_val_tab_del
			AND (comi."U_desconto" IS NULL OR comi."U_desconto" < 0 OR comi."U_desconto" > 100)
	)
		THEN
				error := 7;
				error_message := 'Informe o desconto maximo do vendedor (de 0 a 100%) na comissao.';
	END IF;
