-- Aplicar após 019 e antes de habilitar ajustes de valor no painel.
-- Sem recálculo de lançamentos antigos. Os valores históricos desconhecidos ficam nulos.
DO $$
BEGIN
  ALTER TABLE public.agendamentos
    ADD COLUMN IF NOT EXISTS preco_original NUMERIC(10,2) CHECK (preco_original >= 0);

  ALTER TABLE public.agendamento_pagamento_historico
    ADD COLUMN IF NOT EXISTS valor_anterior NUMERIC(10,2) CHECK (valor_anterior >= 0),
    ADD COLUMN IF NOT EXISTS valor_novo NUMERIC(10,2) CHECK (valor_novo >= 0),
    ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES public.clientes(id) ON DELETE SET NULL;

  -- A regra de 019 exigia trocar de método mesmo ao corrigir apenas o preço.
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'public.agendamento_pagamento_historico'::regclass
      AND conname = 'historico_pagamento_alteracao_check'
  ) THEN
    ALTER TABLE public.agendamento_pagamento_historico
      ADD CONSTRAINT historico_pagamento_alteracao_check CHECK (
        (acao = 'pendente' AND forma_anterior IS NULL AND forma_nova IS NULL) OR
        (acao = 'registrado' AND forma_anterior IS NULL AND forma_nova IS NOT NULL) OR
        (acao = 'corrigido' AND forma_anterior IS NOT NULL AND forma_nova IS NOT NULL
          AND (forma_anterior <> forma_nova OR
               (valor_anterior IS NOT NULL AND valor_novo IS NOT NULL AND valor_anterior <> valor_novo))
          AND length(btrim(coalesce(motivo, ''))) > 0)
      );
    ALTER TABLE public.agendamento_pagamento_historico
      DROP CONSTRAINT IF EXISTS agendamento_pagamento_historico_check;
  END IF;
END $$;
