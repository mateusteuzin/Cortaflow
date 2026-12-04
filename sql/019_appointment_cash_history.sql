ALTER TABLE public.agendamentos
  ADD COLUMN IF NOT EXISTS pago_em TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS valor_recebido NUMERIC(10,2),
  ADD COLUMN IF NOT EXISTS pagamento_pendente BOOLEAN NOT NULL DEFAULT FALSE
    CHECK (NOT pagamento_pendente OR forma_pagamento IS NULL);

CREATE TABLE IF NOT EXISTS public.agendamento_pagamento_historico (
  id BIGSERIAL PRIMARY KEY,
  -- Preserve the ledger if the appointment is removed from the agenda.
  agendamento_id INTEGER NOT NULL,
  barbearia_id INTEGER NOT NULL REFERENCES public.barbearias(id) ON DELETE CASCADE,
  acao VARCHAR(12) NOT NULL CHECK (acao IN ('pendente', 'registrado', 'corrigido')),
  forma_anterior TEXT CHECK (forma_anterior IN ('pix', 'dinheiro', 'cartao')),
  forma_nova TEXT CHECK (forma_nova IN ('pix', 'dinheiro', 'cartao')),
  usuario_id INTEGER REFERENCES public.usuarios(id) ON DELETE SET NULL,
  usuario_nome VARCHAR(120) NOT NULL,
  motivo VARCHAR(240),
  criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (
    (acao = 'pendente' AND forma_anterior IS NULL AND forma_nova IS NULL) OR
    (acao = 'registrado' AND forma_anterior IS NULL AND forma_nova IS NOT NULL) OR
    (acao = 'corrigido' AND forma_anterior IS NOT NULL AND forma_nova IS NOT NULL
      AND forma_anterior <> forma_nova AND length(btrim(coalesce(motivo, ''))) > 0)
  )
);

CREATE INDEX IF NOT EXISTS idx_agendamento_pagamento_historico
  ON public.agendamento_pagamento_historico (barbearia_id, agendamento_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_agendamentos_caixa_pago
  ON public.agendamentos (barbearia_id, (COALESCE(pago_em, concluido_em)))
  WHERE status IN ('concluido', 'realizado') AND forma_pagamento IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_agendamentos_caixa_pendente
  ON public.agendamentos (barbearia_id, data_hora DESC)
  WHERE status IN ('concluido', 'realizado') AND pagamento_pendente;

ALTER TABLE public.agendamento_pagamento_historico ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.agendamento_pagamento_historico FROM PUBLIC;
REVOKE ALL ON SEQUENCE public.agendamento_pagamento_historico_id_seq FROM PUBLIC;
DO $$
DECLARE browser_role text;
BEGIN
  FOREACH browser_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = browser_role) THEN
      EXECUTE format('REVOKE ALL ON TABLE public.agendamento_pagamento_historico FROM %I', browser_role);
      EXECUTE format('REVOKE ALL ON SEQUENCE public.agendamento_pagamento_historico_id_seq FROM %I', browser_role);
    END IF;
  END LOOP;
END $$;
