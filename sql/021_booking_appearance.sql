-- Aparência pública por estabelecimento. Não altera reservas nem pagamentos.
ALTER TABLE barbearias
  ADD COLUMN IF NOT EXISTS booking_theme text NOT NULL DEFAULT 'fluxo'
    CHECK (booking_theme IN ('fluxo','jade','noite','ambar','iris','rosa','terra','lima')
           OR booking_theme ~ '^#[0-9A-Fa-f]{6}$'),
  ADD COLUMN IF NOT EXISTS booking_mode text NOT NULL DEFAULT 'light'
    CHECK (booking_mode IN ('light','dark','auto'));
