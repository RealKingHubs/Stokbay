-- Snapshot the selected list-price basis and line discount for sales reports.
ALTER TABLE public.sale_items
    ADD COLUMN IF NOT EXISTS reference_price_cents bigint
    CHECK (reference_price_cents IS NULL OR reference_price_cents >= 0);

ALTER TABLE public.sale_items
    ADD COLUMN IF NOT EXISTS price_type text
    CHECK (price_type IS NULL OR price_type IN ('retail', 'wholesale'));

ALTER TABLE public.sale_items
    ADD COLUMN IF NOT EXISTS discount_cents bigint
    CHECK (discount_cents IS NULL OR discount_cents >= 0);
