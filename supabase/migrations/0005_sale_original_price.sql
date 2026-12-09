-- Keep the catalog selling price that was in effect beside the actual sold
-- price so discounts remain visible in confirmed sale history.
ALTER TABLE public.sale_items
    ADD COLUMN IF NOT EXISTS original_price_cents bigint
    CHECK (original_price_cents IS NULL OR original_price_cents >= 0);
