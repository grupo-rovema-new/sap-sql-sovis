CREATE OR REPLACE FUNCTION fnValidaOtpBypass(
    regra    NVARCHAR(50),
    otp_info NVARCHAR(16)
)
RETURNS liberado INT
LANGUAGE SQLSCRIPT AS
BEGIN
    DECLARE v_secret          NVARCHAR(100);
    DECLARE v_janela_segundos BIGINT;
    DECLARE v_tamanho         INT;
    DECLARE v_janela          BIGINT;
    DECLARE v_regra           NVARCHAR(50);
    DECLARE v_info            NVARCHAR(16);
    DECLARE v_otp0            NVARCHAR(16);
    DECLARE v_otp1            NVARCHAR(16);

    -- Parametros de deploy: ajustar no HANA ao publicar. Os tres precisam ser
    -- IGUAIS aos do sap-rovema (TravaOtpService), senao os codigos nao batem:
    --   v_secret          = trava.otp.secret
    --   v_janela_segundos = trava.otp.window-seconds  (> 0)
    --   v_tamanho         = trava.otp.length          (4 a 16)
    -- Valor fora da faixa deixa a funcao fechada (liberado = 0).
    v_secret          := 'COLOQUE_O_SEGREDO_AQUI';
    v_janela_segundos := 300;
    v_tamanho         := 6;

    liberado := 0;

    v_info  := UPPER(TRIM(COALESCE(:otp_info, '')));
    v_regra := UPPER(TRIM(COALESCE(:regra, '')));

    IF v_info <> ''
       AND :v_janela_segundos > 0
       AND :v_tamanho BETWEEN 4 AND 16 THEN

        v_janela := FLOOR(
            SECONDS_BETWEEN(
                TO_TIMESTAMP('1970-01-01 00:00:00'),
                CURRENT_UTCTIMESTAMP
            ) / :v_janela_segundos
        );

        v_otp0 := SUBSTRING(BINTOHEX(HASH_SHA256(TO_BINARY(
            :v_secret || '|' || TO_NVARCHAR(:v_janela)     || '|' || :v_regra
        ))), 1, :v_tamanho);

        v_otp1 := SUBSTRING(BINTOHEX(HASH_SHA256(TO_BINARY(
            :v_secret || '|' || TO_NVARCHAR(:v_janela - 1) || '|' || :v_regra
        ))), 1, :v_tamanho);

        IF v_info = v_otp0 OR v_info = v_otp1 THEN
            liberado := 1;
        END IF;

    END IF;
END;
