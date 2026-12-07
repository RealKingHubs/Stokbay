-- Add an optional manually set wholesale price. NULL means derive it from
-- current average stock cost and the regular selling price in the application.
ALTER TABLE public.products
    ADD COLUMN IF NOT EXISTS wholesale_price_cents bigint
    CHECK (wholesale_price_cents IS NULL OR wholesale_price_cents >= 0);
