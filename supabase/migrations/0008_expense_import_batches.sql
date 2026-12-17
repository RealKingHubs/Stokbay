-- Track expense spreadsheet imports independently of the products/sales batch constraint.
CREATE TABLE IF NOT EXISTS public.expense_import_batches (
    company_id bigint NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    file_hash text NOT NULL,
    item_count integer NOT NULL,
    created_by bigint REFERENCES public.users(id) ON DELETE SET NULL,
    created_at text NOT NULL DEFAULT to_char(clock_timestamp() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    PRIMARY KEY (company_id, file_hash)
);
