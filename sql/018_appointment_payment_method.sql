ALTER TABLE public.agendamentos
  ADD COLUMN IF NOT EXISTS forma_pagamento TEXT
  CHECK (forma_pagamento IN ('pix', 'dinheiro', 'cartao'));
