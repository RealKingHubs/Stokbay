create table if not exists public.scheduled_report_settings (
    company_id bigint primary key references public.companies(id) on delete cascade,
    enabled boolean not null default false,
    frequency text not null default 'weekly' check (frequency in ('weekly','monthly','yearly')),
    updated_at text not null default to_char(clock_timestamp() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
);

create table if not exists public.scheduled_report_recipients (
    company_id bigint not null,
    user_id bigint not null,
    primary key (company_id, user_id),
    foreign key (company_id) references public.scheduled_report_settings(company_id) on delete cascade,
    foreign key (user_id, company_id) references public.company_memberships(account_id, company_id) on delete cascade
);

create table if not exists public.yearly_report_deliveries (
    company_id bigint not null,
    year_start text not null,
    user_id bigint not null,
    status text not null check (status in ('sending','failed','sent')),
    attempts integer not null,
    updated_at text not null default to_char(clock_timestamp() at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
    primary key (company_id, year_start, user_id)
);
